/* Host-owned driver for MHM2 v2.0.0's exact src/hash_funcs.c kernel. */
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "hash_funcs.h"

#if !defined(USE_MHM2_REFERENCE)
uint64_t MurmurHash3_x64_64(const void *key, uint32_t len);
uint64_t murmur_hash2_64(const void *key, uint32_t len);
#endif

static uint64_t parse_u64(const char *raw) {
  char *end = NULL;
  errno = 0;
  const unsigned long long value = strtoull(raw, &end, 10);
  if (errno != 0 || end == raw || *end != '\0') {
    exit(64);
  }
  return (uint64_t)value;
}

static uint64_t rotate_left(uint64_t value, unsigned amount) {
  amount &= 63U;
  return amount == 0U ? value : (value << amount) | (value >> (64U - amount));
}

static uint64_t splitmix64(uint64_t *state) {
  uint64_t value = (*state += UINT64_C(0x9e3779b97f4a7c15));
  value = (value ^ (value >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
  value = (value ^ (value >> 27)) * UINT64_C(0x94d049bb133111eb);
  return value ^ (value >> 31);
}

static uint64_t load64(const uint8_t *source) {
  uint64_t value;
  memcpy(&value, source, sizeof(value));
  return value;
}

static uint64_t reference_fmix64(uint64_t value) {
  value ^= value >> 33;
  value *= UINT64_C(0xff51afd7ed558ccd);
  value ^= value >> 33;
  value *= UINT64_C(0xc4ceb9fe1a85ec53);
  return value ^ (value >> 33);
}

static uint64_t reference_murmur3_64(const uint8_t *data, uint32_t length) {
  const uint64_t c1 = UINT64_C(0x87c37b91114253d5);
  const uint64_t c2 = UINT64_C(0x4cf5ad432745937f);
  uint64_t h1 = 313;
  uint64_t h2 = 313;
  const uint32_t blocks = length / 16U;
  for (uint32_t block = 0; block < blocks; ++block) {
    uint64_t k1 = load64(data + 16U * block);
    uint64_t k2 = load64(data + 16U * block + 8U);
    k1 *= c1;
    k1 = rotate_left(k1, 31);
    k1 *= c2;
    h1 ^= k1;
    h1 = rotate_left(h1, 27) + h2;
    h1 = h1 * 5U + UINT64_C(0x52dce729);
    k2 *= c2;
    k2 = rotate_left(k2, 33);
    k2 *= c1;
    h2 ^= k2;
    h2 = rotate_left(h2, 31) + h1;
    h2 = h2 * 5U + UINT64_C(0x38495ab5);
  }
  const uint8_t *tail = data + 16U * blocks;
  uint64_t k1 = 0;
  uint64_t k2 = 0;
  const uint32_t remaining = length & 15U;
  for (uint32_t index = 8; index < remaining; ++index) {
    k2 |= (uint64_t)tail[index] << (8U * (index - 8U));
  }
  if (remaining > 8U) {
    k2 *= c2;
    k2 = rotate_left(k2, 33);
    k2 *= c1;
    h2 ^= k2;
  }
  const uint32_t first = remaining < 8U ? remaining : 8U;
  for (uint32_t index = 0; index < first; ++index) {
    k1 |= (uint64_t)tail[index] << (8U * index);
  }
  if (first != 0U) {
    k1 *= c1;
    k1 = rotate_left(k1, 31);
    k1 *= c2;
    h1 ^= k1;
  }
  h1 ^= length;
  h2 ^= length;
  h1 += h2;
  h2 += h1;
  h1 = reference_fmix64(h1);
  h2 = reference_fmix64(h2);
  h1 += h2;
  return h1;
}

static uint64_t reference_murmur2_64(const uint8_t *data, uint32_t length) {
  const uint64_t multiplier = UINT64_C(0xc6a4a7935bd1e995);
  const uint32_t shift = 47;
  uint64_t hash = UINT64_C(0x3fb0bb5f) ^ ((uint64_t)length * multiplier);
  const uint32_t blocks = length / 8U;
  for (uint32_t block = 0; block < blocks; ++block) {
    uint64_t value = load64(data + 8U * block);
    value *= multiplier;
    value ^= value >> shift;
    value *= multiplier;
    hash ^= value;
    hash *= multiplier;
  }
  const uint8_t *tail = data + 8U * blocks;
  uint64_t remainder = 0;
  for (uint32_t index = 0; index < (length & 7U); ++index) {
    remainder |= (uint64_t)tail[index] << (8U * index);
  }
  if ((length & 7U) != 0U) {
    hash ^= remainder;
    hash *= multiplier;
  }
  hash ^= hash >> shift;
  hash *= multiplier;
  return hash ^ (hash >> shift);
}

static uint64_t execute_hash(int algorithm, const uint8_t *data,
                             uint32_t length) {
#if defined(USE_MHM2_REFERENCE)
  return algorithm == 0 ? reference_murmur3_64(data, length)
                        : reference_murmur2_64(data, length);
#else
  return algorithm == 0 ? MurmurHash3_x64_64(data, length)
                        : murmur_hash2_64(data, length);
#endif
}

int main(int argc, char **argv) {
  if (argc != 7) {
    return 64;
  }
  const uint64_t algorithm = parse_u64(argv[1]);
  const uint64_t buffer_bytes = parse_u64(argv[2]);
  const uint64_t record_length = parse_u64(argv[3]);
  const uint64_t stride = parse_u64(argv[4]);
  const uint64_t repetitions = parse_u64(argv[5]);
  const uint64_t seed = parse_u64(argv[6]);
  if (algorithm > 1U || buffer_bytes < 4096U || buffer_bytes > (UINT64_C(1) << 28) ||
      record_length < 8U || record_length > 4096U || record_length > buffer_bytes ||
      stride < 8U || stride > 4096U || (stride & 7U) != 0U ||
      repetitions < 1U || repetitions > 100000U || seed == 0U) {
    return 64;
  }
  const uint64_t record_count = (buffer_bytes - record_length) / stride + 1U;
  if (record_count < 2U || record_count > UINT64_C(100000000)) {
    return 64;
  }
  uint8_t *input = malloc((size_t)buffer_bytes);
  if (input == NULL) {
    return 70;
  }
  uint64_t state = seed;
  uint64_t random_word = 0;
  for (uint64_t index = 0; index < buffer_bytes; ++index) {
    if ((index & 7U) == 0U) {
      random_word = splitmix64(&state);
    }
    input[index] = (uint8_t)(random_word >> (8U * (index & 7U)));
  }

  uint64_t count = 0;
  uint64_t sum = 0;
  uint64_t xor_value = 0;
  uint64_t weighted = 0;
  uint64_t minimum = UINT64_MAX;
  uint64_t maximum = 0;
  for (uint64_t repeat = 0; repeat < repetitions; ++repeat) {
    const uint64_t start = (repeat * UINT64_C(104729)) % record_count;
    for (uint64_t item = 0; item < record_count; ++item) {
      const uint64_t record = (start + item) % record_count;
      const uint64_t value = execute_hash((int)algorithm, input + record * stride,
                                          (uint32_t)record_length);
      ++count;
      sum += value;
      xor_value ^= rotate_left(value, (unsigned)((item + 17U * repeat) & 63U));
      weighted += value * (UINT64_C(0x9e3779b185ebca87) ^ (count + repeat));
      if (value < minimum) minimum = value;
      if (value > maximum) maximum = value;
    }
  }
  printf("%" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64
         " %" PRIu64 "\n",
         count, sum, xor_value, weighted, minimum, maximum);
  free(input);
  return 0;
}
