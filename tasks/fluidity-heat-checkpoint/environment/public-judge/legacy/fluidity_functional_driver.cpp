#include "functional_2d.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <limits>
#include <vector>

namespace
{

struct Workload
{
    unsigned family;
    unsigned operation;
    std::size_t triangleCount;
    unsigned repetitions;
    std::uint64_t seed;
};

struct Triangle
{
    std::array<double, 3> x;
    std::array<double, 3> y;
    std::array<std::array<double, 3>, 3> metric;
};

std::uint64_t parseUnsigned(const char* text, const char* name)
{
    if (text == nullptr || *text == '\0' || *text == '-')
    {
        std::cerr << "invalid_" << name << '\n';
        std::exit(2);
    }
    errno = 0;
    char* end = nullptr;
    const unsigned long long value = std::strtoull(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0')
    {
        std::cerr << "invalid_" << name << '\n';
        std::exit(2);
    }
    return static_cast<std::uint64_t>(value);
}

Workload parseArguments(int argc, char** argv)
{
    if (argc != 6)
    {
        std::cerr << "usage: fluidity_functional_driver family operation triangle_count repetitions seed\n";
        std::exit(2);
    }
    const std::uint64_t family = parseUnsigned(argv[1], "family");
    const std::uint64_t operation = parseUnsigned(argv[2], "operation");
    const std::uint64_t triangleCount = parseUnsigned(argv[3], "triangle_count");
    const std::uint64_t repetitions = parseUnsigned(argv[4], "repetitions");
    const std::uint64_t seed = parseUnsigned(argv[5], "seed");
    if
    (
        family > 1
     || operation > 2
     || triangleCount < 64
     || triangleCount > 2000000
     || repetitions < 1
     || repetitions > 10000
     || seed < 1
     || seed >= (UINT64_C(1) << 63)
    )
    {
        std::cerr << "workload_out_of_range\n";
        std::exit(2);
    }
    return
    {
        static_cast<unsigned>(family),
        static_cast<unsigned>(operation),
        static_cast<std::size_t>(triangleCount),
        static_cast<unsigned>(repetitions),
        seed
    };
}

std::uint64_t nextValue(std::uint64_t& state)
{
    state ^= state >> 12;
    state ^= state << 25;
    state ^= state >> 27;
    return state * UINT64_C(2685821657736338717);
}

double unit(std::uint64_t& state)
{
    return static_cast<double>(nextValue(state) >> 11) * 0x1.0p-53;
}

double signedUnit(std::uint64_t& state)
{
    return 2.0 * unit(state) - 1.0;
}

std::vector<Triangle> buildInputs(const Workload& workload)
{
    std::uint64_t state = workload.seed;
    std::vector<Triangle> triangles(workload.triangleCount);
    for (std::size_t index = 0; index < triangles.size(); ++index)
    {
        Triangle& triangle = triangles[index];
        const double centerX = 0.25 * signedUnit(state);
        const double centerY = 0.25 * signedUnit(state);
        const double scale = 0.35 + 1.8 * unit(state);
        triangle.x = {centerX, centerX + scale, centerX + scale * (0.15 + 0.7 * unit(state))};
        triangle.y = {centerY, centerY + 0.05 * scale * signedUnit(state), centerY};

        if (workload.family == 0)
        {
            triangle.y[2] -= scale * (0.45 + 0.65 * unit(state));
            const double density = 0.35 + 2.75 * unit(state);
            for (std::size_t vertex = 0; vertex < 3; ++vertex)
            {
                const double local = density * (0.9 + 0.2 * unit(state));
                triangle.metric[vertex] = {local, 0.0, local};
            }
        }
        else
        {
            double height = scale * (0.012 + 0.33 * unit(state));
            if (index % 23 == 0)
            {
                height = scale * (2.0e-6 + 3.0e-6 * unit(state));
            }
            triangle.y[2] += (index % 11 == 0 ? height : -height);
            for (std::size_t vertex = 0; vertex < 3; ++vertex)
            {
                const double diagonal0 = 0.15 + 5.5 * unit(state);
                const double diagonal1 = 0.15 + 5.5 * unit(state);
                const double offDiagonal = 0.68 * signedUnit(state) * std::sqrt(diagonal0 * diagonal1);
                triangle.metric[vertex] = {diagonal0, offDiagonal, diagonal1};
            }
        }
    }
    return triangles;
}

double metricDot(const std::array<double, 3>& metric, double x0, double y0, double x1, double y1)
{
    return x0 * (x1 * metric[0] + y1 * metric[1])
         + y0 * (x1 * metric[1] + y1 * metric[2]);
}

double metricLengthSquared
(
    const std::array<double, 3>& metric,
    double x0,
    double y0,
    double x1,
    double y1
)
{
    const double dx = x0 - x1;
    const double dy = y0 - y1;
    return dx * dx * metric[0] + 2.0 * dx * dy * metric[1] + dy * dy * metric[2];
}

std::array<double, 3> averageMetric(const Triangle& triangle)
{
    return
    {
        (triangle.metric[0][0] + triangle.metric[1][0] + triangle.metric[2][0]) / 3.0,
        (triangle.metric[0][1] + triangle.metric[1][1] + triangle.metric[2][1]) / 3.0,
        (triangle.metric[0][2] + triangle.metric[1][2] + triangle.metric[2][2]) / 3.0
    };
}

double referenceStandard(const Triangle& triangle)
{
    const std::array<double, 3> metric = averageMetric(triangle);
    const double edge0 = std::sqrt(metricLengthSquared(metric, triangle.x[1], triangle.y[1], triangle.x[2], triangle.y[2]));
    const double edge1 = std::sqrt(metricLengthSquared(metric, triangle.x[2], triangle.y[2], triangle.x[0], triangle.y[0]));
    const double edge2 = std::sqrt(metricLengthSquared(metric, triangle.x[0], triangle.y[0], triangle.x[1], triangle.y[1]));
    const double semiperimeter = 0.5 * (edge0 + edge1 + edge2);
    const double inradius = std::sqrt
    (
        (semiperimeter - edge0)
      * (semiperimeter - edge1)
      * (semiperimeter - edge2)
      / semiperimeter
    );
    const double alpha = 0.5 / std::sqrt(3.0);
    const double shape = inradius > 10.0e-6
        ? (alpha / inradius - 1.0) * (alpha / inradius - 1.0)
        : 1.0e6;
    const double size = (edge0 - 1.0) * (edge0 - 1.0)
                      + (edge1 - 1.0) * (edge1 - 1.0)
                      + (edge2 - 1.0) * (edge2 - 1.0);
    const double value = 10.0 * size + shape;
    return std::isfinite(value) ? value : 1.0e6;
}

double referenceOddy(const Triangle& triangle)
{
    const std::array<double, 3> metric = averageMetric(triangle);
    const double x1 = triangle.x[1] - triangle.x[0];
    const double y1 = triangle.y[1] - triangle.y[0];
    const double x2 = triangle.x[2] - triangle.x[0];
    const double y2 = triangle.y[2] - triangle.y[0];
    const double area = -0.5 * (x1 * y2 - x2 * y1);
    if (area < 0.0)
    {
        return 1.0e6;
    }

    std::array<double, 3> lengthSquared
    {
        metricLengthSquared(metric, triangle.x[1], triangle.y[1], triangle.x[2], triangle.y[2]),
        metricLengthSquared(metric, triangle.x[2], triangle.y[2], triangle.x[0], triangle.y[0]),
        metricLengthSquared(metric, triangle.x[0], triangle.y[0], triangle.x[1], triangle.y[1])
    };
    std::array<double, 3> dotSquared
    {
        metricDot(metric, triangle.x[2] - triangle.x[1], triangle.y[2] - triangle.y[1], triangle.x[0] - triangle.x[2], triangle.y[0] - triangle.y[2]),
        metricDot(metric, triangle.x[0] - triangle.x[2], triangle.y[0] - triangle.y[2], triangle.x[1] - triangle.x[0], triangle.y[1] - triangle.y[0]),
        metricDot(metric, triangle.x[1] - triangle.x[0], triangle.y[1] - triangle.y[0], triangle.x[2] - triangle.x[1], triangle.y[2] - triangle.y[1])
    };
    std::array<double, 3> denominator{};
    for (std::size_t index = 0; index < 3; ++index)
    {
        dotSquared[index] *= dotSquared[index];
        denominator[index] = lengthSquared[index] * lengthSquared[(index + 1) % 3] - dotSquared[index];
    }
    double value = 0.0;
    for (std::size_t index = 0; index < 3; ++index)
    {
        const double difference = lengthSquared[index] - lengthSquared[(index + 1) % 3];
        value += (difference * difference + 4.0 * dotSquared[index]) / denominator[index];
    }
    return 0.5 * value;
}

#ifdef USE_FLUIDITY_REFERENCE
double evaluate(const Triangle& triangle, unsigned operation)
{
    return operation == 0 ? referenceStandard(triangle) : referenceOddy(triangle);
}
#else
double evaluate(functional_2d& functional, const Triangle& triangle, unsigned operation)
{
    if (operation == 0)
    {
        return functional.standard
        (
            triangle.x[0], triangle.y[0], triangle.metric[0].data(),
            triangle.x[1], triangle.y[1], triangle.metric[1].data(),
            triangle.x[2], triangle.y[2], triangle.metric[2].data()
        );
    }
    return functional.oddy
    (
        triangle.x[0], triangle.y[0], triangle.metric[0].data(),
        triangle.x[1], triangle.y[1], triangle.metric[1].data(),
        triangle.x[2], triangle.y[2], triangle.metric[2].data()
    );
}
#endif

void mutate(Triangle& triangle, std::size_t index, unsigned repetition)
{
    const double delta = static_cast<double>(1 + (index + repetition) % 17) * 0x1.0p-34;
    triangle.x[0] += delta;
    triangle.y[1] -= 0.5 * delta;
    triangle.x[2] += 0.25 * delta;
}

void printAggregates(const std::vector<double>& values)
{
    long double sum = 0.0L;
    long double absoluteSum = 0.0L;
    long double squaredSum = 0.0L;
    long double weightedSum = 0.0L;
    double maximumAbsolute = 0.0;
    for (std::size_t index = 0; index < values.size(); ++index)
    {
        const double value = values[index];
        if (!std::isfinite(value))
        {
            std::cerr << "nonfinite_output\n";
            std::exit(3);
        }
        const double absolute = std::abs(value);
        sum += value;
        absoluteSum += absolute;
        squaredSum += value * value;
        weightedSum += value * static_cast<double>(1 + index % 1021);
        maximumAbsolute = std::max(maximumAbsolute, absolute);
    }
    std::cout << values.size() << ' '
              << std::setprecision(17) << static_cast<double>(sum) << ' '
              << static_cast<double>(absoluteSum) << ' '
              << static_cast<double>(squaredSum) << ' '
              << static_cast<double>(weightedSum) << ' '
              << maximumAbsolute << '\n';
}

} // namespace

int main(int argc, char** argv)
{
    const Workload workload = parseArguments(argc, argv);
    std::vector<Triangle> triangles = buildInputs(workload);
    std::vector<double> values(workload.triangleCount);
#ifndef USE_FLUIDITY_REFERENCE
    functional_2d functional;
#endif
    for (unsigned repetition = 0; repetition < workload.repetitions; ++repetition)
    {
        for (std::size_t index = 0; index < triangles.size(); ++index)
        {
            const unsigned operation = workload.operation == 2
                ? static_cast<unsigned>((index + repetition) % 2)
                : workload.operation;
#ifdef USE_FLUIDITY_REFERENCE
            values[index] = evaluate(triangles[index], operation);
#else
            values[index] = evaluate(functional, triangles[index], operation);
#endif
            mutate(triangles[index], index, repetition);
        }
    }
    printAggregates(values);
    return 0;
}
