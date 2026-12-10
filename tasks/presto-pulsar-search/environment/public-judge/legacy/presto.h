#ifndef ACCELBENCH_PRESTO_COMPAT_H
#define ACCELBENCH_PRESTO_COMPAT_H

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PI 3.1415926535897932384626433832795028841971693993751
#define TWOPI 6.2831853071795864769252867665590057683943387987502
#define SQRT2 1.4142135623730950488016887242096980785696718753769
#define DEGTORAD 0.017453292519943295769236907684886127134428718885417
#define SOL 299792458.0
#define DBLCORRECT 1e-14
#define NUMLOCPOWAVG 20
#define DELTAAVGBINS 5
#define NUMFINTBINS 16

typedef enum { LOWACC, HIGHACC } presto_interp_acc;
typedef enum { CONV, CORR, INPLACE_CONV, INPLACE_CORR } presto_optype;
typedef enum { FFTDK, FFTD, FFTK, NOFFTS } presto_ffts;
typedef struct { float r; float i; } fcomplex;
typedef struct orbitparams {
    double p, e, x, w, t, pd, wd;
} orbitparams;

fcomplex *gen_cvect(long count);
float *gen_fvect(long count);
void vect_free(void *pointer);
int fresnl(double x, double *s, double *c);
double keplers_eqn(double, double, double, double);
double *dorbint(double, int, double, orbitparams *);
void E_to_v(double *, int, orbitparams *);
void E_to_phib(double *, int, orbitparams *);
int next2_to_n(int);
void realfft(float *, long, int);
void place_complex_kernel(fcomplex *, int, fcomplex *, int);
void spread_no_pad(fcomplex *, int, fcomplex *, int, int);
fcomplex *complex_corr_conv(fcomplex *, fcomplex *, int, presto_ffts, presto_optype);
void fftwcall(fcomplex *, long, int);
#define COMPLEXFFT(data, count, sign) fftwcall((data), (count), (sign))

#endif
