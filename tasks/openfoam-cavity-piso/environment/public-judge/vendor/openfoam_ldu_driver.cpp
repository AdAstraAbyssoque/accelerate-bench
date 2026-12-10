#include "lduMatrix.H"

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <limits>
#include <string>

namespace
{

struct Workload
{
    Foam::label family;
    Foam::label operation;
    Foam::label cells;
    Foam::label faces;
    Foam::label repetitions;
    std::uint64_t seed;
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
    if (argc != 7)
    {
        std::cerr << "usage: openfoam_ldu_driver family operation cells faces repetitions seed\n";
        std::exit(2);
    }
    const std::uint64_t family = parseUnsigned(argv[1], "family");
    const std::uint64_t operation = parseUnsigned(argv[2], "operation");
    const std::uint64_t cells = parseUnsigned(argv[3], "cells");
    const std::uint64_t faces = parseUnsigned(argv[4], "faces");
    const std::uint64_t repetitions = parseUnsigned(argv[5], "repetitions");
    const std::uint64_t seed = parseUnsigned(argv[6], "seed");
    if
    (
        family > 1
     || operation > 2
     || cells < 64
     || cells > 1000000
     || faces < cells
     || faces > 8000000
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
        static_cast<Foam::label>(family),
        static_cast<Foam::label>(operation),
        static_cast<Foam::label>(cells),
        static_cast<Foam::label>(faces),
        static_cast<Foam::label>(repetitions),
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

double signedUnit(std::uint64_t& state)
{
    return 2.0 * static_cast<double>(nextValue(state) >> 11) * 0x1.0p-53 - 1.0;
}

void buildInputs
(
    const Workload& workload,
    Foam::labelUList& lowerAddress,
    Foam::labelUList& upperAddress,
    Foam::scalarField& lowerCoefficient,
    Foam::scalarField& upperCoefficient,
    Foam::scalarField& diagonal,
    Foam::scalarField& psi,
    Foam::scalarField& source
)
{
    std::uint64_t state = workload.seed;
    for (Foam::label cell = 0; cell < workload.cells; ++cell)
    {
        const double perturbation = std::abs(signedUnit(state));
        diagonal[cell] = (workload.family == 0 ? 3.5 : 2.75) + 0.75 * perturbation;
        psi[cell] = 0.75 * signedUnit(state);
        source[cell] = 0.5 * signedUnit(state);
    }

    for (Foam::label face = 0; face < workload.faces; ++face)
    {
        Foam::label lower = 0;
        Foam::label upper = 0;
        if (workload.family == 0)
        {
            lower = face % workload.cells;
            const Foam::label band = 1 + (face / workload.cells) % 31;
            upper = (lower + band) % workload.cells;
            const double coefficient = -0.008 - 0.016 * std::abs(signedUnit(state));
            lowerCoefficient[face] = coefficient;
            upperCoefficient[face] = coefficient;
        }
        else
        {
            lower = static_cast<Foam::label>(nextValue(state) % static_cast<std::uint64_t>(workload.cells));
            upper = static_cast<Foam::label>(nextValue(state) % static_cast<std::uint64_t>(workload.cells));
            if (upper == lower)
            {
                upper = (upper + 1 + face % 17) % workload.cells;
            }
            lowerCoefficient[face] = 0.035 * signedUnit(state);
            upperCoefficient[face] = 0.035 * signedUnit(state);
        }
        lowerAddress[face] = lower;
        upperAddress[face] = upper;
    }
}

void referenceApply
(
    const Workload& workload,
    Foam::scalarField& output,
    const Foam::scalarField& psi,
    const Foam::scalarField& source,
    const Foam::scalarField& diagonal,
    const Foam::scalarField& upperCoefficient,
    const Foam::scalarField& lowerCoefficient,
    const Foam::labelUList& upperAddress,
    const Foam::labelUList& lowerAddress
)
{
    if (workload.operation == 2)
    {
        for (Foam::label cell = 0; cell < workload.cells; ++cell)
        {
            output[cell] = source[cell] - diagonal[cell] * psi[cell];
        }
    }
    else
    {
        for (Foam::label cell = 0; cell < workload.cells; ++cell)
        {
            output[cell] = diagonal[cell] * psi[cell];
        }
    }

    for (Foam::label face = 0; face < workload.faces; ++face)
    {
        const Foam::label upper = upperAddress[face];
        const Foam::label lower = lowerAddress[face];
        if (workload.operation == 0)
        {
            output[upper] += lowerCoefficient[face] * psi[lower];
            output[lower] += upperCoefficient[face] * psi[upper];
        }
        else if (workload.operation == 1)
        {
            output[upper] += upperCoefficient[face] * psi[lower];
            output[lower] += lowerCoefficient[face] * psi[upper];
        }
        else
        {
            output[upper] -= lowerCoefficient[face] * psi[lower];
            output[lower] -= upperCoefficient[face] * psi[upper];
        }
    }
}

void updateInput(Foam::scalarField& psi, const Foam::scalarField& output, Foam::label repetition)
{
    const double bias = static_cast<double>((repetition % 17) - 8) * 0x1.0p-30;
    for (Foam::label cell = 0; cell < psi.size(); ++cell)
    {
        const double bounded = std::max(-4.0, std::min(4.0, output[cell]));
        psi[cell] = 0.9995 * psi[cell] + 0.000125 * bounded + bias;
    }
}

void printAggregates(const Foam::scalarField& output)
{
    long double sum = 0.0L;
    long double absoluteSum = 0.0L;
    long double squaredSum = 0.0L;
    long double weightedSum = 0.0L;
    double maximumAbsolute = 0.0;
    for (Foam::label cell = 0; cell < output.size(); ++cell)
    {
        const double value = output[cell];
        if (!std::isfinite(value))
        {
            std::cerr << "nonfinite_output\n";
            std::exit(3);
        }
        const double absolute = std::abs(value);
        sum += value;
        absoluteSum += absolute;
        squaredSum += value * value;
        weightedSum += value * static_cast<double>(1 + cell % 1021);
        maximumAbsolute = std::max(maximumAbsolute, absolute);
    }
    std::cout << output.size() << ' '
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
    Foam::labelUList lowerAddress(workload.faces);
    Foam::labelUList upperAddress(workload.faces);
    Foam::scalarField lowerCoefficient(workload.faces);
    Foam::scalarField upperCoefficient(workload.faces);
    Foam::scalarField diagonal(workload.cells);
    Foam::scalarField psi(workload.cells);
    Foam::scalarField source(workload.cells);
    Foam::scalarField output(workload.cells);
    buildInputs
    (
        workload,
        lowerAddress,
        upperAddress,
        lowerCoefficient,
        upperCoefficient,
        diagonal,
        psi,
        source
    );

#ifdef USE_OPENFOAM_REFERENCE
    for (Foam::label repetition = 0; repetition < workload.repetitions; ++repetition)
    {
        referenceApply
        (
            workload,
            output,
            psi,
            source,
            diagonal,
            upperCoefficient,
            lowerCoefficient,
            upperAddress,
            lowerAddress
        );
        updateInput(psi, output, repetition);
    }
#else
    Foam::lduMatrix matrix
    (
        Foam::lduAddressing(workload.cells, std::move(lowerAddress), std::move(upperAddress)),
        std::move(diagonal),
        std::move(upperCoefficient),
        std::move(lowerCoefficient)
    );
    Foam::FieldField<Foam::Field, Foam::scalar> coefficients;
    Foam::lduInterfaceFieldPtrsList interfaces;
    Foam::tmp<Foam::scalarField> temporaryPsi(psi);
    for (Foam::label repetition = 0; repetition < workload.repetitions; ++repetition)
    {
        if (workload.operation == 0)
        {
            matrix.Amul(output, temporaryPsi, coefficients, interfaces, 0);
        }
        else if (workload.operation == 1)
        {
            matrix.Tmul(output, temporaryPsi, coefficients, interfaces, 0);
        }
        else
        {
            matrix.residual(output, psi, source, coefficients, interfaces, 0);
        }
        updateInput(psi, output, repetition);
    }
#endif

    printAggregates(output);
    return 0;
}
