#include "hpl.h"

#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FORMAT_VERSION UINT32_C(1)
static const char MATERIALIZED_MAGIC[] = "INFRAHPLDLASWP2\n";

typedef struct {
    uint32_t family;
    uint32_t rows;
    uint32_t columns;
    uint32_t padding;
    uint32_t repetitions;
    uint64_t seed;
} Workload;

static void fail(const char *message)
{
    fputs(message, stderr);
    fputc('\n', stderr);
    exit(2);
}

static uint64_t parse_unsigned(const char *value)
{
    char *end = NULL;
    const unsigned long long parsed = strtoull(value, &end, 10);
    if (end == value || *end != '\0')
        fail("invalid_argument");
    return (uint64_t)parsed;
}

static Workload parse_arguments(int argc, char **argv)
{
    Workload workload;
    uint64_t values[6];
    int index;
    if (argc != 7)
        fail("invalid_argument_count");
    for (index = 0; index < 6; ++index)
        values[index] = parse_unsigned(argv[index + 1]);
    if (values[0] > 2 || values[1] < 1 || values[1] > 8192 ||
        values[2] < 1 || values[2] > 4096 || values[3] > 128 ||
        values[4] < 1 || values[4] > 100000 || values[5] == 0)
        fail("argument_out_of_range");
    workload.family = (uint32_t)values[0];
    workload.rows = (uint32_t)values[1];
    workload.columns = (uint32_t)values[2];
    workload.padding = (uint32_t)values[3];
    workload.repetitions = (uint32_t)values[4];
    workload.seed = values[5];
    return workload;
}

static uint64_t next_value(uint64_t *state)
{
    uint64_t value = *state;
    value ^= value << 13;
    value ^= value >> 7;
    value ^= value << 17;
    *state = value;
    return value;
}

static void write_bytes(const void *data, size_t length)
{
    if (fwrite(data, 1, length, stdout) != length)
        fail("materialization_write_failed");
}

static void read_bytes(void *data, size_t length)
{
    if (fread(data, 1, length, stdin) != length)
        fail("materialized_stream_truncated");
}

static void write_word32(uint32_t value)
{
    unsigned char encoded[4];
    unsigned index;
    for (index = 0; index < 4; ++index)
        encoded[index] = (unsigned char)(value >> (8 * index));
    write_bytes(encoded, sizeof(encoded));
}

static uint32_t read_word32(void)
{
    unsigned char encoded[4];
    uint32_t value = 0;
    unsigned index;
    read_bytes(encoded, sizeof(encoded));
    for (index = 0; index < 4; ++index)
        value |= (uint32_t)encoded[index] << (8 * index);
    return value;
}

static void write_word64(uint64_t value)
{
    unsigned char encoded[8];
    unsigned index;
    for (index = 0; index < 8; ++index)
        encoded[index] = (unsigned char)(value >> (8 * index));
    write_bytes(encoded, sizeof(encoded));
}

static uint64_t read_word64(void)
{
    unsigned char encoded[8];
    uint64_t value = 0;
    unsigned index;
    read_bytes(encoded, sizeof(encoded));
    for (index = 0; index < 8; ++index)
        value |= (uint64_t)encoded[index] << (8 * index);
    return value;
}

static int pivot_for(uint32_t family, uint32_t row, uint32_t rows, uint64_t *state)
{
    uint32_t pivot;
    if (family == 0) {
        pivot = row % 5 == 0 ? row : (rows - 1 - row);
    } else if (family == 1) {
        pivot = (row * 17 + 11) % rows;
        if (row % 7 == 0)
            pivot = row;
    } else {
        pivot = (uint32_t)(next_value(state) % rows);
        if (row % 9 == 0)
            pivot = row;
    }
    return (int)pivot;
}

static uint64_t matrix_word(uint32_t row, uint32_t column, uint32_t rows, uint64_t *state)
{
    uint64_t random_bits = next_value(state);
    uint64_t mantissa = random_bits & UINT64_C(0x000fffffffffffff);
    uint64_t exponent = UINT64_C(0x3ff0000000000000);
    uint64_t sign = ((row * 3 + column * 5) & 1) ? UINT64_C(0x8000000000000000) : 0;
    if (row >= rows)
        return UINT64_C(0x4059000000000000) ^ ((uint64_t)row << 17) ^ column;
    return sign | exponent | mantissa;
}

static void write_materialized(const Workload *workload)
{
    uint64_t state = workload->seed ^ UINT64_C(0x9e3779b97f4a7c15);
    uint32_t leading_dimension = workload->rows + workload->padding;
    uint32_t column;
    uint32_t row;
    write_bytes(MATERIALIZED_MAGIC, sizeof(MATERIALIZED_MAGIC) - 1);
    write_word32(FORMAT_VERSION);
    write_word32(workload->family);
    write_word32(workload->rows);
    write_word32(workload->columns);
    write_word32(leading_dimension);
    write_word32(workload->repetitions);
    for (column = 0; column < workload->columns; ++column) {
        for (row = 0; row < leading_dimension; ++row)
            write_word64(matrix_word(row, column, workload->rows, &state));
    }
    for (row = 0; row < workload->rows; ++row)
        write_word32((uint32_t)pivot_for(workload->family, row, workload->rows, &state));
}

