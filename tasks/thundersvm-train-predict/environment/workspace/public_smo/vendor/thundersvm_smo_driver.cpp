#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

#ifndef THUNDERSVM_REFERENCE
#include <thundersvm/kernel/smo_kernel.h>
#endif

namespace {

constexpr std::array<char, 8> MAGIC {'T', 'S', 'M', 'O', 'V', '1', '\0', '\0'};

enum class Family : std::uint32_t {
  C_SMO = 1,
  NU_SMO = 2,
  UPDATE_SORT = 3,
};

struct Header {
  std::array<char, 8> magic;
  std::uint32_t family;
  std::uint32_t size;
  std::uint32_t working_set;
  std::uint32_t repetitions;
  std::uint32_t max_iter;
  float gamma;
  double epsilon;
  double cp;
  double cn;
};

struct Input {
  Family family;
  std::uint32_t size;
  std::uint32_t working_set;
  std::uint32_t repetitions;
  std::uint32_t max_iter;
  float gamma;
  double epsilon;
  double cp;
  double cn;
  std::vector<int> labels;
  std::vector<double> f_initial;
  std::vector<double> alpha_initial;
  std::vector<int> working_indices;
  std::vector<float> diagonal;
  std::vector<float> kernel_rows;
};

struct Result {
  std::uint64_t sample_count = 0;
  double alpha_sum = 0.0;
  double alpha_weighted = 0.0;
  double diff_sum = 0.0;
  double f_sum = 0.0;
  double f_weighted = 0.0;
  double index_weighted = 0.0;
  double max_abs = 0.0;
};

std::uint64_t next_u64(std::uint64_t& state)
{
  state ^= state >> 12;
  state ^= state << 25;
  state ^= state >> 27;
  return state * 2685821657736338717ULL;
}

double uniform(std::uint64_t& state)
{
  return std::ldexp(static_cast<double>(next_u64(state) >> 11), -53);
}

template<class T>
void write_value(std::ofstream& output, const T& value)
{
  output.write(reinterpret_cast<const char*>(&value), sizeof(value));
  if (!output)
    throw std::runtime_error("input_write_failed");
}

template<class T>
void write_vector(std::ofstream& output, const std::vector<T>& values)
{
  if (!values.empty()) {
    output.write(reinterpret_cast<const char*>(values.data()),
      static_cast<std::streamsize>(values.size() * sizeof(T)));
  }
  if (!output)
    throw std::runtime_error("input_write_failed");
}

template<class T>
T read_value(std::ifstream& input)
{
  T value {};
  input.read(reinterpret_cast<char*>(&value), sizeof(value));
  if (!input)
    throw std::runtime_error("input_read_failed");
  return value;
}

template<class T>
std::vector<T> read_vector(std::ifstream& input, std::size_t count)
{
  if (count > 40'000'000)
    throw std::runtime_error("input_size_invalid");
  std::vector<T> values(count);
  if (count > 0) {
    input.read(reinterpret_cast<char*>(values.data()),
      static_cast<std::streamsize>(values.size() * sizeof(T)));
  }
  if (!input)
    throw std::runtime_error("input_read_failed");
  return values;
}

Family parse_family(const std::string& value)
{
  if (value == "c_smo_binary")
    return Family::C_SMO;
  if (value == "nu_smo_binary")
    return Family::NU_SMO;
  if (value == "gradient_update_sort")
    return Family::UPDATE_SORT;
  throw std::runtime_error("family_invalid");
}

void validate_shape(Family family, std::uint32_t size,
  std::uint32_t working_set, std::uint32_t repetitions,
  std::uint32_t max_iter)
{
  if (size < 8 || size > 200'000 || working_set < 4 ||
      working_set > size || working_set > 4'096 || working_set % 2 != 0 ||
      repetitions == 0 || repetitions > 2'000 || max_iter == 0 ||
      max_iter > 100'000 ||
      static_cast<std::uint64_t>(size) * working_set > 40'000'000ULL)
    throw std::runtime_error("shape_invalid");
  if (family != Family::UPDATE_SORT && working_set != size)
    throw std::runtime_error("shape_invalid");
}

Input generate(Family family, std::uint32_t size, std::uint32_t working_set,
  std::uint32_t repetitions, std::uint32_t max_iter, std::uint64_t seed)
{
  validate_shape(family, size, working_set, repetitions, max_iter);
  std::uint64_t state = seed == 0 ? 0x72b4a6c39d1e8f05ULL : seed;
  Input result {family, size, working_set, repetitions, max_iter,
    static_cast<float>(0.08 + 0.12 * uniform(state)), 1.0e-5, 1.0, 1.0,
    std::vector<int>(size), std::vector<double>(size),
    std::vector<double>(std::max(size, working_set)),
    std::vector<int>(working_set), std::vector<float>(size, 1.0f),
    std::vector<float>(static_cast<std::size_t>(working_set) * size)};

  std::vector<std::array<double, 4>> features(size);
  for (std::uint32_t i = 0; i < size; ++i) {
    result.labels[i] = (i % 2 == 0) ? 1 : -1;
    result.f_initial[i] = family == Family::C_SMO
      ? -static_cast<double>(result.labels[i])
      : (2.0 * uniform(state) - 1.0) + 0.08 * result.labels[i];
    result.alpha_initial[i] = family == Family::NU_SMO
      ? 0.35 + 0.30 * uniform(state)
      : 0.0;
    for (double& coordinate : features[i])
      coordinate = 2.0 * uniform(state) - 1.0;
    features[i][0] += result.labels[i] * 0.17;
  }
  for (std::uint32_t i = 0; i < working_set; ++i) {
    result.working_indices[i] = static_cast<int>(i);
    if (family == Family::UPDATE_SORT)
      result.alpha_initial[i] = 0.12 * (2.0 * uniform(state) - 1.0);
  }
  for (std::uint32_t row = 0; row < working_set; ++row) {
    for (std::uint32_t column = 0; column < size; ++column) {
      double distance = 0.0;
      for (std::size_t axis = 0; axis < features[row].size(); ++axis) {
        const double delta = features[row][axis] - features[column][axis];
        distance += delta * delta;
      }
      result.kernel_rows[static_cast<std::size_t>(row) * size + column] =
        std::exp(-result.gamma * static_cast<float>(distance));
    }
  }
  return result;
}

void save_input(const Input& value, const std::string& path)
{
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output)
    throw std::runtime_error("input_open_failed");
  const Header header {MAGIC, static_cast<std::uint32_t>(value.family),
    value.size, value.working_set, value.repetitions, value.max_iter,
    value.gamma, value.epsilon, value.cp, value.cn};
  write_value(output, header);
  write_vector(output, value.labels);
  write_vector(output, value.f_initial);
  write_vector(output, value.alpha_initial);
  write_vector(output, value.working_indices);
  write_vector(output, value.diagonal);
  write_vector(output, value.kernel_rows);
}

