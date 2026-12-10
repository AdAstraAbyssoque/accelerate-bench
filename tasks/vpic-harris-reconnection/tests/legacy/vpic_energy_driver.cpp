/* Host-owned driver for VPIC 1.2's native V8 particle-energy kernel. */

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

#include "vpic_energy_abi.h"

namespace {

struct CaseConfig {
  int particles;
  int repetitions;
  std::uint64_t seed;
  int voxels;
  float qdt_2mc;
  float mass;
  float position_scale;
  float momentum_scale;
  float field_scale;
};

std::uint64_t splitmix64(std::uint64_t& state) {
  state += 0x9E3779B97F4A7C15ULL;
  std::uint64_t value = state;
  value = (value ^ (value >> 30U)) * 0xBF58476D1CE4E5B9ULL;
  value = (value ^ (value >> 27U)) * 0x94D049BB133111EBULL;
  return value ^ (value >> 31U);
}

float signed_unit(std::uint64_t& state) {
  const std::uint32_t bits = static_cast<std::uint32_t>(splitmix64(state) >> 40U);
  return static_cast<float>(bits) * (2.0f / 16777216.0f) - 1.0f;
}

CaseConfig parse(int argc, char** argv) {
  if (argc != 10) throw std::runtime_error("usage");
  CaseConfig config{
      std::stoi(argv[1]), std::stoi(argv[2]), std::stoull(argv[3]),
      std::stoi(argv[4]), std::stof(argv[5]), std::stof(argv[6]),
      std::stof(argv[7]), std::stof(argv[8]), std::stof(argv[9]),
  };
  if (config.particles < 16 || config.particles > 1048576 ||
      config.particles % 8 != 0 || config.repetitions < 1 ||
      config.repetitions > 1000000 || config.voxels < 8 ||
      config.voxels > 1048576 || !std::isfinite(config.qdt_2mc) ||
      !std::isfinite(config.mass) || config.mass <= 0.0f ||
      !std::isfinite(config.position_scale) || config.position_scale <= 0.0f ||
      config.position_scale > 1.0f || !std::isfinite(config.momentum_scale) ||
      config.momentum_scale <= 0.0f || !std::isfinite(config.field_scale) ||
      config.field_scale <= 0.0f) {
    throw std::runtime_error("case");
  }
  return config;
}

void initialize(const CaseConfig& config, std::vector<particle_t>& particles,
                std::vector<interpolator_t>& fields) {
  std::uint64_t random = config.seed;
  for (auto& field : fields) {
    float* values = &field.ex;
    for (int index = 0; index < 12; ++index) {
      values[index] = config.field_scale * signed_unit(random);
    }
    for (int index = 12; index < 24; ++index) values[index] = 0.0f;
  }
  for (auto& particle : particles) {
    particle.dx = config.position_scale * signed_unit(random);
    particle.dy = config.position_scale * signed_unit(random);
    particle.dz = config.position_scale * signed_unit(random);
    particle.i = static_cast<std::int32_t>(splitmix64(random) % fields.size());
    particle.ux = config.momentum_scale * signed_unit(random);
    particle.uy = config.momentum_scale * signed_unit(random);
    particle.uz = config.momentum_scale * signed_unit(random);
    particle.w = 0.25f + 1.75f * (0.5f + 0.5f * signed_unit(random));
  }
}

void run(const CaseConfig& config) {
  std::vector<particle_t> particles(static_cast<std::size_t>(config.particles));
  std::vector<interpolator_t> fields(static_cast<std::size_t>(config.voxels));
  initialize(config, particles, fields);

  constexpr int kPipelines = 3;
  double rank_energy[kPipelines + 1] = {};
  long double totals[kPipelines + 2] = {};
  energy_p_pipeline_args_t args{
      particles.data(), fields.data(), rank_energy, config.qdt_2mc,
      config.mass, config.particles,
  };

  for (int repetition = 0; repetition < config.repetitions; ++repetition) {
    for (int rank = 0; rank <= kPipelines; ++rank) {
      energy_p_pipeline_v8(&args, rank, kPipelines);
      totals[rank] += rank_energy[rank];
      totals[kPipelines + 1] +=
          static_cast<long double>(rank + 1) * rank_energy[rank];
    }
  }

  const std::uint64_t count = static_cast<std::uint64_t>(config.particles) *
                              static_cast<std::uint64_t>(config.repetitions);
  std::cout << count << std::setprecision(21);
  long double total = 0.0;
  for (int rank = 0; rank <= kPipelines; ++rank) {
    total += totals[rank];
    std::cout << ' ' << totals[rank];
  }
  std::cout << ' ' << total << ' ' << totals[kPipelines + 1] << '\n';
}

}  // namespace

int main(int argc, char** argv) {
  try {
    run(parse(argc, argv));
    return 0;
  } catch (const std::exception&) {
    return 2;
  }
}
