"""Reference simulators used by the public benchmark.

The hidden verifier carries its own copy of these routines so edits in `/app`
cannot alter grading.
"""

from __future__ import annotations

import math
import time

from collections.abc import Callable
from statistics import median
from typing import Any

import numpy as np


SQRT1_2 = 1.0 / math.sqrt(2.0)


def single_qubit_matrix(gate: dict[str, Any]) -> np.ndarray:
    kind = gate['gate']
    if kind == 'h':
        return np.array([[SQRT1_2, SQRT1_2], [SQRT1_2, -SQRT1_2]], dtype=np.complex128)
    theta = float(gate['theta'])
    if kind == 'rx':
        c = math.cos(theta / 2.0)
        s = math.sin(theta / 2.0)
        return np.array([[c, -1j * s], [-1j * s, c]], dtype=np.complex128)
    if kind == 'rz':
        return np.array(
            [[np.exp(-0.5j * theta), 0.0], [0.0, np.exp(0.5j * theta)]],
            dtype=np.complex128,
        )
    raise ValueError(f'Unsupported single-qubit gate: {kind}')


def apply_single_fast(state: np.ndarray, qubit: int, matrix: np.ndarray) -> None:
    step = 1 << qubit
    period = step << 1
    for base in range(0, state.size, period):
        for offset in range(step):
            i0 = base + offset
            i1 = i0 + step
            a0 = state[i0]
            a1 = state[i1]
            state[i0] = matrix[0, 0] * a0 + matrix[0, 1] * a1
            state[i1] = matrix[1, 0] * a0 + matrix[1, 1] * a1


def apply_cnot_fast(state: np.ndarray, control: int, target: int) -> None:
    target_mask = 1 << target
    control_mask = 1 << control
    for basis in range(state.size):
        if basis & control_mask and not basis & target_mask:
            other = basis | target_mask
            state[basis], state[other] = state[other], state[basis]


def apply_cz_fast(state: np.ndarray, control: int, target: int) -> None:
    mask = (1 << control) | (1 << target)
    for basis in range(state.size):
        if basis & mask == mask:
            state[basis] = -state[basis]


def reference_solve_case(case: dict[str, Any]) -> list[float]:
    state = np.zeros(1 << int(case['n_qubits']), dtype=np.complex128)
    state[0] = 1.0
    for gate in case['gates']:
        kind = gate['gate']
        if kind in {'h', 'rx', 'rz'}:
            apply_single_fast(state, int(gate['qubit']), single_qubit_matrix(gate))
        elif kind == 'cnot':
            apply_cnot_fast(state, int(gate['control']), int(gate['target']))
        elif kind == 'cz':
            apply_cz_fast(state, int(gate['control']), int(gate['target']))
        else:
            raise ValueError(f'Unsupported gate: {kind}')
    return [float(abs(state[int(index)]) ** 2) for index in case['measurements']]


def expand_single_gate(n_qubits: int, qubit: int, matrix: np.ndarray) -> np.ndarray:
    dim = 1 << n_qubits
    full = np.zeros((dim, dim), dtype=np.complex128)
    clear_mask = ~(1 << qubit)
    for basis in range(dim):
        bit = (basis >> qubit) & 1
        for new_bit in (0, 1):
            target = (basis & clear_mask) | (new_bit << qubit)
            full[target, basis] = matrix[new_bit, bit]
    return full


def expand_two_qubit_gate(n_qubits: int, gate: dict[str, Any]) -> np.ndarray:
    dim = 1 << n_qubits
    full = np.zeros((dim, dim), dtype=np.complex128)
    control = int(gate['control'])
    target = int(gate['target'])
    target_mask = 1 << target
    control_mask = 1 << control
    for basis in range(dim):
        if gate['gate'] == 'cnot' and basis & control_mask:
            full[basis ^ target_mask, basis] = 1.0
        elif gate['gate'] == 'cz' and basis & control_mask and basis & target_mask:
            full[basis, basis] = -1.0
        else:
            full[basis, basis] = 1.0
    return full


def slow_baseline_solve_case(case: dict[str, Any]) -> list[float]:
    n_qubits = int(case['n_qubits'])
    state = np.zeros(1 << n_qubits, dtype=np.complex128)
    state[0] = 1.0
    for gate in case['gates']:
        kind = gate['gate']
        if kind in {'h', 'rx', 'rz'}:
            op = expand_single_gate(n_qubits, int(gate['qubit']), single_qubit_matrix(gate))
        elif kind in {'cnot', 'cz'}:
            op = expand_two_qubit_gate(n_qubits, gate)
        else:
            raise ValueError(f'Unsupported gate: {kind}')
        state = op @ state
    return [float(abs(state[int(index)]) ** 2) for index in case['measurements']]


def time_case(func: Callable[[dict[str, Any]], list[float]], case: dict[str, Any], repeats: int = 3) -> float:
    timings: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        func(case)
        timings.append(time.perf_counter() - start)
    return median(timings)