Input load_input(const std::string& path)
{
  std::ifstream stream(path, std::ios::binary);
  if (!stream)
    throw std::runtime_error("input_open_failed");
  const Header header = read_value<Header>(stream);
  if (header.magic != MAGIC || header.family < 1 || header.family > 3)
    throw std::runtime_error("input_header_invalid");
  const Family family = static_cast<Family>(header.family);
  validate_shape(family, header.size, header.working_set,
    header.repetitions, header.max_iter);
  Input result {family, header.size, header.working_set, header.repetitions,
    header.max_iter, header.gamma, header.epsilon, header.cp, header.cn,
    read_vector<int>(stream, header.size),
    read_vector<double>(stream, header.size),
    read_vector<double>(stream, std::max(header.size, header.working_set)),
    read_vector<int>(stream, header.working_set),
    read_vector<float>(stream, header.size),
    read_vector<float>(stream,
      static_cast<std::size_t>(header.working_set) * header.size)};
  if (stream.peek() != std::ifstream::traits_type::eof())
    throw std::runtime_error("input_trailing_bytes");
  stream.close();
  if (std::remove(path.c_str()) != 0)
    throw std::runtime_error("input_unlink_failed");
  return result;
}

bool is_up(double a, double y, double cp, double cn)
{
  return (y > 0 && a < cp) || (y < 0 && a > 0);
}

bool is_low(double a, double y, double cp, double cn)
{
  return (y > 0 && a > 0) || (y < 0 && a < cn);
}

