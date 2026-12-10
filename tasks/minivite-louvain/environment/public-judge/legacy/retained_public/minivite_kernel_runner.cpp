#include <cassert>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <map>
#include <unordered_map>
#include <vector>
#include <unistd.h>

#include "dspl.hpp"

namespace {

std::uint64_t xorshift64(std::uint64_t value) {
  value ^= value << 13;
  value ^= value >> 7;
  value ^= value << 17;
  return value;
}

bool bounded(GraphElem value, GraphElem lower, GraphElem upper) {
  return value >= lower && value <= upper;
}

}  // namespace

int main() {
  std::ios::sync_with_stdio(false);

  GraphElem local_count = 0;
  GraphElem remote_count = 0;
  GraphElem candidate_count = 0;
  GraphElem repetitions = 0;
  GraphElem base = 0;
  GraphElem bound = 0;
  GraphElem curr_comm = 0;
  GraphElem curr_size = 0;
  GraphWeight curr_degree = 0.0;
  GraphWeight vertex_degree = 0.0;
  GraphWeight self_loop = 0.0;
  GraphWeight constant = 0.0;
  GraphWeight perturbation = 0.0;
  std::uint64_t state = 0;

  if (!(std::cin >> local_count >> remote_count >> candidate_count >> repetitions >> base >> bound
        >> curr_comm >> curr_size >> curr_degree >> vertex_degree >> self_loop >> constant
        >> perturbation >> state)) {
    return 2;
  }
  if (!bounded(local_count, 4, 8192) || !bounded(remote_count, 0, 8192) ||
      !bounded(candidate_count, 3, local_count + remote_count) ||
      !bounded(repetitions, 1, 1000000000LL) || bound - base != local_count ||
      curr_comm < base || curr_comm >= bound || curr_size < 1 || perturbation <= 0.0 ||
      state == 0) {
    return 3;
  }

  std::vector<Comm> local(static_cast<std::size_t>(local_count));
  for (GraphElem index = 0; index < local_count; ++index) {
    if (!(std::cin >> local[index].size >> local[index].degree) || local[index].size < 1) {
      return 4;
    }
  }
  std::map<GraphElem, Comm> remote;
  for (GraphElem index = 0; index < remote_count; ++index) {
    GraphElem identifier = 0;
    Comm value;
    if (!(std::cin >> identifier >> value.size >> value.degree) || value.size < 1 ||
        (identifier >= base && identifier < bound) || !remote.emplace(identifier, value).second) {
      return 5;
    }
  }
  std::unordered_map<GraphElem, GraphElem> candidate_map;
  candidate_map.reserve(static_cast<std::size_t>(candidate_count * 2));
  std::vector<GraphWeight> counter(static_cast<std::size_t>(candidate_count));
  for (GraphElem index = 0; index < candidate_count; ++index) {
    GraphElem identifier = 0;
    if (!(std::cin >> identifier >> counter[index]) || !candidate_map.emplace(identifier, index).second) {
      return 6;
    }
    const bool local_identifier = identifier >= base && identifier < bound;
    const bool remote_identifier = remote.find(identifier) != remote.end();
    if (!local_identifier && !remote_identifier) {
      return 7;
    }
    if (index == 0 && identifier != curr_comm) {
      return 8;
    }
  }
  if (!std::cin) return 9;

  const std::vector<GraphWeight> initial = counter;
  GraphElem previous_a = -1;
  GraphElem previous_b = -1;
  std::uint64_t digest = 1469598103934665603ULL;
  for (GraphElem iteration = 0; iteration < repetitions; ++iteration) {
    if (previous_a > 0) counter[previous_a] = initial[previous_a];
    if (previous_b > 0) counter[previous_b] = initial[previous_b];

    state = xorshift64(state);
    const GraphElem span = candidate_count - 1;
    GraphElem index_a = 1 + static_cast<GraphElem>(state % static_cast<std::uint64_t>(span));
    state = xorshift64(state);
    GraphElem index_b = 1 + static_cast<GraphElem>(state % static_cast<std::uint64_t>(span));
    if (index_b == index_a) index_b = 1 + (index_b % span);
    state = xorshift64(state);
    counter[index_a] = initial[index_a] + static_cast<GraphWeight>((state >> 9) & 31ULL) * perturbation;
    state = xorshift64(state);
    counter[index_b] = initial[index_b] - static_cast<GraphWeight>((state >> 17) & 15ULL) * perturbation * 0.5;
    previous_a = index_a;
    previous_b = index_b;

    const GraphElem selected = distGetMaxIndex(
        candidate_map, counter, self_loop, local, remote, vertex_degree, curr_size,
        curr_degree, curr_comm, base, bound, constant);
    digest ^= static_cast<std::uint64_t>(selected);
    digest *= 1099511628211ULL;
  }

  std::cout << "{\"digest\":\"" << std::hex << std::setfill('0') << std::setw(16) << digest
            << "\",\"repetitions\":" << std::dec << repetitions << "}\n";
  return 0;
}
