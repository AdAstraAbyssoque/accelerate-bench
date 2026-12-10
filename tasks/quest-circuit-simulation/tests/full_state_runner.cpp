#include "quest.h"
#include <chrono>
#include <complex>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

struct Gate { std::string name; int control = -1; int target = -1; double parameter = 0; };

int main() {
    char family; int qubits, repetitions, gate_count;
    if (!(std::cin >> family >> qubits >> repetitions >> gate_count)) return 20;
    if ((family != 'S' && family != 'D') || qubits < 1 || qubits > 14 ||
        repetitions < 1 || repetitions > 64 || gate_count < 1 || gate_count > 256) return 21;
    std::vector<Gate> gates(gate_count);
    for (auto& gate : gates) {
        std::cin >> gate.name;
        if (gate.name == "cx") std::cin >> gate.control >> gate.target;
        else if (gate.name == "rx" || gate.name == "ry" || gate.name == "rz" || gate.name == "depol")
            std::cin >> gate.target >> gate.parameter;
        else std::cin >> gate.target;
        if (!std::cin) return 22;
    }
    initQuESTEnv();
    Qureg qureg = family == 'D' ? createDensityQureg(qubits) : createQureg(qubits);
    initZeroState(qureg);
    auto start = std::chrono::steady_clock::now();
    for (int repetition = 0; repetition < repetitions; ++repetition) {
        for (const auto& gate : gates) {
            if (gate.name == "h") applyHadamard(qureg, gate.target);
            else if (gate.name == "x") applyPauliX(qureg, gate.target);
            else if (gate.name == "z") applyPauliZ(qureg, gate.target);
            else if (gate.name == "cx") applyControlledPauliX(qureg, gate.control, gate.target);
            else if (gate.name == "rx") applyRotateX(qureg, gate.target, gate.parameter);
            else if (gate.name == "ry") applyRotateY(qureg, gate.target, gate.parameter);
            else if (gate.name == "rz") applyRotateZ(qureg, gate.target, gate.parameter);
            else if (gate.name == "depol" && family == 'D') mixDepolarising(qureg, gate.target, gate.parameter);
            else return 23;
        }
    }
    auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now() - start).count();
    std::cout << "accelbench.quest-full-state.v1\n" << family << ' ' << qubits << ' '
              << qureg.numAmps << ' ' << elapsed << '\n' << std::fixed << std::setprecision(12);
    for (qindex index = 0; index < qureg.numAmps; ++index)
        std::cout << std::real(qureg.cpuAmps[index]) << ' ' << std::imag(qureg.cpuAmps[index]) << '\n';
    std::cout << "measurements\n";
    for (int qubit = 0; qubit < qubits; ++qubit)
        std::cout << qubit << ' ' << calcProbOfQubitOutcome(qureg, qubit, 1) << '\n';
    destroyQureg(qureg); finalizeQuESTEnv();
    return 0;
}
