// Full HPCG setup/multigrid/PCG workflow with externally supplied right-hand
// sides. This editable application entrypoint never receives exact solutions.
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <vector>
#include "CG.hpp"
#include "GenerateCoarseProblem.hpp"
#include "GenerateGeometry.hpp"
#include "GenerateProblem.hpp"
#include "OptimizeProblem.hpp"
#include "SetupHalo.hpp"

namespace {
std::uint64_t read_uint(unsigned bytes) {
    std::uint64_t value = 0;
    for (unsigned i = 0; i < bytes; ++i) {
        const int next = std::cin.get();
        if (next == EOF) throw std::runtime_error("truncated input");
        value |= std::uint64_t(static_cast<unsigned char>(next)) << (8 * i);
    }
    return value;
}
void write_uint(std::uint64_t value, unsigned bytes) {
    for (unsigned i = 0; i < bytes; ++i) std::cout.put(char((value >> (8 * i)) & 255));
}
double read_double() {
    const std::uint64_t bits = read_uint(8);
    double value;
    std::memcpy(&value, &bits, 8);
    if (!std::isfinite(value)) throw std::runtime_error("nonfinite input");
    return value;
}
void write_double(double value) {
    if (!std::isfinite(value)) throw std::runtime_error("nonfinite solution");
    std::uint64_t bits;
    std::memcpy(&bits, &value, 8);
    write_uint(bits, 8);
}
}

int main() {
    try {
        char magic[8];
        std::cin.read(magic, 8);
        if (std::memcmp(magic, "HPCGIN01", 8)) throw std::runtime_error("input version");
        const int nx = int(read_uint(4)), ny = int(read_uint(4)), nz = int(read_uint(4));
        const int nrhs = int(read_uint(4));
        for (const int size : {nx, ny, nz})
            if (size < 16 || size > 64 || size % 8) throw std::runtime_error("grid dimensions");
        if (nrhs != 2) throw std::runtime_error("right-hand-side count");
        const int count = nx * ny * nz;
        std::vector<std::vector<double>> rhs(nrhs, std::vector<double>(count));
        for (auto & values : rhs) for (double & value : values) value = read_double();
        if (std::cin.peek() != EOF) throw std::runtime_error("trailing input");

        std::cout.write("HPCGOUT1", 8);
        for (const int value : {nx, ny, nz, nrhs}) write_uint(value, 4);
        for (int batch = 0; batch < nrhs; ++batch) {
            auto * geometry = new Geometry;
            GenerateGeometry(1, 0, 1, 0, 0, 0, nx, ny, nz, 1, 1, 1, geometry);
            SparseMatrix matrix;
            InitializeSparseMatrix(matrix, geometry);
            Vector b, x, unavailable_exact;
            GenerateProblem(matrix, &b, &x, &unavailable_exact);
            SetupHalo(matrix);
            SparseMatrix * level = &matrix;
            for (int depth = 1; depth < 4; ++depth) {
                GenerateCoarseProblem(*level);
                level = level->Ac;
            }
            CGData data;
            InitializeSparseCGData(matrix, data);
            for (int i = 0; i < count; ++i) b.values[i] = rhs[batch][i];
            ZeroVector(x);
            ZeroVector(unavailable_exact);
            // Actual RHS is available during setup; the exact solution is not.
            OptimizeProblem(matrix, data, b, x, unavailable_exact);
            int iterations = 0;
            double norm = 0, initial_norm = 0, timings[9] = {};
            const int status = CG(matrix, data, b, x, 50, 0.0,
                                  iterations, norm, initial_norm, timings, true);
            if (status) throw std::runtime_error("CG failed");
            for (int i = 0; i < count; ++i) write_double(x.values[i]);
            DeleteCGData(data);
            DeleteVector(b);
            DeleteVector(x);
            DeleteVector(unavailable_exact);
            DeleteMatrix(matrix);
        }
        return 0;
    } catch (const std::exception & error) {
        std::cerr << error.what() << '\n';
        return 2;
    }
}
