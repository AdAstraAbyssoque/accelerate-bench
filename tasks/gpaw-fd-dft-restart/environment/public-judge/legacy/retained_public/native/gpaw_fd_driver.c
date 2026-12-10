/* Host-owned driver for GPAW 21.1.0's exact c/bmgs/fd.c kernel. */
#include <inttypes.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "bmgs.h"

#if !defined(USE_GPAW_REFERENCE)
void bmgs_fd(const bmgsstencil *s, const double *a, double *b);
#endif

static const unsigned char payload_magic[16] = {
    'G', 'P', 'A', 'W', '_', 'F', 'D', '_', 'D', 'A', 'T', 'A', '_', 'V', '2', 0};

static void secure_clear(void *pointer, size_t length) {
  volatile unsigned char *bytes = pointer;
  while (length-- > 0) {
    *bytes++ = 0;
  }
}

static int read_exact(FILE *stream, void *value, size_t size, size_t count) {
  return fread(value, size, count, stream) == count;
}

static void reference_fd(const bmgsstencil *stencil, const double *input,
                         double *output) {
  const double *interior =
      input + (stencil->j[0] + stencil->j[1] + stencil->j[2]) / 2;
  for (int x = 0; x < stencil->n[0]; ++x) {
    for (int y = 0; y < stencil->n[1]; ++y) {
      for (int z = 0; z < stencil->n[2]; ++z) {
        const long source_index =
            z + (long)y * (stencil->j[2] + stencil->n[2]) +
            (long)x * (stencil->j[1] +
                       stencil->n[1] * (stencil->j[2] + stencil->n[2]));
        const long output_index =
            z + (long)y * stencil->n[2] +
            (long)x * stencil->n[1] * stencil->n[2];
        double value = 0.0;
        for (int coefficient = 0; coefficient < stencil->ncoefs;
             ++coefficient) {
          value += interior[source_index + stencil->offsets[coefficient]] *
                   stencil->coefs[coefficient];
        }
        output[output_index] = value;
      }
    }
  }
}

static void execute(const bmgsstencil *stencil, const double *input,
                    double *output) {
#if defined(USE_GPAW_REFERENCE)
  reference_fd(stencil, input, output);
#else
  bmgs_fd(stencil, input, output);
#endif
}

int main(int argc, char **argv) {
  _Static_assert(sizeof(long) == sizeof(int64_t), "64-bit long required");
  if (argc != 2) {
    return 64;
  }
  unsigned char magic[sizeof(payload_magic)];
  int32_t dimensions[3], repetitions, coefficient_count;
  int64_t padding[3];
  uint64_t padded_count, output_count;
  double coefficients[25];
  long offsets[25];
  FILE *stream = fopen(argv[1], "rb");
  if (stream == NULL ||
      !read_exact(stream, magic, 1, sizeof(magic)) ||
      !read_exact(stream, dimensions, sizeof(int32_t), 3) ||
      !read_exact(stream, &repetitions, sizeof(repetitions), 1) ||
      !read_exact(stream, &coefficient_count, sizeof(coefficient_count), 1) ||
      !read_exact(stream, padding, sizeof(int64_t), 3) ||
      !read_exact(stream, &padded_count, sizeof(padded_count), 1) ||
      !read_exact(stream, &output_count, sizeof(output_count), 1) ||
      memcmp(magic, payload_magic, sizeof(magic)) != 0 ||
      coefficient_count < 1 || coefficient_count > 25 ||
      dimensions[0] < 12 || dimensions[0] > 192 || dimensions[1] < 12 ||
      dimensions[1] > 192 || dimensions[2] < 12 || dimensions[2] > 192 ||
      repetitions < 1 || repetitions > 20000 || padding[0] < 0 ||
      padding[1] < 0 || padding[2] < 0 ||
      output_count != (uint64_t)dimensions[0] * (uint64_t)dimensions[1] *
                          (uint64_t)dimensions[2] ||
      padded_count < output_count || padded_count > UINT64_C(100000000) ||
      !read_exact(stream, coefficients, sizeof(double),
                  (size_t)coefficient_count) ||
      !read_exact(stream, offsets, sizeof(long), (size_t)coefficient_count)) {
    if (stream != NULL) {
      fclose(stream);
    }
    return 64;
  }

  double *input = malloc((size_t)padded_count * sizeof(double));
  double *output = malloc((size_t)output_count * sizeof(double));
  if (input == NULL || output == NULL ||
      !read_exact(stream, input, sizeof(double), (size_t)padded_count)) {
    free(input);
    free(output);
    fclose(stream);
    return 70;
  }
  const int trailing = fgetc(stream);
  const int read_failed = trailing != EOF || ferror(stream);
  if (fclose(stream) != 0 || read_failed || unlink(argv[1]) != 0) {
    free(input);
    free(output);
    return 64;
  }
  secure_clear(argv[1], strlen(argv[1]));
  secure_clear(magic, sizeof(magic));

  bmgsstencil stencil;
  stencil.ncoefs = coefficient_count;
  stencil.coefs = coefficients;
  stencil.offsets = offsets;
  for (int axis = 0; axis < 3; ++axis) {
    stencil.n[axis] = dimensions[axis];
    stencil.j[axis] = (long)padding[axis];
  }
  for (int repeat = 0; repeat < repetitions; ++repeat) {
    execute(&stencil, input, output);
  }

  long double sum = 0.0L;
  long double sum_abs = 0.0L;
  long double sum_sq = 0.0L;
  long double weighted = 0.0L;
  double max_abs = 0.0;
  for (size_t cell = 0; cell < (size_t)output_count; ++cell) {
    const double value = output[cell];
    if (!isfinite(value)) {
      free(input);
      free(output);
      return 65;
    }
    const double absolute = fabs(value);
    sum += (long double)value;
    sum_abs += (long double)absolute;
    sum_sq += (long double)value * value;
    weighted += (long double)value *
                (long double)((cell * UINT64_C(65537)) % UINT64_C(104729) + 1);
    if (absolute > max_abs) {
      max_abs = absolute;
    }
  }
  printf("%" PRIu64 " %.17g %.17g %.17g %.17g %.17g\n", output_count,
         (double)sum, (double)sum_abs, (double)sum_sq, (double)weighted,
         max_abs);
  free(input);
  free(output);
  return 0;
}