void reference_c_smo(const std::vector<int>& label, std::vector<double>& f_val,
  std::vector<double>& alpha, std::vector<double>& alpha_diff,
  const std::vector<int>& working_set, double cp, double cn,
  const std::vector<float>& kernel_rows, const std::vector<float>& diagonal,
  int row_len, double eps, std::vector<double>& diff, int max_iter)
{
  const int ws_size = static_cast<int>(working_set.size());
  std::vector<float> kd(ws_size);
  std::vector<double> old(ws_size), selected_kernel(ws_size), local_f(ws_size),
    local_y(ws_size), local_alpha(ws_size);
  for (int tid = 0; tid < ws_size; ++tid) {
    const int index = working_set[tid];
    local_f[tid] = f_val[index];
    old[tid] = local_alpha[tid] = alpha[index];
    local_y[tid] = label[index];
    kd[tid] = diagonal[index];
  }
  double local_eps = 0.0;
  int iteration = 0;
  for (;;) {
    int i = 0;
    double upper = std::numeric_limits<double>::infinity();
    for (int tid = 0; tid < ws_size; ++tid) {
      if (is_up(local_alpha[tid], local_y[tid], cp, cn) &&
          local_f[tid] < upper) {
        upper = local_f[tid];
        i = tid;
      }
    }
    for (int tid = 0; tid < ws_size; ++tid)
      selected_kernel[tid] = kernel_rows[static_cast<std::size_t>(row_len) * i + working_set[tid]];
    double lower = -std::numeric_limits<double>::infinity();
    for (int tid = 0; tid < ws_size; ++tid) {
      if (is_low(local_alpha[tid], local_y[tid], cp, cn) &&
          local_f[tid] > lower)
        lower = local_f[tid];
    }
    const double local_diff = lower - upper;
    if (iteration == 0) {
      local_eps = std::max(eps, 0.1 * local_diff);
      diff[0] = local_diff;
    }
    if (iteration > max_iter || local_diff < local_eps) {
      for (int tid = 0; tid < ws_size; ++tid) {
        const int index = working_set[tid];
        alpha_diff[tid] = -(local_alpha[tid] - old[tid]) * local_y[tid];
        alpha[index] = local_alpha[tid];
      }
      diff[1] = iteration;
      return;
    }
    int j = 0;
    double minimum = std::numeric_limits<double>::infinity();
    for (int tid = 0; tid < ws_size; ++tid) {
      if (-upper > -local_f[tid] &&
          is_low(local_alpha[tid], local_y[tid], cp, cn)) {
        const double a = kd[i] + kd[tid] - 2.0 * selected_kernel[tid];
        const double b = -upper + local_f[tid];
        const double candidate = -b * b / a;
        if (candidate < minimum) {
          minimum = candidate;
          j = tid;
        }
      }
    }
    const double delta_i = local_y[i] > 0 ? cp - local_alpha[i] : local_alpha[i];
    const double delta_j = std::min(
      local_y[j] > 0 ? local_alpha[j] : cn - local_alpha[j],
      (-upper + local_f[j]) /
        (kd[i] + kd[j] - 2.0 * selected_kernel[j]));
    const double step = std::min(delta_i, delta_j);
    local_alpha[i] += step * local_y[i];
    local_alpha[j] -= step * local_y[j];
    for (int tid = 0; tid < ws_size; ++tid) {
      const float other = kernel_rows[static_cast<std::size_t>(row_len) * j + working_set[tid]];
      local_f[tid] -= step * (other - selected_kernel[tid]);
    }
    ++iteration;
  }
}

