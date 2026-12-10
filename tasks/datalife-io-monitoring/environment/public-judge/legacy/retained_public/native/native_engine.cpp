#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <string>

extern "C" {
void *accelbench_histogram_create(unsigned int, int, int, int);
void accelbench_histogram_destroy(void *);
int accelbench_histogram_add(void *, double, double);
int accelbench_histogram_query(void *, double, double, int, double *);
}

namespace {

constexpr const char *kCaseSchema = "accelbench.datalife-histogram-case.v1";
constexpr const char *kOutputSchema = "accelbench.datalife-histogram-output.v1";

struct Case {
    std::string family;
    std::uint64_t event_count = 0;
    unsigned int max_buckets = 0;
    std::uint64_t query_stride = 0;
    std::uint64_t key_period = 0;
    std::uint64_t weight_period = 0;
    bool search = true;
    bool absolute_minimum = false;
};

bool read_case(Case *value) {
    std::string schema;
    int search = -1;
    int absolute_minimum = -1;
    if (!(std::cin >> schema >> value->family >> value->event_count >> value->max_buckets >>
          value->query_stride >> value->key_period >> value->weight_period >> search >>
          absolute_minimum)) {
        return false;
    }
    std::string trailing;
    if (std::cin >> trailing) {
        return false;
    }
    value->search = search == 1;
    value->absolute_minimum = absolute_minimum == 1;
    return schema == kCaseSchema &&
           (value->family == "steady_latency" || value->family == "bursty_io") &&
           value->event_count >= 64 && value->event_count <= 50000000ULL &&
           value->max_buckets >= 4 && value->max_buckets <= 4096 &&
           value->query_stride >= 1 && value->query_stride <= value->event_count &&
           value->key_period >= 17 && value->key_period <= 1000003 &&
           value->weight_period >= 3 && value->weight_period <= 257 &&
           (search == 0 || search == 1) && (absolute_minimum == 0 || absolute_minimum == 1);
}

double event_key(const Case &value, std::uint64_t index) {
    if (value.family == "steady_latency") {
        const std::uint64_t mixed = (index * 48271ULL + (index / 37ULL) * 97ULL) % value.key_period;
        const std::int64_t jitter = static_cast<std::int64_t>(index % 7ULL) - 3;
        return 0.25 + static_cast<double>(mixed) * 0.03125 + static_cast<double>(jitter) / 1024.0;
    }
    const std::uint64_t cycle = index % 4096ULL;
    const std::uint64_t cluster = (index / 4096ULL) % 5ULL;
    if (cycle < 3072ULL) {
        return 1.0 + static_cast<double>(cluster) * 32.0 +
               static_cast<double>((cycle * 17ULL + index / 13ULL) % value.key_period) / 128.0;
    }
    const std::uint64_t mixed = (index * 11400714819323198485ULL) % value.key_period;
    return 256.0 + static_cast<double>(mixed) / 64.0;
}

double event_weight(const Case &value, std::uint64_t index) {
    return 1.0 + static_cast<double>((index * 13ULL + index / 29ULL) % value.weight_period) / 8.0;
}

double query_key(const Case &value, std::uint64_t index) {
    const std::uint64_t mixed = (index * 2654435761ULL + 40503ULL) % value.key_period;
    if (value.family == "steady_latency") {
        return 0.25 + static_cast<double>(mixed) * 0.03125;
    }
    return 1.0 + static_cast<double>((mixed * 19ULL) % value.key_period) / 96.0;
}

std::uint64_t fnv_update(std::uint64_t hash, double value) {
    std::uint64_t bits = 0;
    static_assert(sizeof(bits) == sizeof(value));
    std::memcpy(&bits, &value, sizeof(bits));
    for (unsigned int shift = 0; shift < 64; shift += 8) {
        hash ^= (bits >> shift) & 0xffULL;
        hash *= 1099511628211ULL;
    }
    return hash;
}

bool record_query(void *histogram, const Case &value, std::uint64_t index, std::uint64_t *count,
                  double *sum, double *absolute_sum, double *minimum, double *maximum,
                  std::uint64_t *checksum) {
    const double key = query_key(value, index);
    const double range = value.family == "bursty_io"
                             ? 0.5 + static_cast<double>((index % 23ULL) + 1ULL) / 16.0
                             : 0.0;
    double result = 0.0;
    if (!accelbench_histogram_query(histogram, key, range, value.family == "bursty_io", &result) ||
        !std::isfinite(result)) {
        return false;
    }
    ++*count;
    *sum += result;
    *absolute_sum += std::abs(result);
    *minimum = std::min(*minimum, result);
    *maximum = std::max(*maximum, result);
    *checksum = fnv_update(*checksum, result);
    return true;
}

}  // namespace

int main() {
    Case input;
    if (!read_case(&input)) {
        return 20;
    }
    void *histogram = accelbench_histogram_create(
        input.max_buckets, 0, input.absolute_minimum ? 1 : 0, input.search ? 1 : 0);
    if (histogram == nullptr) {
        return 21;
    }
    std::uint64_t query_count = 0;
    double query_sum = 0.0;
    double query_absolute_sum = 0.0;
    double query_minimum = std::numeric_limits<double>::infinity();
    double query_maximum = -std::numeric_limits<double>::infinity();
    std::uint64_t checksum = 1469598103934665603ULL;
    bool ok = true;
    for (std::uint64_t index = 0; index < input.event_count; ++index) {
        if (!accelbench_histogram_add(histogram, event_key(input, index), event_weight(input, index))) {
            ok = false;
            break;
        }
        if (index >= 3 && (index + 1ULL) % input.query_stride == 0 &&
            !record_query(histogram, input, index, &query_count, &query_sum, &query_absolute_sum,
                          &query_minimum, &query_maximum, &checksum)) {
            ok = false;
            break;
        }
    }
    for (std::uint64_t probe = 0; ok && probe < 16ULL; ++probe) {
        ok = record_query(histogram, input, input.event_count + probe * 101ULL, &query_count,
                          &query_sum, &query_absolute_sum, &query_minimum, &query_maximum,
                          &checksum);
    }
    accelbench_histogram_destroy(histogram);
    if (!ok || query_count < 16 || !std::isfinite(query_sum) || !std::isfinite(query_absolute_sum) ||
        !std::isfinite(query_minimum) || !std::isfinite(query_maximum)) {
        return 22;
    }
    std::cout << std::setprecision(17)
              << "{\"schema\":\"" << kOutputSchema << "\",\"family\":\"" << input.family
              << "\",\"event_count\":" << input.event_count << ",\"max_buckets\":"
              << input.max_buckets << ",\"query_count\":" << query_count << ",\"query_sum\":"
              << query_sum << ",\"query_absolute_sum\":" << query_absolute_sum
              << ",\"query_minimum\":" << query_minimum << ",\"query_maximum\":" << query_maximum
              << ",\"checksum\":\"fnv64:" << std::hex << std::setw(16) << std::setfill('0')
              << checksum << "\"}\n";
    return 0;
}
