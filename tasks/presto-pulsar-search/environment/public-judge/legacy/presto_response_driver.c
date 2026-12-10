#include <errno.h>
#include <float.h>
#include <stdint.h>

#include "presto.h"

#ifndef USE_PRESTO_REFERENCE
fcomplex *gen_r_response(double roffset, int numbetween, int numkern);
#endif

static int parse_int(const char *text, int minimum, int maximum, int *value)
{
    char *end = NULL;
    long parsed;

    errno = 0;
    parsed = strtol(text, &end, 10);
    if (errno || end == text || *end != '\0' || parsed < minimum || parsed > maximum)
        return 0;
    *value = (int) parsed;
    return 1;
}

static int parse_double(const char *text, double minimum, double maximum, double *value)
{
    char *end = NULL;
    double parsed;

    errno = 0;
    parsed = strtod(text, &end);
    if (errno || end == text || *end != '\0' || !isfinite(parsed) || parsed < minimum || parsed > maximum)
        return 0;
    *value = parsed;
    return 1;
}

#ifdef USE_PRESTO_REFERENCE
static fcomplex *reference_response(double roffset, int numbetween, int numkern)
{
    fcomplex *response = gen_cvect(numkern);
    double startr = PI * (numkern / (double) (2 * numbetween) + roffset);
    double delta = -PI / numbetween;

    if (response == NULL)
        return NULL;
    for (int index = 0; index < numkern; ++index) {
        double r = startr + index * delta;
        double sinc = r == 0.0 ? 1.0 : sin(r) / r;
        response[index].r = (float) (cos(r) * sinc);
        response[index].i = (float) (sin(r) * sinc);
    }
    if (roffset < 1.0e-3) {
        double square = roffset * roffset;
        response[numkern / 2].r = (float) (1.0 - 6.579736267392905746 * square);
        response[numkern / 2].i = (float) (roffset * (PI - 10.335425560099940058 * square));
    }
    return response;
}
#endif

int main(int argc, char **argv)
{
    int numbetween, numkern, offset_count;
    double offset_start, offset_step;
    uint64_t count = 0;
    double sum_real = 0.0, sum_imag = 0.0, power_sum = 0.0;
    double weighted_sum = 0.0, max_abs = 0.0;

    if (argc != 6 ||
        !parse_int(argv[1], 1, 64, &numbetween) ||
        !parse_int(argv[2], 32, 16384, &numkern) ||
        !parse_int(argv[3], 1, 1000000, &offset_count) ||
        !parse_double(argv[4], 0.0, 0.9999999999999999, &offset_start) ||
        !parse_double(argv[5], 1.0e-12, 0.9999999999999999, &offset_step) ||
        numkern % (2 * numbetween) != 0)
        return 2;

    for (int bank = 0; bank < offset_count; ++bank) {
        double offset = fmod(offset_start + bank * offset_step, 1.0);
#ifdef USE_PRESTO_REFERENCE
        fcomplex *response = reference_response(offset, numbetween, numkern);
#else
        fcomplex *response = gen_r_response(offset, numbetween, numkern);
#endif
        if (response == NULL)
            return 3;
        for (int index = 0; index < numkern; ++index) {
            double real = response[index].r;
            double imaginary = response[index].i;
            double magnitude = hypot(real, imaginary);
            double weight = 1.0 + (index % 17) + (bank % 13) * 0.03125;
            sum_real += real;
            sum_imag += imaginary;
            power_sum += real * real + imaginary * imaginary;
            weighted_sum += weight * (real + 0.5 * imaginary);
            if (magnitude > max_abs)
                max_abs = magnitude;
            ++count;
        }
        vect_free(response);
    }
    if (!isfinite(sum_real) || !isfinite(sum_imag) || !isfinite(power_sum) ||
        !isfinite(weighted_sum) || !isfinite(max_abs))
        return 4;
    printf("%llu %.17g %.17g %.17g %.17g %.17g\n",
           (unsigned long long) count, sum_real, sum_imag, power_sum,
           weighted_sum, max_abs);
    return 0;
}
