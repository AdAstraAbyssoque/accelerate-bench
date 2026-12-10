/* Host-owned ABI shim for VPIC 1.2's isolated V8 particle-energy kernel. */

#ifndef ACCELBENCH_VPIC_ENERGY_ABI_H
#define ACCELBENCH_VPIC_ENERGY_ABI_H

#include <cstdint>

#define ALIGNED(n)
#define RESTRICT __restrict
#define BEGIN_PRIMITIVE do
#define END_PRIMITIVE while (0)
#define DISTRIBUTE(N, b, p, P, i, n) BEGIN_PRIMITIVE {                 \
    int _N = (N), _b = (b), _p = (p), _P = (P);                      \
    double _t = static_cast<double>(_N / _b) / static_cast<double>(_P); \
    int _i = _b * static_cast<int>(_t * static_cast<double>(_p) + 0.5); \
    (n) = (_p == _P) ? (_N % _b)                                     \
                      : (_b * static_cast<int>(                       \
                                   _t * static_cast<double>(_p + 1) + 0.5) - \
                         _i);                                         \
    (i) = _i;                                                         \
  } END_PRIMITIVE

#define USE_V8_AVX2
#include "v8/v8.h"

typedef struct particle {
  float dx, dy, dz;
  std::int32_t i;
  float ux, uy, uz;
  float w;
} particle_t;

typedef struct interpolator {
  float ex, dexdy, dexdz, d2exdydz;
  float ey, deydz, deydx, d2eydzdx;
  float ez, dezdx, dezdy, d2ezdxdy;
  float cbx, dcbxdx;
  float cby, dcbydy;
  float cbz, dcbzdz;
  float padding[6];
} interpolator_t;

typedef struct energy_p_pipeline_args {
  const particle_t* p;
  const interpolator_t* f;
  double* en;
  float qdt_2mc;
  float msp;
  int np;
} energy_p_pipeline_args_t;

void energy_p_pipeline_v8(
    energy_p_pipeline_args_t* args, int pipeline_rank, int n_pipeline);

static_assert(sizeof(particle_t) == 32, "VPIC particle ABI drift");
static_assert(sizeof(interpolator_t) == 96, "VPIC interpolator ABI drift");

#endif
