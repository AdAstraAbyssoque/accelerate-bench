#ifndef ACCELBENCH_NUFFT_PREPROCESS_H
#define ACCELBENCH_NUFFT_PREPROCESS_H

#include <cstdint>

extern "C" int accelbench_nufft_preprocess(
    std::uint32_t ndim,
    std::uint64_t npoints,
    const double* coordinates,
    std::uint32_t bins_per_dimension,
    std::uint64_t* sorted_indices,
    std::uint64_t* bin_offsets);

#endif
