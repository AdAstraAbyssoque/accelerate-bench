#ifndef ACCELBENCH_THUNDERSVM_SYNCARRAY_ABI_H
#define ACCELBENCH_THUNDERSVM_SYNCARRAY_ABI_H

#include <algorithm>
#include <cstddef>
#include <stdexcept>
#include <vector>

template<typename T>
class SyncArray {
public:
  explicit SyncArray(std::size_t count) : values_(count) {}
  SyncArray() = default;

  const T* host_data() const { return values_.data(); }
  T* host_data() { return values_.data(); }

  void copy_from(const T* source, std::size_t count)
  {
    if (count != values_.size())
      throw std::runtime_error("syncarray_copy_size_mismatch");
    std::copy(source, source + count, values_.begin());
  }

  void copy_from(const SyncArray<T>& source)
  {
    copy_from(source.host_data(), source.size());
  }

  void mem_set(const T& value)
  {
    std::fill(values_.begin(), values_.end(), value);
  }

  void resize(std::size_t count)
  {
    values_.assign(count, T {});
  }

  std::size_t size() const { return values_.size(); }

private:
  std::vector<T> values_;
};

#endif
