#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <string>
#include <tuple>
#include <vector>

#include "Histogram.h"

extern "C" {

void *accelbench_histogram_create(unsigned int buckets, int trace, int absolute_minimum, int search) {
    try {
        return new Histogram(buckets, trace != 0, absolute_minimum != 0, search != 0);
    } catch (...) {
        return nullptr;
    }
}

void accelbench_histogram_destroy(void *handle) {
    delete static_cast<Histogram *>(handle);
}

int accelbench_histogram_add(void *handle, double key, double value) {
    if (handle == nullptr) {
        return 0;
    }
    try {
        static_cast<Histogram *>(handle)->addData(key, value);
        return 1;
    } catch (...) {
        return 0;
    }
}

int accelbench_histogram_query(void *handle, double key, double range, int explicit_range, double *result) {
    if (handle == nullptr || result == nullptr) {
        return 0;
    }
    try {
        *result = explicit_range != 0
                      ? static_cast<Histogram *>(handle)->getValue(key, range, true)
                      : static_cast<Histogram *>(handle)->getValue(key);
        return 1;
    } catch (...) {
        return 0;
    }
}

}
