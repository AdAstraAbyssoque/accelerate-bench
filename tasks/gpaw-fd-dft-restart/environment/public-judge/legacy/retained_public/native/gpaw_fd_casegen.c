/* Host-only GPAW finite-difference payload generator. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <inttypes.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "bmgs.h"

static const unsigned char payload_magic[16] = {
    'G', 'P', 'A', 'W', '_', 'F', 'D', '_', 'D', 'A', 'T', 'A', '_', 'V', '2', 0};

static uint64_t mix64(uint64_t value) {
  value += UINT64_C(0x9e3779b97f4a7c15);
  value = (value ^ (value >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
  value = (value ^ (value >> 27)) * UINT64_C(0x94d049bb133111eb);
  return value ^ (value >> 31);
}

static double field_value(int x, int y, int z, uint64_t seed) {
  uint64_t key = seed;
  key ^= (uint64_t)(unsigned)x * UINT64_C(0x9e3779b185ebca87);
  key ^= (uint64_t)(unsigned)y * UINT64_C(0xc2b2ae3d27d4eb4f);
  key ^= (uint64_t)(unsigned)z * UINT64_C(0x165667b19e3779f9);
  const double noise = (double)(mix64(key) >> 11) * 0x1.0p-53 - 0.5;
  return noise + 0.15 * sin(0.071 * (double)(x + 2 * y + 3 * z)) +
         0.08 * cos(0.043 * (double)(3 * x - y + 2 * z));
}

static int wrap(int value, int size) {
  const int remainder = value % size;
  return remainder < 0 ? remainder + size : remainder;
}

static int parse_int(const char *text, int *value) {
  char *end = NULL;
  const long parsed = strtol(text, &end, 10);
  if (end == text || *end != 0 || parsed < INT32_MIN || parsed > INT32_MAX) {
    return 0;
  }
  *value = (int)parsed;
  return 1;
}

static int parse_double(const char *text, double *value) {
  char *end = NULL;
  const double parsed = strtod(text, &end);
  if (end == text || *end != 0 || !isfinite(parsed)) {
    return 0;
  }
  *value = parsed;
  return 1;
}

static int parse_seed(const char *text, uint64_t *value) {
  char *end = NULL;
  const uintmax_t parsed = strtoumax(text, &end, 10);
  if (end == text || *end != 0 || parsed == 0 || parsed > UINT64_MAX) {
    return 0;
  }
  *value = (uint64_t)parsed;
  return 1;
}

static int prepare_laplacian(int order, double scale, const double h[3],
                             const int n[3], bmgsstencil *stencil,
                             double coefficients[25], long offsets[25]) {
  static const double laplace[4][5] = {
      {-2.0, 1.0, 0.0, 0.0, 0.0},
      {-5.0 / 2.0, 4.0 / 3.0, -1.0 / 12.0, 0.0, 0.0},
      {-49.0 / 18.0, 3.0 / 2.0, -3.0 / 20.0, 1.0 / 90.0, 0.0},
      {-205.0 / 72.0, 8.0 / 5.0, -1.0 / 5.0, 8.0 / 315.0,
       -1.0 / 560.0}};
  const int radius = (order - 1) / 2;
  if (radius < 1 || radius > 4 || order != 2 * radius + 1) {
    return 0;
  }
  const long stride[3] = {(long)(n[2] + 2 * radius) *
                              (long)(n[1] + 2 * radius),
                          n[2] + 2 * radius, 1};
  const double inverse_h2[3] = {1.0 / (h[0] * h[0]),
                                 1.0 / (h[1] * h[1]),
                                 1.0 / (h[2] * h[2])};
  int count = 0;
  for (int distance = 1; distance <= radius; ++distance) {
    const double coefficient = scale * laplace[radius - 1][distance];
    for (int axis = 0; axis < 3; ++axis) {
      coefficients[count] = coefficient * inverse_h2[axis];
      offsets[count++] = -distance * stride[axis];
      coefficients[count] = coefficient * inverse_h2[axis];
      offsets[count++] = distance * stride[axis];
    }
  }
  coefficients[count] = scale * laplace[radius - 1][0] *
                        (inverse_h2[0] + inverse_h2[1] + inverse_h2[2]);
  offsets[count++] = 0;
  stencil->ncoefs = count;
  stencil->coefs = coefficients;
  stencil->offsets = offsets;
  for (int axis = 0; axis < 3; ++axis) {
    stencil->n[axis] = n[axis];
    stencil->j[axis] = 2L * radius * stride[axis];
  }
  return radius;
}

static int prepare_gradient(int direction, double scale, const double h[3],
                            const int n[3], bmgsstencil *stencil,
                            double coefficients[25], long offsets[25]) {
  if (direction < 0 || direction > 2) {
    return 0;
  }
  const int radius = 1;
  const long stride[3] = {(long)(n[2] + 2) * (long)(n[1] + 2), n[2] + 2, 1};
  coefficients[0] = 0.5 * scale / h[direction];
  coefficients[1] = -coefficients[0];
  offsets[0] = stride[direction];
  offsets[1] = -stride[direction];
  stencil->ncoefs = 2;
  stencil->coefs = coefficients;
  stencil->offsets = offsets;
  for (int axis = 0; axis < 3; ++axis) {
    stencil->n[axis] = n[axis];
    stencil->j[axis] = 2L * radius * stride[axis];
  }
  return radius;
}

static int write_exact(FILE *stream, const void *value, size_t size,
                       size_t count) {
  return fwrite(value, size, count, stream) == count;
}

int main(int argc, char **argv) {
  _Static_assert(sizeof(long) == sizeof(int64_t), "64-bit long required");
  if (argc != 14) {
    return 64;
  }
  int operator_kind, order, direction, n[3], repetitions;
  double h[3], scale;
  uint64_t seed;
  if (!parse_int(argv[2], &operator_kind) || !parse_int(argv[3], &order) ||
      !parse_int(argv[4], &direction) || !parse_int(argv[5], &n[0]) ||
      !parse_int(argv[6], &n[1]) || !parse_int(argv[7], &n[2]) ||
      !parse_double(argv[8], &h[0]) || !parse_double(argv[9], &h[1]) ||
      !parse_double(argv[10], &h[2]) || !parse_double(argv[11], &scale) ||
      !parse_int(argv[12], &repetitions) || !parse_seed(argv[13], &seed) ||
      (operator_kind != 0 && operator_kind != 1) || n[0] < 12 || n[0] > 192 ||
      n[1] < 12 || n[1] > 192 || n[2] < 12 || n[2] > 192 || h[0] < 0.1 ||
      h[0] > 1.5 || h[1] < 0.1 || h[1] > 1.5 || h[2] < 0.1 || h[2] > 1.5 ||
      fabs(scale) < 0.01 || fabs(scale) > 4.0 || repetitions < 1 ||
      repetitions > 20000) {
    return 64;
  }

  bmgsstencil stencil;
  double coefficients[25];
  long offsets[25];
  const int radius =
      operator_kind == 0
          ? prepare_laplacian(order, scale, h, n, &stencil, coefficients,
                              offsets)
          : prepare_gradient(direction, scale, h, n, &stencil, coefficients,
                             offsets);
  if (radius == 0 || (operator_kind == 1 && order != 3)) {
    return 64;
  }

  const uint64_t padded_count = (uint64_t)(n[0] + 2 * radius) *
                                (uint64_t)(n[1] + 2 * radius) *
                                (uint64_t)(n[2] + 2 * radius);
  const uint64_t output_count =
      (uint64_t)n[0] * (uint64_t)n[1] * (uint64_t)n[2];
  double *input = malloc((size_t)padded_count * sizeof(double));
  if (input == NULL) {
    return 70;
  }
  size_t index = 0;
  for (int x = -radius; x < n[0] + radius; ++x) {
    for (int y = -radius; y < n[1] + radius; ++y) {
      for (int z = -radius; z < n[2] + radius; ++z) {
        input[index++] = field_value(wrap(x, n[0]), wrap(y, n[1]),
                                     wrap(z, n[2]), seed);
      }
    }
  }

  const int descriptor =
      open(argv[1], O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0400);
  if (descriptor < 0) {
    free(input);
    return 74;
  }
  FILE *stream = fdopen(descriptor, "wb");
  int32_t dimensions[3] = {n[0], n[1], n[2]};
  const int32_t repeat_count = repetitions;
  const int32_t coefficient_count = stencil.ncoefs;
  int64_t padding[3] = {stencil.j[0], stencil.j[1], stencil.j[2]};
  const int written = stream != NULL &&
                      write_exact(stream, payload_magic, 1, sizeof(payload_magic)) &&
                      write_exact(stream, dimensions, sizeof(int32_t), 3) &&
                      write_exact(stream, &repeat_count, sizeof(repeat_count), 1) &&
                      write_exact(stream, &coefficient_count,
                                  sizeof(coefficient_count), 1) &&
                      write_exact(stream, padding, sizeof(int64_t), 3) &&
                      write_exact(stream, &padded_count, sizeof(padded_count), 1) &&
                      write_exact(stream, &output_count, sizeof(output_count), 1) &&
                      write_exact(stream, coefficients, sizeof(double),
                                  (size_t)stencil.ncoefs) &&
                      write_exact(stream, offsets, sizeof(long),
                                  (size_t)stencil.ncoefs) &&
                      write_exact(stream, input, sizeof(double),
                                  (size_t)padded_count) &&
                      fflush(stream) == 0 && fsync(descriptor) == 0;
  const int closed = stream != NULL ? fclose(stream) : close(descriptor);
  free(input);
  if (!written || closed != 0) {
    unlink(argv[1]);
    return 74;
  }
  return 0;
}
