#include "nufft_preprocess.h"

#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <vector>

namespace {

constexpr char kInputMagic[8] = {'I', 'A', 'N', 'U', 'F', 'F', 'T', '1'};
constexpr char kOutputMagic[8] = {'I', 'A', 'O', 'U', 'T', '0', '0', '1'};

template <typename T>
bool read_value(T& value) {
  return static_cast<bool>(
      std::cin.read(reinterpret_cast<char*>(&value), sizeof(value)));
}

template <typename T>
bool write_value(const T& value) {
  return static_cast<bool>(
      std::cout.write(reinterpret_cast<const char*>(&value), sizeof(value)));
}

bool checked_bin_count(std::uint32_t ndim, std::uint32_t bins,
                       std::uint64_t& count) {
  count = 1;
  for (std::uint32_t dimension = 0; dimension < ndim; ++dimension) {
    if (bins == 0 || count > std::numeric_limits<std::uint64_t>::max() / bins) {
      return false;
    }
    count *= bins;
  }
  return true;
}

}  // namespace

int main() {
  char magic[8]{};
  std::uint32_t ndim = 0;
  std::uint32_t bins = 0;
  std::uint64_t npoints = 0;
  if (!std::cin.read(magic, sizeof(magic)) ||
      std::memcmp(magic, kInputMagic, sizeof(magic)) != 0 ||
      !read_value(ndim) || !read_value(bins) || !read_value(npoints) ||
      ndim < 1 || ndim > 3 || bins < 2 || bins > 4096 ||
      npoints == 0 || npoints > 100000000) {
    return 10;
  }
  std::uint64_t bin_count = 0;
  if (!checked_bin_count(ndim, bins, bin_count) || bin_count > 100000000) {
    return 11;
  }
  if (npoints > std::numeric_limits<std::size_t>::max() / ndim) {
    return 12;
  }

  std::vector<double> coordinates(static_cast<std::size_t>(npoints * ndim));
  if (!std::cin.read(reinterpret_cast<char*>(coordinates.data()),
                     static_cast<std::streamsize>(coordinates.size() * sizeof(double)))) {
    return 13;
  }
  std::vector<std::uint64_t> sorted_indices(static_cast<std::size_t>(npoints));
  std::vector<std::uint64_t> bin_offsets(static_cast<std::size_t>(bin_count + 1));
  const int status = accelbench_nufft_preprocess(
      ndim, npoints, coordinates.data(), bins, sorted_indices.data(),
      bin_offsets.data());
  if (status != 0) {
    return 20;
  }

  if (!std::cout.write(kOutputMagic, sizeof(kOutputMagic)) ||
      !write_value(npoints) || !write_value(bin_count) ||
      !std::cout.write(reinterpret_cast<const char*>(sorted_indices.data()),
                       static_cast<std::streamsize>(sorted_indices.size() *
                                                    sizeof(std::uint64_t))) ||
      !std::cout.write(reinterpret_cast<const char*>(bin_offsets.data()),
                       static_cast<std::streamsize>(bin_offsets.size() *
                                                    sizeof(std::uint64_t)))) {
    return 21;
  }
  std::cout.flush();
  return std::cout ? 0 : 22;
}
