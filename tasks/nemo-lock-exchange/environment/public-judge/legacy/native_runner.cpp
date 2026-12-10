// NEMO native candidate adapter.
//
// This source is intentionally built twice.  The default build is the
// trusted host runner and is compiled without the participant object.
// ``-DNEMO_WORKER`` builds a separate worker executable and links the
// participant object into that process only.  Keeping both entry points in a
// single digest-bound source makes the build/evidence contract auditable while
// preserving a real process boundary between untrusted code and the judge.

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <dirent.h>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <poll.h>
#include <signal.h>
#include <stdexcept>
#include <string>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <thread>
#include <unistd.h>
#include <vector>

namespace {

constexpr std::array<char, 8> kWorkerInputMagic{'N', 'E', 'M', 'O', 'W', 'R', 'K', '1'};
constexpr std::array<char, 8> kWorkerOutputMagic{'N', 'E', 'M', 'O', 'W', 'R', 'K', 'O'};
constexpr std::uint32_t kProtocolVersion = 1;
constexpr std::uint64_t kMaximumElements = UINT64_C(1) << 29;
constexpr double kWorkerTimeoutSeconds = 90.0;
constexpr std::size_t kMaximumWorkerOutputBytes = static_cast<std::size_t>(4) * 1024 * 1024 * 1024;

[[maybe_unused]] std::size_t offset(int column, int level, int ncol) {
    return static_cast<std::size_t>(column) + static_cast<std::size_t>(ncol) * level;
}

bool checked_element_count(int ncol, int nlev, std::size_t& count) {
    if (ncol <= 0 || nlev <= 0 ||
        static_cast<std::size_t>(ncol) > std::numeric_limits<std::size_t>::max() /
                                            static_cast<std::size_t>(nlev)) {
        return false;
    }
    count = static_cast<std::size_t>(ncol) * static_cast<std::size_t>(nlev);
    return count <= kMaximumElements;
}

template <typename T>
bool read_binary(std::istream& input, T& value) {
    return static_cast<bool>(input.read(reinterpret_cast<char*>(&value), sizeof(T)));
}

template <typename T>
bool write_binary(std::ostream& output, const T& value) {
    return static_cast<bool>(output.write(reinterpret_cast<const char*>(&value), sizeof(T)));
}

[[maybe_unused]] bool read_worker_header(std::istream& input, std::uint32_t& ncol, std::uint32_t& nlev,
                                         std::uint32_t& klev, std::uint32_t& repetitions,
                                         std::uint64_t& count) {
    std::array<char, 8> magic{};
    std::uint32_t version = 0;
    if (!input.read(magic.data(), static_cast<std::streamsize>(magic.size())) ||
        !read_binary(input, version) || !read_binary(input, ncol) || !read_binary(input, nlev) ||
        !read_binary(input, klev) || !read_binary(input, repetitions) || !read_binary(input, count)) {
        return false;
    }
    return magic == kWorkerInputMagic && version == kProtocolVersion;
}

[[maybe_unused]] bool valid_dimensions(std::uint32_t ncol, std::uint32_t nlev, std::uint32_t klev,
                                       std::uint32_t repetitions, std::uint64_t count) {
    if (ncol < 8 || ncol > (1U << 20) || nlev < 8 || nlev > 4096 || klev > 1 ||
        repetitions == 0 || repetitions > 100000) {
        return false;
    }
    std::size_t expected = 0;
    if (!checked_element_count(static_cast<int>(ncol), static_cast<int>(nlev), expected)) {
        return false;
    }
    return count == expected;
}

#ifdef NEMO_WORKER

// This declaration is visible only in the worker build.  The default host
// build below never resolves or links the participant symbol.
extern "C" void nemo_tridia_solve(
    int ncol,
    int nlev,
    int klev,
    const double* diagonal,
    const double* upper,
    const double* lower,
    const double* rhs,
    double* output,
    double* work);

int worker_main() {
    std::uint32_t ncol = 0;
    std::uint32_t nlev = 0;
    std::uint32_t klev = 0;
    std::uint32_t repetitions = 0;
    std::uint64_t wire_count = 0;
    if (!read_worker_header(std::cin, ncol, nlev, klev, repetitions, wire_count) ||
        !valid_dimensions(ncol, nlev, klev, repetitions, wire_count)) {
        return 10;
    }
    const std::size_t count = static_cast<std::size_t>(wire_count);
    const std::streamsize bytes = static_cast<std::streamsize>(count * sizeof(double));
    std::vector<double> diagonal(count);
    std::vector<double> upper(count);
    std::vector<double> lower(count);
    std::vector<double> rhs(count);
    std::vector<double> output(count, std::numeric_limits<double>::quiet_NaN());
    std::vector<double> work(count, 0.0);
    if (!std::cin.read(reinterpret_cast<char*>(diagonal.data()), bytes) ||
        !std::cin.read(reinterpret_cast<char*>(upper.data()), bytes) ||
        !std::cin.read(reinterpret_cast<char*>(lower.data()), bytes) ||
        !std::cin.read(reinterpret_cast<char*>(rhs.data()), bytes)) {
        return 11;
    }
    char trailing = 0;
    if (std::cin.read(&trailing, 1)) {
        return 12;
    }

    // Do not emit participant-controlled timing or correctness fields.  The
    // host measures this process and independently verifies the returned array.
    for (std::uint32_t iteration = 0; iteration < repetitions; ++iteration) {
        nemo_tridia_solve(
            static_cast<int>(ncol), static_cast<int>(nlev), static_cast<int>(klev),
            diagonal.data(), upper.data(), lower.data(), rhs.data(), output.data(), work.data());
    }
    std::cout.write(kWorkerOutputMagic.data(), static_cast<std::streamsize>(kWorkerOutputMagic.size()));
    if (!write_binary(std::cout, wire_count) || !std::cout.write(reinterpret_cast<const char*>(output.data()), bytes)) {
        return 13;
    }
    std::cout.flush();
    return std::cout ? 0 : 14;
}

#else

std::uint64_t next_random(std::uint64_t& state) {
    state ^= state >> 12;
    state ^= state << 25;
    state ^= state >> 27;
    return state * UINT64_C(2685821657736338717);
}

double unit_random(std::uint64_t& state) {
    return static_cast<double>(next_random(state) >> 11) * 0x1.0p-53;
}

int parse_int(const char* raw, const char* name, int lower, int upper) {
    std::size_t consumed = 0;
    const std::string text(raw);
    const long value = std::stol(text, &consumed, 10);
    if (consumed != text.size() || value < lower || value > upper) {
        throw std::invalid_argument(std::string("invalid_") + name);
    }
    return static_cast<int>(value);
}

std::uint64_t parse_seed(const char* raw) {
    std::size_t consumed = 0;
    const std::string text(raw);
    const unsigned long long value = std::stoull(text, &consumed, 10);
    if (consumed != text.size() || value == 0) {
        throw std::invalid_argument("invalid_seed");
    }
    return static_cast<std::uint64_t>(value);
}

void reference_solve(
    int ncol,
    int nlev,
    int klev,
    const std::vector<double>& diagonal,
    const std::vector<double>& upper,
    const std::vector<double>& lower,
    const std::vector<double>& rhs,
    std::vector<long double>& reference) {
    const int start = klev;
    const int end = nlev - 2;
    const int active = end - start + 1;
    std::vector<long double> transformed_upper(static_cast<std::size_t>(active));
    std::vector<long double> transformed_rhs(static_cast<std::size_t>(active));
    for (int column = 0; column < ncol; ++column) {
        const auto first = offset(column, start, ncol);
        long double denominator = diagonal[first];
        transformed_upper[0] = active == 1 ? 0.0L : static_cast<long double>(upper[first]) / denominator;
        transformed_rhs[0] = static_cast<long double>(rhs[first]) / denominator;
        for (int item = 1; item < active; ++item) {
            const int level = start + item;
            const auto index = offset(column, level, ncol);
            denominator = static_cast<long double>(diagonal[index]) -
                          static_cast<long double>(lower[index]) * transformed_upper[item - 1];
            transformed_upper[item] =
                item + 1 == active ? 0.0L : static_cast<long double>(upper[index]) / denominator;
            transformed_rhs[item] =
                (static_cast<long double>(rhs[index]) -
                 static_cast<long double>(lower[index]) * transformed_rhs[item - 1]) /
                denominator;
        }
        reference[offset(column, end, ncol)] = transformed_rhs[active - 1];
        for (int item = active - 2; item >= 0; --item) {
            const int level = start + item;
            reference[offset(column, level, ncol)] =
                transformed_rhs[item] - transformed_upper[item] * reference[offset(column, level + 1, ncol)];
        }
    }
}

bool write_all(int descriptor, const void* data, std::size_t size) {
    const auto* bytes = static_cast<const char*>(data);
    while (size > 0) {
        const ssize_t written = ::write(descriptor, bytes, size);
        if (written < 0 && errno == EINTR) {
            continue;
        }
        if (written <= 0) {
            return false;
        }
        bytes += written;
        size -= static_cast<std::size_t>(written);
    }
    return true;
}

void terminate_worker(pid_t worker_pid, bool isolated_group) {
    if (worker_pid > 0) {
        // The worker gets its own process group before exec.  Kill the group
        // first so a participant-created descendant cannot outlive a case;
        // keep the direct-child fallback for a failed setpgid race.
        if (!isolated_group || ::kill(-worker_pid, SIGTERM) != 0) {
            (void)::kill(worker_pid, SIGTERM);
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        if (!isolated_group || ::kill(-worker_pid, SIGKILL) != 0) {
            (void)::kill(worker_pid, SIGKILL);
        }
    }
}

bool group_has_other_members(pid_t group, pid_t self_pid) {
    if (group <= 0) {
        return true;
    }
    DIR* directory = ::opendir("/proc");
    if (directory == nullptr) {
        return true;
    }
    bool found = false;
    while (const dirent* entry = ::readdir(directory)) {
        char* end = nullptr;
        const long raw_pid = std::strtol(entry->d_name, &end, 10);
        if (end == entry->d_name || *end != '\0' || raw_pid <= 0 || raw_pid == self_pid) {
            continue;
        }
        const pid_t pid = static_cast<pid_t>(raw_pid);
        // A zombie cannot continue computation or hold a pipe.  Ignore it so
        // a normal wait/reap does not look like a descendant escape.
        std::ifstream stat_file(std::string("/proc/") + entry->d_name + "/stat");
        std::string stat_line;
        char state = '?';
        if (std::getline(stat_file, stat_line)) {
            const std::size_t closing = stat_line.rfind(')');
            if (closing != std::string::npos && closing + 2 < stat_line.size()) {
                state = stat_line[closing + 2];
            }
        }
        if (state == 'Z' || pid == self_pid || ::getpgid(pid) != group) {
            continue;
        }
        found = true;
        (void)::kill(pid, SIGKILL);
    }
    ::closedir(directory);
    return found;
}

struct WorkerReply {
    bool valid = false;
    bool process_clean = false;
    std::vector<double> output;
    double elapsed_seconds = 0.0;
};

WorkerReply invoke_worker(const std::filesystem::path& worker,
                          const std::vector<double>& diagonal,
                          const std::vector<double>& upper,
                          const std::vector<double>& lower,
                          const std::vector<double>& rhs,
                          int ncol, int nlev, int klev, int repetitions) {
    WorkerReply reply;
    if (diagonal.size() != upper.size() || diagonal.size() != lower.size() || diagonal.size() != rhs.size()) {
        return reply;
    }
    const std::size_t count = diagonal.size();
    if (count > (kMaximumWorkerOutputBytes - kWorkerOutputMagic.size() - sizeof(std::uint64_t)) / sizeof(double)) {
        return reply;
    }
    const std::size_t bytes = count * sizeof(double);
    const std::size_t expected_output = kWorkerOutputMagic.size() + sizeof(std::uint64_t) + bytes;

    const std::string input_name = (worker.parent_path() / ".nemo-input-XXXXXX").string();
    if (input_name.size() + 1 > PATH_MAX) {
        return reply;
    }
    std::array<char, PATH_MAX> input_template{};
    std::memcpy(input_template.data(), input_name.c_str(), input_name.size() + 1);
    const int input_fd = ::mkstemp(input_template.data());
    if (input_fd < 0) {
        return reply;
    }
    (void)::fchmod(input_fd, 0600);
    (void)::unlink(input_template.data());
    const std::uint32_t version = kProtocolVersion;
    const std::uint32_t wire_ncol = static_cast<std::uint32_t>(ncol);
    const std::uint32_t wire_nlev = static_cast<std::uint32_t>(nlev);
    const std::uint32_t wire_klev = static_cast<std::uint32_t>(klev);
    const std::uint32_t wire_repetitions = static_cast<std::uint32_t>(repetitions);
    const std::uint64_t wire_count = static_cast<std::uint64_t>(count);
    bool input_ok = write_all(input_fd, kWorkerInputMagic.data(), kWorkerInputMagic.size()) &&
                    write_all(input_fd, &version, sizeof(version)) &&
                    write_all(input_fd, &wire_ncol, sizeof(wire_ncol)) &&
                    write_all(input_fd, &wire_nlev, sizeof(wire_nlev)) &&
                    write_all(input_fd, &wire_klev, sizeof(wire_klev)) &&
                    write_all(input_fd, &wire_repetitions, sizeof(wire_repetitions)) &&
                    write_all(input_fd, &wire_count, sizeof(wire_count)) &&
                    write_all(input_fd, diagonal.data(), bytes) && write_all(input_fd, upper.data(), bytes) &&
                    write_all(input_fd, lower.data(), bytes) && write_all(input_fd, rhs.data(), bytes);
    if (!input_ok || ::lseek(input_fd, 0, SEEK_SET) < 0) {
        ::close(input_fd);
        return reply;
    }

    int output_pipe[2] = {-1, -1};
    if (::pipe(output_pipe) != 0) {
        ::close(input_fd);
        return reply;
    }
    const pid_t child = ::fork();
    if (child < 0) {
        ::close(input_fd);
        ::close(output_pipe[0]);
        ::close(output_pipe[1]);
        return reply;
    }
    if (child == 0) {
        // Keep the untrusted worker out of the trusted host's session and
        // process group.  A participant can still be terminated by the host
        // using -pid, but cannot accidentally signal the host via a
        // group-wide operation.  ``setsid`` also prevents the participant
        // from joining the host group later with setpgid(2).
        if (::setsid() < 0 && ::setpgid(0, 0) != 0) {
            _exit(126);
        }
        if (::getpgrp() != ::getpid()) {
            _exit(126);
        }
        (void)::dup2(input_fd, STDIN_FILENO);
        (void)::dup2(output_pipe[1], STDOUT_FILENO);
        const int null_fd = ::open("/dev/null", O_WRONLY | O_CLOEXEC);
        if (null_fd >= 0) {
            (void)::dup2(null_fd, STDERR_FILENO);
            ::close(null_fd);
        }
        ::close(input_fd);
        ::close(output_pipe[0]);
        ::close(output_pipe[1]);
        ::execl(worker.c_str(), worker.c_str(), static_cast<char*>(nullptr));
        _exit(127);
    }
    // Set the group from the parent as well to close the short fork/exec race.
    // If both sides fail, fail closed and never send a negative-pid signal.
    const bool worker_group_isolated =
        (::setpgid(child, child) == 0) || (::getpgid(child) == child);
    ::close(input_fd);
    ::close(output_pipe[1]);

    const auto started = std::chrono::steady_clock::now();
    std::vector<char> received;
    received.reserve(std::min<std::size_t>(expected_output, 16 * 1024 * 1024));
    bool timed_out = false;
    bool output_overflow = false;
    bool pipe_open = true;
    while (pipe_open) {
        const auto now = std::chrono::steady_clock::now();
        const double elapsed = std::chrono::duration<double>(now - started).count();
        if (elapsed >= kWorkerTimeoutSeconds) {
            timed_out = true;
            terminate_worker(child, worker_group_isolated);
            break;
        }
        struct pollfd descriptor {output_pipe[0], POLLIN | POLLHUP | POLLERR, 0};
        const int wait_ms = static_cast<int>(std::min(100.0, (kWorkerTimeoutSeconds - elapsed) * 1000.0));
        const int polled = ::poll(&descriptor, 1, std::max(1, wait_ms));
        if (polled < 0 && errno == EINTR) {
            continue;
        }
        if (polled < 0) {
            terminate_worker(child, worker_group_isolated);
            pipe_open = false;
            break;
        }
        if (polled == 0) {
            continue;
        }
        if ((descriptor.revents & (POLLIN | POLLHUP | POLLERR)) != 0) {
            std::array<char, 64 * 1024> chunk{};
            const ssize_t read_count = ::read(output_pipe[0], chunk.data(), chunk.size());
            if (read_count == 0) {
                pipe_open = false;
            } else if (read_count < 0 && errno != EINTR) {
                terminate_worker(child, worker_group_isolated);
                pipe_open = false;
            } else if (read_count > 0) {
                if (received.size() > expected_output ||
                    static_cast<std::size_t>(read_count) > expected_output - received.size()) {
                    output_overflow = true;
                    terminate_worker(child, worker_group_isolated);
                    pipe_open = false;
                } else {
                    received.insert(received.end(), chunk.data(), chunk.data() + read_count);
                }
            }
        }
    }
    ::close(output_pipe[0]);
    int status = 0;
    (void)::waitpid(child, &status, 0);
    reply.elapsed_seconds =
        std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
    const bool descendants = !worker_group_isolated || group_has_other_members(child, child);
    reply.process_clean = worker_group_isolated && !descendants && !timed_out && !output_overflow;
    if (!reply.process_clean || !WIFEXITED(status) || WEXITSTATUS(status) != 0 || received.size() != expected_output) {
        return reply;
    }
    if (!std::equal(kWorkerOutputMagic.begin(), kWorkerOutputMagic.end(), received.begin())) {
        return reply;
    }
    std::uint64_t output_count = 0;
    std::memcpy(&output_count, received.data() + kWorkerOutputMagic.size(), sizeof(output_count));
    if (output_count != wire_count) {
        return reply;
    }
    reply.output.resize(count);
    std::memcpy(reply.output.data(), received.data() + kWorkerOutputMagic.size() + sizeof(output_count), bytes);
    reply.valid = true;
    return reply;
}

int host_main(int argc, char** argv) {
    try {
        if (argc != 6) {
            throw std::invalid_argument("usage");
        }
        const int ncol = parse_int(argv[1], "ncol", 8, 1 << 20);
        const int nlev = parse_int(argv[2], "nlev", 8, 4096);
        const int klev = parse_int(argv[3], "klev", 0, 1);
        const int repetitions = parse_int(argv[4], "repetitions", 1, 100000);
        std::uint64_t state = parse_seed(argv[5]);
        std::size_t count = 0;
        if (!checked_element_count(ncol, nlev, count)) {
            throw std::invalid_argument("case_too_large");
        }

        std::vector<double> diagonal(count, 1.0);
        std::vector<double> upper(count, 0.0);
        std::vector<double> lower(count, 0.0);
        std::vector<double> rhs(count, 0.0);
        std::vector<long double> reference(count, 0.0L);
        const int start = klev;
        const int end = nlev - 2;
        for (int level = start; level <= end; ++level) {
            for (int column = 0; column < ncol; ++column) {
                const auto index = offset(column, level, ncol);
                const double left = level == start ? 0.0 : -(0.04 + 0.12 * unit_random(state));
                const double right = level == end ? 0.0 : -(0.04 + 0.12 * unit_random(state));
                lower[index] = left;
                upper[index] = right;
                diagonal[index] = 1.15 + std::abs(left) + std::abs(right) + 0.25 * unit_random(state);
                rhs[index] =
                    std::sin(0.017 * (column + 1) + 0.113 * (level + 1)) + 0.2 * (unit_random(state) - 0.5);
            }
        }
        reference_solve(ncol, nlev, klev, diagonal, upper, lower, rhs, reference);

        const std::filesystem::path self = std::filesystem::absolute(argv[0]);
        const std::filesystem::path worker = self.parent_path() / "nemo_native_worker";
        if (!std::filesystem::is_regular_file(worker) || ::access(worker.c_str(), X_OK) != 0) {
            throw std::invalid_argument("worker_unavailable");
        }
        const WorkerReply reply = invoke_worker(worker, diagonal, upper, lower, rhs, ncol, nlev, klev, repetitions);
        const std::vector<double>& output = reply.output;

        long double error_square = 0.0L;
        long double reference_square = 0.0L;
        long double residual_square = 0.0L;
        long double rhs_square = 0.0L;
        long double checksum = 0.0L;
        bool finite = reply.valid;
        std::size_t ordinal = 0;
        for (int level = start; level <= end && finite; ++level) {
            for (int column = 0; column < ncol; ++column) {
                const auto index = offset(column, level, ncol);
                const long double observed = output[index];
                finite = finite && std::isfinite(static_cast<double>(observed));
                const long double delta = observed - reference[index];
                error_square += delta * delta;
                reference_square += reference[index] * reference[index];
                long double applied = static_cast<long double>(diagonal[index]) * observed;
                if (level > start) {
                    applied += static_cast<long double>(lower[index]) * output[offset(column, level - 1, ncol)];
                }
                if (level < end) {
                    applied += static_cast<long double>(upper[index]) * output[offset(column, level + 1, ncol)];
                }
                const long double residual = applied - static_cast<long double>(rhs[index]);
                residual_square += residual * residual;
                rhs_square += static_cast<long double>(rhs[index]) * rhs[index];
                checksum += observed * static_cast<long double>((ordinal % 104729U) + 1U);
                ++ordinal;
            }
        }
        const double relative_error = static_cast<double>(
            std::sqrt(error_square / std::max(reference_square, 1.0e-60L)));
        const double relative_residual = static_cast<double>(
            std::sqrt(residual_square / std::max(rhs_square, 1.0e-60L)));
        const bool correct = reply.process_clean && finite && relative_error <= 5.0e-12 && relative_residual <= 5.0e-12;
        std::cout << std::setprecision(17)
                  << "{\"correct\":" << (correct ? "true" : "false")
                  << ",\"finite\":" << (finite ? "true" : "false")
                  << ",\"kernel_seconds\":" << reply.elapsed_seconds
                  << ",\"relative_error\":" << relative_error
                  << ",\"relative_residual\":" << relative_residual
                  << ",\"checksum\":" << static_cast<double>(checksum)
                  << ",\"active_value_count\":" << ordinal << "}\n";
        return correct ? 0 : 2;
    } catch (const std::exception&) {
        std::cout << "{\"correct\":false,\"error_category\":\"native_runner_rejected\"}\n";
        return 3;
    }
}

#endif

}  // namespace

int main(int argc, char** argv) {
#ifdef NEMO_WORKER
    (void)argc;
    (void)argv;
    return worker_main();
#else
    return host_main(argc, argv);
#endif
}