static void reference_dlaswp00n(const int rows, const int columns, double *matrix,
                               const int leading_dimension, const int *pivots)
{
    int column;
    int row;
    for (column = 0; column < columns; ++column) {
        double *column_values = matrix + (size_t)column * (size_t)leading_dimension;
        for (row = 0; row < rows; ++row) {
            int pivot = pivots[row];
            double value = column_values[row];
            column_values[row] = column_values[pivot];
            column_values[pivot] = value;
        }
    }
}

static void mix_byte(uint64_t *digest, unsigned char value)
{
    *digest ^= value;
    *digest *= UINT64_C(1099511628211);
}

static void mix_word(uint64_t *digest, uint64_t value)
{
    unsigned shift;
    for (shift = 0; shift < 64; shift += 8)
        mix_byte(digest, (unsigned char)(value >> shift));
}

static int run_materialized(void)
{
    char magic[sizeof(MATERIALIZED_MAGIC) - 1];
    uint32_t version;
    uint32_t family;
    uint32_t rows;
    uint32_t columns;
    uint32_t leading_dimension;
    uint32_t repetitions;
    size_t element_count;
    double *matrix;
    int *pivots;
    uint64_t digest_a = UINT64_C(1469598103934665603);
    uint64_t digest_b = UINT64_C(7809847782465536322);
    uint64_t swap_count;
    uint64_t guard;
    uint32_t column;
    uint32_t row;
    uint32_t repetition;

    read_bytes(magic, sizeof(magic));
    if (memcmp(magic, MATERIALIZED_MAGIC, sizeof(magic)) != 0)
        fail("materialized_stream_magic_invalid");
    version = read_word32();
    family = read_word32();
    rows = read_word32();
    columns = read_word32();
    leading_dimension = read_word32();
    repetitions = read_word32();
    if (version != FORMAT_VERSION || family > 2 || rows < 1 || rows > 8192 ||
        columns < 1 || columns > 4096 || leading_dimension < rows ||
        leading_dimension > rows + 128 || repetitions < 1 || repetitions > 100000)
        fail("materialized_stream_header_invalid");
    if ((size_t)leading_dimension > SIZE_MAX / (size_t)columns)
        fail("materialized_stream_header_invalid");
    element_count = (size_t)leading_dimension * (size_t)columns;
    matrix = (double *)calloc(element_count, sizeof(double));
    pivots = (int *)calloc(rows, sizeof(int));
    if (matrix == NULL || pivots == NULL)
        fail("allocation_failed");
    for (column = 0; column < columns; ++column) {
        for (row = 0; row < leading_dimension; ++row) {
            uint64_t bits = read_word64();
            memcpy(matrix + (size_t)column * leading_dimension + row, &bits, sizeof(bits));
        }
    }
    for (row = 0; row < rows; ++row) {
        uint32_t pivot = read_word32();
        if (pivot >= rows)
            fail("materialized_pivot_invalid");
        pivots[row] = (int)pivot;
    }
    if (fgetc(stdin) != EOF)
        fail("materialized_stream_trailing_bytes");

    for (repetition = 0; repetition < repetitions; ++repetition) {
#ifdef USE_HPL_REFERENCE
        reference_dlaswp00n((int)rows, (int)columns, matrix, (int)leading_dimension, pivots);
#else
        HPL_dlaswp00N((int)rows, (int)columns, matrix, (int)leading_dimension, pivots);
#endif
        {
            const uint32_t probe_row = (uint32_t)(((uint64_t)repetition * 17 + 3) % rows);
            const uint32_t probe_column = (uint32_t)(((uint64_t)repetition * 13 + 5) % columns);
            double *probe = matrix + (size_t)probe_column * leading_dimension + probe_row;
            uint64_t bits;
            memcpy(&bits, probe, sizeof(bits));
            bits ^= UINT64_C(0x8000000000000000);
            memcpy(probe, &bits, sizeof(bits));
        }
    }
    for (column = 0; column < columns; ++column) {
        for (row = 0; row < leading_dimension; ++row) {
            uint64_t bits;
            memcpy(&bits, matrix + (size_t)column * leading_dimension + row, sizeof(bits));
            mix_word(row < rows ? &digest_a : &digest_b, bits);
        }
    }
    for (row = 0; row < rows; ++row)
        mix_word(&digest_b, (uint64_t)(unsigned)pivots[row]);
    swap_count = (uint64_t)rows * (uint64_t)columns * repetitions;
    guard = digest_a ^ (digest_b + UINT64_C(0x9e3779b97f4a7c15)) ^
            (swap_count * UINT64_C(0xd6e8feb86659fd93));
    printf("%" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 "\n",
           (uint64_t)element_count, swap_count, digest_a, digest_b, guard);
    free(pivots);
    free(matrix);
    return 0;
}

int main(int argc, char **argv)
{
#ifdef ACCELBENCH_MATERIALIZER
    Workload workload = parse_arguments(argc, argv);
    write_materialized(&workload);
    return 0;
#else
    if (argc != 1)
        fail("runner_accepts_stdin_only");
    return run_materialized();
#endif
}
