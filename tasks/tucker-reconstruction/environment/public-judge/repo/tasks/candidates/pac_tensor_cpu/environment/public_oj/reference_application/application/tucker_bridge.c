#include <stdint.h>
#include <stdlib.h>
#include "tapp.h"

int accelbench_tapp_contract(
    int nmode_a, const int64_t *extents_a, const int64_t *strides_a, const double *a,
    int nmode_b, const int64_t *extents_b, const int64_t *strides_b, const double *b,
    int nmode_d, const int64_t *extents_d, const int64_t *strides_d, double *d,
    const int64_t *idx_a, const int64_t *idx_b, const int64_t *idx_d) {
  TAPP_tensor_info info_a = 0, info_b = 0, info_c = 0, info_d = 0;
  TAPP_tensor_product plan = 0;
  TAPP_executor executor = 0;
  TAPP_status status = 0;
  TAPP_error error = 0;
  double alpha = 1.0, beta = 0.0;
  error = TAPP_create_tensor_info(&info_a, TAPP_F64, nmode_a, extents_a, strides_a);
  if (!TAPP_check_success(error)) goto cleanup;
  error = TAPP_create_tensor_info(&info_b, TAPP_F64, nmode_b, extents_b, strides_b);
  if (!TAPP_check_success(error)) goto cleanup;
  error = TAPP_create_tensor_info(&info_c, TAPP_F64, nmode_d, extents_d, strides_d);
  if (!TAPP_check_success(error)) goto cleanup;
  error = TAPP_create_tensor_info(&info_d, TAPP_F64, nmode_d, extents_d, strides_d);
  if (!TAPP_check_success(error)) goto cleanup;
  error = TAPP_create_tensor_product(&plan, 0, TAPP_IDENTITY, info_a, idx_a,
      TAPP_IDENTITY, info_b, idx_b, TAPP_IDENTITY, info_c, idx_d,
      TAPP_IDENTITY, info_d, idx_d, TAPP_DEFAULT_PREC);
  if (!TAPP_check_success(error)) goto cleanup;
  error = TAPP_create_executor(&executor);
  if (!TAPP_check_success(error)) goto cleanup;
  error = TAPP_execute_product(plan, executor, &status, &alpha, a, b, &beta, NULL, d);
cleanup:
  if (executor) TAPP_destroy_executor(executor);
  if (plan) TAPP_destroy_tensor_product(plan);
  if (info_d) TAPP_destroy_tensor_info(info_d);
  if (info_c) TAPP_destroy_tensor_info(info_c);
  if (info_b) TAPP_destroy_tensor_info(info_b);
  if (info_a) TAPP_destroy_tensor_info(info_a);
  return error;
}