void reference_nu_smo(const std::vector<int>& labels,
  std::vector<double>& f_val, std::vector<double>& alpha,
  std::vector<double>& alpha_diff, const std::vector<int>& working_set,
  double c, const std::vector<float>& kernel_rows,
  const std::vector<float>& diagonal, int row_len, double eps,
  std::vector<double>& diff, int max_iter)
{
  const int ws_size = static_cast<int>(working_set.size());
  std::vector<float> kd(ws_size), positive_kernel(ws_size),
    negative_kernel(ws_size);
  std::vector<double> old(ws_size), local_f(ws_size);
  for (int tid = 0; tid < ws_size; ++tid) {
    const int index = working_set[tid];
    local_f[tid] = f_val[index];
    old[tid] = alpha[index];
    kd[tid] = diagonal[index];
  }
  double local_eps = 0.0;
  int iteration = 0;
  for (;;) {
    int ip = 0;
    int in = 0;
    double upper_p = std::numeric_limits<double>::infinity();
    double upper_n = std::numeric_limits<double>::infinity();
    for (int tid = 0; tid < ws_size; ++tid) {
      const int index = working_set[tid];
      if (labels[index] > 0 && alpha[index] < c && local_f[tid] < upper_p) {
        ip = tid;
        upper_p = local_f[tid];
      }
      if (labels[index] < 0 && alpha[index] > 0 && local_f[tid] < upper_n) {
        in = tid;
        upper_n = local_f[tid];
      }
    }
    for (int tid = 0; tid < ws_size; ++tid) {
      positive_kernel[tid] = kernel_rows[static_cast<std::size_t>(row_len) * ip + working_set[tid]];
      negative_kernel[tid] = kernel_rows[static_cast<std::size_t>(row_len) * in + working_set[tid]];
    }
    double lower_p = -std::numeric_limits<double>::infinity();
    double lower_n = -std::numeric_limits<double>::infinity();
    for (int tid = 0; tid < ws_size; ++tid) {
      const int index = working_set[tid];
      if (labels[index] > 0 && alpha[index] > 0)
        lower_p = std::max(lower_p, local_f[tid]);
      if (labels[index] < 0 && alpha[index] < c)
        lower_n = std::max(lower_n, local_f[tid]);
    }
    const double local_diff = std::max(lower_p - upper_p, lower_n - upper_n);
    if (iteration == 0) {
      local_eps = std::max(eps, 0.1 * local_diff);
      diff[0] = local_diff;
    }
    if (iteration > max_iter || local_diff < local_eps) {
      for (int tid = 0; tid < ws_size; ++tid) {
        const int index = working_set[tid];
        alpha_diff[tid] = -(alpha[index] - old[tid]) * labels[index];
      }
      return;
    }
    int jp = 0;
    int jn = 0;
    double score_p = std::numeric_limits<double>::infinity();
    double score_n = std::numeric_limits<double>::infinity();
    for (int tid = 0; tid < ws_size; ++tid) {
      const int index = working_set[tid];
      if (-upper_p > -local_f[tid] && labels[index] > 0 && alpha[index] > 0) {
        const double a = kd[ip] + kd[tid] - 2.0 * positive_kernel[tid];
        const double b = -upper_p + local_f[tid];
        const double candidate = -b * b / a;
        if (candidate < score_p) {
          jp = tid;
          score_p = candidate;
        }
      }
      if (-upper_n > -local_f[tid] && labels[index] < 0 && alpha[index] < c) {
        const double a = kd[ip] + kd[tid] - 2.0 * positive_kernel[tid];
        const double b = -upper_n + local_f[tid];
        const double candidate = -b * b / a;
        if (candidate < score_n) {
          jn = tid;
          score_n = candidate;
        }
      }
    }
    int i = in;
    int j = jn;
    double upper = upper_n;
    const std::vector<float>* selected = &negative_kernel;
    if (score_p < score_n) {
      i = ip;
      j = jp;
      upper = upper_p;
      selected = &positive_kernel;
    }
    const int index_i = working_set[i];
    const int index_j = working_set[j];
    const double delta_i = labels[index_i] > 0 ? c - alpha[index_i] : alpha[index_i];
    const double delta_j = std::min(
      labels[index_j] > 0 ? alpha[index_j] : c - alpha[index_j],
      (-upper + local_f[j]) /
        (kd[i] + kd[j] - 2.0 * (*selected)[j]));
    const double step = std::min(delta_i, delta_j);
    alpha[index_i] += step * labels[index_i];
    alpha[index_j] -= step * labels[index_j];
    for (int tid = 0; tid < ws_size; ++tid) {
      const int index = working_set[tid];
      const float other = kernel_rows[static_cast<std::size_t>(row_len) * j + index];
      local_f[tid] -= step * (other - (*selected)[tid]);
    }
    ++iteration;
  }
}

