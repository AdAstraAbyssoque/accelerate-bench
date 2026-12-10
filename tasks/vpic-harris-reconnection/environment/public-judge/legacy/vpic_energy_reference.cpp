/* Independent scalar reference for VPIC 1.2's particle-energy kernel. */

#include <cmath>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {

struct Particle {
  float dx, dy, dz;
  std::int32_t i;
  float ux, uy, uz;
  float w;
};

struct Interpolator {
  float value[24];
};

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
  return {
      std::stoi(argv[1]), std::stoi(argv[2]), std::stoull(argv[3]),
      std::stoi(argv[4]), std::stof(argv[5]), std::stof(argv[6]),
      std::stof(argv[7]), std::stof(argv[8]), std::stof(argv[9]),
  };
}

void initialize(const CaseConfig& config, std::vector<Particle>& particles,
                std::vector<Interpolator>& fields) {
  std::uint64_t random = config.seed;
  for (auto& field : fields) {
    for (int index = 0; index < 12; ++index) {
      field.value[index] = config.field_scale * signed_unit(random);
    }
    for (int index = 12; index < 24; ++index) field.value[index] = 0.0f;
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

double particle_energy(const Particle& particle, const Interpolator& field,
                       const CaseConfig& config) {
  const float* f = field.value;
  const float ex = std::fma(
      std::fma(particle.dy, f[3], f[2]), particle.dz,
      std::fma(particle.dy, f[1], f[0]));
  const float ey = std::fma(
      std::fma(particle.dz, f[7], f[6]), particle.dx,
      std::fma(particle.dz, f[5], f[4]));
  const float ez = std::fma(
      std::fma(particle.dx, f[11], f[10]), particle.dy,
      std::fma(particle.dx, f[9], f[8]));
  const float ux = std::fma(ex, config.qdt_2mc, particle.ux);
  const float uy = std::fma(ey, config.qdt_2mc, particle.uy);
  const float uz = std::fma(ez, config.qdt_2mc, particle.uz);
  const float u2 = std::fma(ux, ux, std::fma(uy, uy, uz * uz));
  return static_cast<double>((config.mass * particle.w) *
                             (u2 / (1.0f + std::sqrt(1.0f + u2))));
}

void distribute(int count, int block, int rank, int pipelines,
                int& start, int& size) {
  const double share = static_cast<double>(count / block) /
                       static_cast<double>(pipelines);
  start = block * static_cast<int>(share * static_cast<double>(rank) + 0.5);
  size = rank == pipelines
             ? count % block
             : block * static_cast<int>(
                           share * static_cast<double>(rank + 1) + 0.5) -
                   start;
}

void run(const CaseConfig& config) {
  std::vector<Particle> particles(static_cast<std::size_t>(config.particles));
  std::vector<Interpolator> fields(static_cast<std::size_t>(config.voxels));
  initialize(config, particles, fields);
  constexpr int kPipelines = 3;
  long double totals[kPipelines + 2] = {};
  for (int rank = 0; rank <= kPipelines; ++rank) {
    int start = 0;
    int size = 0;
    distribute(config.particles, 16, rank, kPipelines, start, size);
    long double once = 0.0;
    for (int index = start; index < start + size; ++index) {
      once += particle_energy(particles[index], fields[particles[index].i], config);
    }
    totals[rank] = once * static_cast<long double>(config.repetitions);
    totals[kPipelines + 1] +=
        static_cast<long double>(rank + 1) * totals[rank];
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
