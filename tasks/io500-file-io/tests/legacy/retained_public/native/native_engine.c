#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ior.h"
#include "ior-internal.h"

static uint64_t mix(uint64_t value, uint64_t input) {
    value ^= input;
    value *= UINT64_C(1099511628211);
    return value;
}

static int parse_u64(const char *text, uint64_t *value) {
    char *end = NULL;
    errno = 0;
    unsigned long long parsed = strtoull(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0') return 0;
    *value = (uint64_t)parsed;
    return 1;
}

int main(void) {
    char schema[64], family[32], mode[32], trailing[2];
    char fields[8][32];
    if (scanf("%63s %31s %31s %31s %31s %31s %31s %31s %31s %31s %31s",
              schema, family, mode, fields[0], fields[1], fields[2], fields[3],
              fields[4], fields[5], fields[6], fields[7]) != 11 ||
        scanf("%1s", trailing) == 1) {
        return 20;
    }
    uint64_t values[7];
    for (size_t i = 0; i < 7; ++i) {
        if (!parse_u64(fields[i], &values[i])) return 20;
    }
    const uint64_t block_size = values[0];
    const uint64_t transfer_size = values[1];
    const uint64_t segment_count = values[2];
    const uint64_t task_count = values[3];
    const uint64_t file_per_process = values[4];
    const uint64_t pretend_rank = values[5];
    const uint64_t initial_seed = values[6];
    uint64_t repeats;
    if (!parse_u64(fields[7], &repeats)) return 20;
    const uint64_t offsets_per_segment = transfer_size == 0 ? 0 : block_size / transfer_size;
    const uint64_t total_offsets = offsets_per_segment * segment_count * task_count;
    if (strcmp(schema, "accelbench.ior-offset-case.v1") != 0 ||
        (strcmp(family, "file_per_process") != 0 && strcmp(family, "shared_file") != 0) ||
        (strcmp(mode, "sequential") != 0 && strcmp(mode, "random_write") != 0 &&
         strcmp(mode, "random_read") != 0) ||
        block_size < 4096 || block_size > UINT64_C(8589934592) ||
        transfer_size < 64 || transfer_size > UINT64_C(1048576) ||
        block_size % transfer_size != 0 || segment_count < 1 || segment_count > 64 ||
        task_count < 1 || task_count > 64 || file_per_process > 1 ||
        ((strcmp(family, "file_per_process") == 0) != (file_per_process == 1)) ||
        pretend_rank >= task_count || initial_seed > UINT32_MAX || repeats < 1 || repeats > 4096 ||
        offsets_per_segment < 64 || total_offsets < task_count * 64 || total_offsets > UINT64_C(16777216)) {
        return 20;
    }

    IOR_param_t test;
    memset(&test, 0, sizeof(test));
    test.blockSize = (IOR_offset_t)block_size;
    test.transferSize = (IOR_offset_t)transfer_size;
    test.segmentCount = (IOR_offset_t)segment_count;
    test.numTasks = (int)task_count;
    test.filePerProc = (int)file_per_process;
    const int access = strcmp(mode, "random_read") == 0 ? READ : WRITE;
    const uint64_t cap = total_offsets + 1;
    uint64_t checksum = UINT64_C(1469598103934665603);
    uint64_t aggregate_count = 0, aggregate_sum = 0, aggregate_xor = 0;

    for (uint64_t repeat = 0; repeat < repeats; ++repeat) {
        srand((unsigned int)initial_seed + (unsigned int)repeat * UINT32_C(2654435761));
        test.randomSeed = (int)((unsigned int)initial_seed ^
                                ((unsigned int)repeat * UINT32_C(2246822519)));
        IOR_offset_t *offsets = strcmp(mode, "sequential") == 0
            ? GetOffsetArraySequential(&test, (int)pretend_rank)
            : GetOffsetArrayRandom(&test, (int)pretend_rank, access);
        if (offsets == NULL) return 21;
        uint64_t count = 0;
        while (count < cap && offsets[count] != -1) {
            const uint64_t value = (uint64_t)offsets[count];
            checksum = mix(mix(checksum, value), count);
            aggregate_sum += value;
            aggregate_xor ^= value + UINT64_C(0x9e3779b97f4a7c15) +
                             (aggregate_xor << 6) + (aggregate_xor >> 2);
            ++count;
        }
        if (count == cap || offsets[count] != -1) {
            free(offsets);
            return 22;
        }
        aggregate_count += count;
        checksum = mix(checksum, count);
        free(offsets);
    }
    printf("{\"schema\":\"accelbench.ior-offset-output.v1\",\"family\":\"%s\","
           "\"mode\":\"%s\",\"repeat_count\":%" PRIu64 ",\"offset_count\":%" PRIu64
           ",\"offset_sum\":%" PRIu64 ",\"offset_xor\":%" PRIu64
           ",\"checksum\":\"fnv64:%016" PRIx64 "\"}\n",
           family, mode, repeats, aggregate_count, aggregate_sum, aggregate_xor, checksum);
    return 0;
}