void reference_update(std::vector<double>& f,
  const std::vector<double>& alpha_diff, const std::vector<float>& rows,
  int n_instances)
{
  for (int index = 0; index < n_instances; ++index) {
    double sum = 0.0;
    for (std::size_t row = 0; row < alpha_diff.size(); ++row) {
      if (alpha_diff[row] != 0.0)
        sum += alpha_diff[row] * rows[row * n_instances + index];
    }
    f[index] -= sum;
  }
}

void reference_sort(const std::vector<double>& values, std::vector<int>& indices)
{
  std::vector<std::pair<double, int>> pairs;
  pairs.reserve(values.size());
  for (std::size_t i = 0; i < values.size(); ++i)
    pairs.emplace_back(values[i], indices[i]);
  std::sort(pairs.begin(), pairs.end());
  for (std::size_t i = 0; i < indices.size(); ++i)
    indices[i] = pairs[i].second;
}

void accumulate(Result& result, const std::vector<double>& alpha,
  const std::vector<double>& f, const std::vector<double>& diff,
  const std::vector<int>& indices)
{
  std::uint64_t offset = result.sample_count;
  for (std::size_t i = 0; i < alpha.size(); ++i) {
    result.alpha_sum += alpha[i];
    result.alpha_weighted += alpha[i] * static_cast<double>(1 + (offset + i) % 257);
    result.max_abs = std::max(result.max_abs, std::abs(alpha[i]));
  }
  offset += alpha.size();
  for (std::size_t i = 0; i < f.size(); ++i) {
    result.f_sum += f[i];
    result.f_weighted += f[i] * static_cast<double>(1 + (offset + i) % 263);
    result.max_abs = std::max(result.max_abs, std::abs(f[i]));
  }
  offset += f.size();
  for (std::size_t i = 0; i < diff.size(); ++i) {
    result.diff_sum += diff[i] * static_cast<double>(1 + i);
    result.max_abs = std::max(result.max_abs, std::abs(diff[i]));
  }
  for (std::size_t i = 0; i < indices.size(); ++i)
    result.index_weighted += static_cast<double>(indices[i]) * (1 + (offset + i) % 269);
  result.sample_count += alpha.size() + f.size() + diff.size() + indices.size();
}

Result run(const Input& input)
{
  Result result;
  for (std::uint32_t repeat = 0; repeat < input.repetitions; ++repeat) {
    std::vector<double> alpha = input.alpha_initial;
    std::vector<double> f = input.f_initial;
    std::vector<double> alpha_diff(input.working_set, 0.0);
    std::vector<double> diff(2, 0.0);
    std::vector<int> indices(input.size);
    for (std::uint32_t i = 0; i < input.size; ++i)
      indices[i] = static_cast<int>(i);
#ifdef THUNDERSVM_REFERENCE
    if (input.family == Family::C_SMO) {
      reference_c_smo(input.labels, f, alpha, alpha_diff,
        input.working_indices, input.cp, input.cn, input.kernel_rows,
        input.diagonal, static_cast<int>(input.size), input.epsilon, diff,
        static_cast<int>(input.max_iter));
    } else if (input.family == Family::NU_SMO) {
      reference_nu_smo(input.labels, f, alpha, alpha_diff,
        input.working_indices, input.cp, input.kernel_rows, input.diagonal,
        static_cast<int>(input.size), input.epsilon, diff,
        static_cast<int>(input.max_iter));
    } else {
      alpha_diff.assign(input.alpha_initial.begin(),
        input.alpha_initial.begin() + input.working_set);
      reference_update(f, alpha_diff, input.kernel_rows,
        static_cast<int>(input.size));
      reference_sort(f, indices);
    }
#else
    SyncArray<int> labels(input.labels.size());
    SyncArray<double> f_values(f.size());
    SyncArray<double> alpha_values(alpha.size());
    SyncArray<double> alpha_differences(alpha_diff.size());
    SyncArray<int> working(input.working_indices.size());
    SyncArray<float> rows(input.kernel_rows.size());
    SyncArray<float> diagonal(input.diagonal.size());
    SyncArray<double> differences(diff.size());
    SyncArray<int> sorted_indices(indices.size());
    labels.copy_from(input.labels.data(), input.labels.size());
    f_values.copy_from(f.data(), f.size());
    alpha_values.copy_from(alpha.data(), alpha.size());
    alpha_differences.copy_from(alpha_diff.data(), alpha_diff.size());
    working.copy_from(input.working_indices.data(), input.working_indices.size());
    rows.copy_from(input.kernel_rows.data(), input.kernel_rows.size());
    diagonal.copy_from(input.diagonal.data(), input.diagonal.size());
    differences.copy_from(diff.data(), diff.size());
    sorted_indices.copy_from(indices.data(), indices.size());
    if (input.family == Family::C_SMO) {
      svm_kernel::c_smo_solve(labels, f_values, alpha_values,
        alpha_differences, working, input.cp, input.cn, rows, diagonal,
        static_cast<int>(input.size), input.epsilon, differences,
        static_cast<int>(input.max_iter));
    } else if (input.family == Family::NU_SMO) {
      svm_kernel::nu_smo_solve(labels, f_values, alpha_values,
        alpha_differences, working, input.cp, rows, diagonal,
        static_cast<int>(input.size), input.epsilon, differences,
        static_cast<int>(input.max_iter));
    } else {
      alpha_diff.assign(input.alpha_initial.begin(),
        input.alpha_initial.begin() + input.working_set);
      alpha_differences.copy_from(alpha_diff.data(), alpha_diff.size());
      svm_kernel::update_f(f_values, alpha_differences, rows,
        static_cast<int>(input.size));
      svm_kernel::sort_f(f_values, sorted_indices);
    }
    alpha.assign(alpha_values.host_data(),
      alpha_values.host_data() + alpha_values.size());
    f.assign(f_values.host_data(), f_values.host_data() + f_values.size());
    diff.assign(differences.host_data(),
      differences.host_data() + differences.size());
    indices.assign(sorted_indices.host_data(),
      sorted_indices.host_data() + sorted_indices.size());
#endif
    accumulate(result, alpha, f, diff, indices);
  }
  return result;
}

