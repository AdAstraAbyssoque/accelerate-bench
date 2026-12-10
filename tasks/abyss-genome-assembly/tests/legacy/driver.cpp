#include "Common/Kmer.h"
#include "Common/Sequence.h"

#include <array>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

namespace opt {
bool colourSpace = false;
int numProc = 1;
int rank = 0;
int verbose = 0;
}

namespace {

struct Workload {
    int family;
    unsigned kmerLength;
    unsigned batchSize;
    unsigned rounds;
    std::uint64_t seed;
};

std::uint64_t parseUnsigned(const char* value)
{
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(value, &end, 10);
    if (end == value || *end != '\0') {
        std::cerr << "invalid_argument\n";
        std::exit(2);
    }
    return static_cast<std::uint64_t>(parsed);
}

Workload parseArguments(int argc, char** argv)
{
    if (argc != 6) {
        std::cerr << "invalid_argument_count\n";
        std::exit(2);
    }
    const std::uint64_t family = parseUnsigned(argv[1]);
    const std::uint64_t kmerLength = parseUnsigned(argv[2]);
    const std::uint64_t batchSize = parseUnsigned(argv[3]);
    const std::uint64_t rounds = parseUnsigned(argv[4]);
    const std::uint64_t seed = parseUnsigned(argv[5]);
    if (family > 1 || kmerLength < 5 || kmerLength > 95 ||
        batchSize < 64 || batchSize > 1000000 || rounds < 1 ||
        rounds > 100000 || seed == 0) {
        std::cerr << "argument_out_of_range\n";
        std::exit(2);
    }
    return {
        static_cast<int>(family),
        static_cast<unsigned>(kmerLength),
        static_cast<unsigned>(batchSize),
        static_cast<unsigned>(rounds),
        seed,
    };
}

std::uint64_t nextValue(std::uint64_t& state)
{
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    return state;
}

std::string makeSequence(unsigned length, std::uint64_t& state)
{
    static const char bases[] = "ACGT";
    std::string sequence;
    sequence.reserve(length);
    for (unsigned index = 0; index < length; ++index) {
        sequence.push_back(bases[nextValue(state) & 3]);
    }
    return sequence;
}

void mixByte(std::uint64_t& digest, std::uint8_t value)
{
    digest ^= value;
    digest *= UINT64_C(1099511628211);
}

void mixWord(std::uint64_t& digest, std::uint64_t value)
{
    for (unsigned shift = 0; shift < 64; shift += 8) {
        mixByte(digest, static_cast<std::uint8_t>(value >> shift));
    }
}

void mixKmer(std::uint64_t& digest, const Kmer& kmer)
{
    std::array<std::uint8_t, Kmer::NUM_BYTES> bytes{};
    kmer.serialize(bytes.data());
    for (unsigned index = 0; index < Kmer::bytes(); ++index) {
        mixByte(digest, bytes[index]);
    }
}

} // namespace

int main(int argc, char** argv)
{
    const Workload workload = parseArguments(argc, argv);
    Kmer::setLength(workload.kmerLength);
    std::uint64_t generator = workload.seed ^ UINT64_C(0x9e3779b97f4a7c15);
    std::vector<Kmer> kmers;
    kmers.reserve(workload.batchSize);
    for (unsigned index = 0; index < workload.batchSize; ++index) {
        kmers.emplace_back(makeSequence(workload.kmerLength, generator));
    }

    std::uint64_t digestA = UINT64_C(1469598103934665603);
    std::uint64_t digestB = UINT64_C(7809847782465536322);
    std::uint64_t operationCount = 0;
    for (unsigned round = 0; round < workload.rounds; ++round) {
        for (unsigned index = 0; index < workload.batchSize; ++index) {
            Kmer& current = kmers[index];
            if (workload.family == 0) {
                Kmer reversed(current);
                reversed.reverseComplement();
                Kmer canonical(current);
                canonical.canonicalize();
                mixKmer(digestA, reversed);
                mixKmer(digestA, canonical);
                mixWord(digestB, current.getCode());
                mixWord(digestB, static_cast<std::uint64_t>(current.getHashCode()));
                mixByte(digestB, static_cast<std::uint8_t>(current.isCanonical()));
                mixByte(digestB, static_cast<std::uint8_t>(current.isPalindrome()));
                const std::uint8_t base = static_cast<std::uint8_t>(nextValue(generator) & 3);
                current = (round + index) % 2 == 0 ? canonical : reversed;
                mixByte(digestB, current.shift(SENSE, base));
                operationCount += 7;
            } else {
                const std::uint8_t appendA = static_cast<std::uint8_t>(nextValue(generator) & 3);
                const std::uint8_t prependA = static_cast<std::uint8_t>(nextValue(generator) & 3);
                const std::uint8_t appendB = static_cast<std::uint8_t>(nextValue(generator) & 3);
                const std::uint8_t prependB = static_cast<std::uint8_t>(nextValue(generator) & 3);
                mixByte(digestA, current.shift(SENSE, appendA));
                mixByte(digestA, current.shift(ANTISENSE, prependA));
                mixByte(digestA, current.shift(SENSE, appendB));
                mixByte(digestA, current.shift(ANTISENSE, prependB));
                mixKmer(digestA, current);
                mixWord(digestB, current.getCode());
                mixWord(digestB, static_cast<std::uint64_t>(current.getHashCode()));
                mixByte(digestB, current.front());
                mixByte(digestB, current.back());
                operationCount += 9;
            }
        }
        mixWord(digestA, round);
        mixWord(digestB, generator);
    }

    const std::uint64_t guard = digestA ^ (digestB + UINT64_C(0x9e3779b97f4a7c15)) ^
        (operationCount * UINT64_C(0xd6e8feb86659fd93));
    std::cout << workload.batchSize << ' ' << operationCount << ' '
              << digestA << ' ' << digestB << ' ' << guard << '\n';
    return 0;
}
