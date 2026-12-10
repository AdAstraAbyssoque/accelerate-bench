#include "quest.h"

#include <array>
#include <chrono>
#include <cmath>
#include <complex>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>

namespace {

constexpr std::array<std::uint32_t, 64> SHA256_K = {
    0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U, 0x3956c25bU, 0x59f111f1U, 0x923f82a4U,
    0xab1c5ed5U, 0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U, 0x72be5d74U, 0x80deb1feU,
    0x9bdc06a7U, 0xc19bf174U, 0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU, 0x2de92c6fU,
    0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU, 0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U,
    0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U, 0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU,
    0x53380d13U, 0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U, 0xa2bfe8a1U, 0xa81a664bU,
    0xc24b8b70U, 0xc76c51a3U, 0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U, 0x19a4c116U,
    0x1e376c08U, 0x2748774cU, 0x34b0bcb5U, 0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
    0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U, 0x90befffaU, 0xa4506cebU, 0xbef9a3f7U,
    0xc67178f2U,
};

std::uint32_t rotate_right(std::uint32_t value, unsigned count) {
    return (value >> count) | (value << (32U - count));
}

class Sha256 {
   public:
    Sha256()
        : state_{0x6a09e667U, 0xbb67ae85U, 0x3c6ef372U, 0xa54ff53aU,
                 0x510e527fU, 0x9b05688cU, 0x1f83d9abU, 0x5be0cd19U} {}

    void update(const std::uint8_t* data, std::size_t size) {
        for (std::size_t index = 0; index < size; ++index) {
            buffer_[buffer_size_++] = data[index];
            if (buffer_size_ == buffer_.size()) {
                transform();
                bit_count_ += 512U;
                buffer_size_ = 0;
            }
        }
    }

    template <std::size_t Size>
    void update(const std::array<std::uint8_t, Size>& data) {
        update(data.data(), data.size());
    }

    std::string finish() {
        const std::uint64_t total_bits = bit_count_ + static_cast<std::uint64_t>(buffer_size_) * 8U;
        buffer_[buffer_size_++] = 0x80U;
        if (buffer_size_ > 56U) {
            while (buffer_size_ < buffer_.size()) {
                buffer_[buffer_size_++] = 0U;
            }
            transform();
            buffer_size_ = 0;
        }
        while (buffer_size_ < 56U) {
            buffer_[buffer_size_++] = 0U;
        }
        for (int shift = 56; shift >= 0; shift -= 8) {
            buffer_[buffer_size_++] = static_cast<std::uint8_t>((total_bits >> shift) & 0xffU);
        }
        transform();
        std::ostringstream output;
        output << std::hex << std::setfill('0');
        for (std::uint32_t word : state_) {
            output << std::setw(8) << word;
        }
        return output.str();
    }

   private:
    void transform() {
        std::array<std::uint32_t, 64> words{};
        for (std::size_t index = 0; index < 16; ++index) {
            const std::size_t offset = index * 4U;
            words[index] = (static_cast<std::uint32_t>(buffer_[offset]) << 24U) |
                           (static_cast<std::uint32_t>(buffer_[offset + 1]) << 16U) |
                           (static_cast<std::uint32_t>(buffer_[offset + 2]) << 8U) |
                           static_cast<std::uint32_t>(buffer_[offset + 3]);
        }
        for (std::size_t index = 16; index < words.size(); ++index) {
            const std::uint32_t s0 = rotate_right(words[index - 15], 7U) ^ rotate_right(words[index - 15], 18U) ^
                                     (words[index - 15] >> 3U);
            const std::uint32_t s1 = rotate_right(words[index - 2], 17U) ^ rotate_right(words[index - 2], 19U) ^
                                     (words[index - 2] >> 10U);
            words[index] = words[index - 16] + s0 + words[index - 7] + s1;
        }
        std::uint32_t a = state_[0];
        std::uint32_t b = state_[1];
        std::uint32_t c = state_[2];
        std::uint32_t d = state_[3];
        std::uint32_t e = state_[4];
        std::uint32_t f = state_[5];
        std::uint32_t g = state_[6];
        std::uint32_t h = state_[7];
        for (std::size_t index = 0; index < words.size(); ++index) {
            const std::uint32_t sigma1 = rotate_right(e, 6U) ^ rotate_right(e, 11U) ^ rotate_right(e, 25U);
            const std::uint32_t choice = (e & f) ^ ((~e) & g);
            const std::uint32_t first = h + sigma1 + choice + SHA256_K[index] + words[index];
            const std::uint32_t sigma0 = rotate_right(a, 2U) ^ rotate_right(a, 13U) ^ rotate_right(a, 22U);
            const std::uint32_t majority = (a & b) ^ (a & c) ^ (b & c);
            const std::uint32_t second = sigma0 + majority;
            h = g;
            g = f;
            f = e;
            e = d + first;
            d = c;
            c = b;
            b = a;
            a = first + second;
        }
        state_[0] += a;
        state_[1] += b;
        state_[2] += c;
        state_[3] += d;
        state_[4] += e;
        state_[5] += f;
        state_[6] += g;
        state_[7] += h;
    }