std::uint32_t parse_u32(const char* value)
{
  const unsigned long parsed = std::stoul(value);
  if (parsed > std::numeric_limits<std::uint32_t>::max())
    throw std::runtime_error("integer_invalid");
  return static_cast<std::uint32_t>(parsed);
}

std::uint64_t parse_u64(const char* value)
{
  return std::stoull(value);
}

} // namespace

int main(int argc, char** argv)
{
  try {
    if (argc == 15 && std::string(argv[1]) == "--generate-input" &&
        std::string(argv[3]) == "--family" &&
        std::string(argv[5]) == "--size" &&
        std::string(argv[7]) == "--working-set" &&
        std::string(argv[9]) == "--repetitions" &&
        std::string(argv[11]) == "--max-iter" &&
        std::string(argv[13]) == "--seed") {
      save_input(generate(parse_family(argv[4]), parse_u32(argv[6]),
        parse_u32(argv[8]), parse_u32(argv[10]), parse_u32(argv[12]),
        parse_u64(argv[14])), argv[2]);
      return 0;
    }
    if (argc != 3 || std::string(argv[1]) != "--input")
      throw std::runtime_error("arguments_invalid");
    const Input input = load_input(argv[2]);
    const auto started = std::chrono::steady_clock::now();
    const Result result = run(input);
    const double seconds = std::chrono::duration<double>(
      std::chrono::steady_clock::now() - started).count();
    if (!std::isfinite(result.alpha_sum) ||
        !std::isfinite(result.alpha_weighted) ||
        !std::isfinite(result.diff_sum) || !std::isfinite(result.f_sum) ||
        !std::isfinite(result.f_weighted) ||
        !std::isfinite(result.index_weighted) ||
        !std::isfinite(result.max_abs))
      throw std::runtime_error("result_nonfinite");
    std::cout << std::setprecision(17)
              << "{\"alpha_sum\":" << result.alpha_sum
              << ",\"alpha_weighted\":" << result.alpha_weighted
              << ",\"diff_sum\":" << result.diff_sum
              << ",\"f_sum\":" << result.f_sum
              << ",\"f_weighted\":" << result.f_weighted
              << ",\"index_weighted\":" << result.index_weighted
              << ",\"kernel_seconds\":" << seconds
              << ",\"max_abs\":" << result.max_abs
              << ",\"sample_count\":" << result.sample_count << "}\n";
    return 0;
  } catch (...) {
    return 2;
  }
}