    std::array<std::uint32_t, 8> state_;
    std::array<std::uint8_t, 64> buffer_{};
    std::size_t buffer_size_ = 0;
    std::uint64_t bit_count_ = 0;
};

std::array<std::uint8_t, 8> big_endian(std::uint64_t value) {
    std::array<std::uint8_t, 8> encoded{};
    for (std::size_t index = 0; index < encoded.size(); ++index) {
        encoded[index] = static_cast<std::uint8_t>((value >> (56U - 8U * index)) & 0xffU);
    }
    return encoded;
}

struct Gate {
    std::string name;
    int first;
    int second;
};

bool read_gate(Gate& gate) {
    if (!(std::cin >> gate.name >> gate.first)) {
        return false;
    }
    gate.second = -1;
    if (gate.name == "cx" && !(std::cin >> gate.second)) {
        return false;
    }
    return gate.name == "h" || gate.name == "x" || gate.name == "z" || gate.name == "cx";
}

void execute_gate(Qureg qureg, const Gate& gate) {
    if (gate.name == "h") {
        applyHadamard(qureg, gate.first);
    } else if (gate.name == "x") {
        applyPauliX(qureg, gate.first);
    } else if (gate.name == "z") {
        applyPauliZ(qureg, gate.first);
    } else {
        applyControlledPauliX(qureg, gate.first, gate.second);
    }
}

std::string fingerprint(Qureg qureg, char family, long double& norm) {
    constexpr long double scale = 1000000000000.0L;
    Sha256 hash;
    const std::array<std::uint8_t, 1> family_byte = {static_cast<std::uint8_t>(family)};
    hash.update(family_byte);
    hash.update(big_endian(static_cast<std::uint64_t>(qureg.numQubits)));
    hash.update(big_endian(static_cast<std::uint64_t>(qureg.numAmps)));
    norm = 0.0L;
    for (qindex index = 0; index < qureg.numAmps; ++index) {
        const long double real = static_cast<long double>(std::real(qureg.cpuAmps[index]));
        const long double imag = static_cast<long double>(std::imag(qureg.cpuAmps[index]));
        if (!std::isfinite(real) || !std::isfinite(imag)) {
            return {};
        }
        norm += real * real + imag * imag;
        const long double scaled_real = std::round(real * scale);
        const long double scaled_imag = std::round(imag * scale);
        if (scaled_real < static_cast<long double>(std::numeric_limits<std::int64_t>::min()) ||
            scaled_real > static_cast<long double>(std::numeric_limits<std::int64_t>::max()) ||
            scaled_imag < static_cast<long double>(std::numeric_limits<std::int64_t>::min()) ||
            scaled_imag > static_cast<long double>(std::numeric_limits<std::int64_t>::max())) {
            return {};
        }
        hash.update(big_endian(static_cast<std::uint64_t>(static_cast<std::int64_t>(scaled_real))));
        hash.update(big_endian(static_cast<std::uint64_t>(static_cast<std::int64_t>(scaled_imag))));
    }
    return hash.finish();
}

}  // namespace

int main() {
    char family = '\0';
    int qubits = 0;
    int repetitions = 0;
    int gate_count = 0;
    if (!(std::cin >> family >> qubits >> repetitions >> gate_count)) {
        return 20;
    }
    const bool valid_qubits =
        (family == 'S' && qubits >= 1 && qubits <= 24) || (family == 'D' && qubits >= 1 && qubits <= 12);
    if (!valid_qubits || repetitions < 1 || repetitions > 100000 || gate_count < 1 || gate_count > 4096 ||
        static_cast<long long>(repetitions) * gate_count > 200000) {
        return 21;
    }
    std::array<Gate, 4096> gates;
    for (int index = 0; index < gate_count; ++index) {
        if (!read_gate(gates[static_cast<std::size_t>(index)])) {
            return 22;
        }
    }

    initQuESTEnv();
    Qureg qureg = family == 'D' ? createDensityQureg(qubits) : createQureg(qubits);
    initZeroState(qureg);
    const auto started = std::chrono::steady_clock::now();
    for (int repetition = 0; repetition < repetitions; ++repetition) {
        for (int index = 0; index < gate_count; ++index) {
            execute_gate(qureg, gates[static_cast<std::size_t>(index)]);
        }
    }
    const auto finished = std::chrono::steady_clock::now();
    const auto elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(finished - started).count();
    long double norm = 0.0L;
    const std::string digest = fingerprint(qureg, family, norm);
    if (digest.empty() || !std::isfinite(norm) || elapsed_ns <= 0) {
        destroyQureg(qureg);
        finalizeQuESTEnv();
        return 23;
    }
    std::cout << "accelbench.quest-native-scale-result.v1\n";
    std::cout << "sha256:" << digest << '\n';
    std::cout << qureg.numAmps << '\n';
    std::cout << elapsed_ns << '\n';
    std::cout << std::setprecision(17) << static_cast<double>(norm) << '\n';
    destroyQureg(qureg);
    finalizeQuESTEnv();
    return 0;
}
