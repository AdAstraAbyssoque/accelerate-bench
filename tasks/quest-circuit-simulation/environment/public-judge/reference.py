"""Small CPU-only public reference for the staged QuEST contract.

This is deliberately a public contract probe, not the hidden QuEST verifier.
It implements only the four gate forms documented in public_fixture.json.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

SQRT_HALF = 1.0 / math.sqrt(2.0)


def _validate_case(case: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    qubits = case.get('qubits')
    gates = case.get('gates')
    if not isinstance(qubits, int) or isinstance(qubits, bool) or not 1 <= qubits <= 8:
        raise ValueError('invalid_qubit_count')
    if not isinstance(gates, list) or not gates or len(gates) > 128:
        raise ValueError('invalid_gate_list')
    return qubits, gates


def _apply_single(state: list[complex], qubits: int, target: int, matrix: tuple[tuple[complex, complex], ...]) -> None:
    if not isinstance(target, int) or target < 0 or target >= qubits:
        raise ValueError('invalid_gate_target')
    stride = 1 << target
    period = stride << 1
    for base in range(0, len(state), period):
        for offset in range(stride):
            left = base + offset
            right = left + stride
            a, b = state[left], state[right]
            state[left] = matrix[0][0] * a + matrix[0][1] * b
            state[right] = matrix[1][0] * a + matrix[1][1] * b


def _apply_cx(state: list[complex], control: int, target: int, qubits: int) -> None:
    if (
        not isinstance(control, int)
        or not isinstance(target, int)
        or control == target
        or min(control, target) < 0
        or max(control, target) >= qubits
    ):
        raise ValueError('invalid_control_target')
    control_bit = 1 << control
    target_bit = 1 << target
    for index in range(len(state)):
        if index & control_bit and not index & target_bit:
            other = index | target_bit
            state[index], state[other] = state[other], state[index]


def simulate_state(case: dict[str, Any]) -> list[complex]:
    qubits, gates = _validate_case(case)
    state = [0j] * (1 << qubits)
    state[0] = 1 + 0j
    matrices = {
        'h': ((SQRT_HALF + 0j, SQRT_HALF + 0j), (SQRT_HALF + 0j, -SQRT_HALF + 0j)),
        'x': ((0j, 1 + 0j), (1 + 0j, 0j)),
        'z': ((1 + 0j, 0j), (0j, -1 + 0j)),
    }
    for gate in gates:
        if not isinstance(gate, dict):
            raise ValueError('invalid_gate')
        name = gate.get('name')
        if name == 'cx':
            controls, targets = gate.get('controls'), gate.get('targets')
            if (
                not isinstance(controls, list)
                or len(controls) != 1
                or not isinstance(targets, list)
                or len(targets) != 1
            ):
                raise ValueError('invalid_control_target')
            _apply_cx(state, controls[0], targets[0], qubits)
        elif name in matrices:
            targets = gate.get('targets')
            if not isinstance(targets, list) or len(targets) != 1:
                raise ValueError('invalid_gate_target')
            _apply_single(state, qubits, targets[0], matrices[name])
        else:
            raise ValueError('unsupported_gate')
    return state


def _density_single(
    rho: list[complex],
    qubits: int,
    target: int,
    matrix: tuple[tuple[complex, complex], ...],
) -> None:
    """Apply U rho U-dagger to QuEST's column-major density layout."""
    dim = 1 << qubits
    for column in range(dim):
        vector = rho[column * dim : (column + 1) * dim]
        _apply_single(vector, qubits, target, matrix)
        rho[column * dim : (column + 1) * dim] = vector
    stride, period = 1 << target, 2 << target
    for base in range(0, dim, period):
        for offset in range(stride):
            left, right = base + offset, base + offset + stride
            for row in range(dim):
                a, b = rho[left * dim + row], rho[right * dim + row]
                rho[left * dim + row] = a * matrix[0][0].conjugate() + b * matrix[0][1].conjugate()
                rho[right * dim + row] = a * matrix[1][0].conjugate() + b * matrix[1][1].conjugate()


def _density_cx(rho: list[complex], qubits: int, control: int, target: int) -> None:
    if (
        not isinstance(control, int)
        or not isinstance(target, int)
        or control == target
        or min(control, target) < 0
        or max(control, target) >= qubits
    ):
        raise ValueError('invalid_control_target')
    dim = 1 << qubits
    permutation = [
        index ^ (1 << target) if index & (1 << control) else index
        for index in range(dim)
    ]
    old = rho[:]
    for column in range(dim):
        for row in range(dim):
            rho[column * dim + row] = old[permutation[column] * dim + permutation[row]]


def simulate_density(case: dict[str, Any]) -> list[complex]:
    """Independent public density-matrix reference for the published cases."""
    qubits, gates = _validate_case(case)
    dim = 1 << qubits
    rho = [0j] * (dim * dim)
    rho[0] = 1 + 0j
    matrices = {
        'h': ((SQRT_HALF + 0j, SQRT_HALF + 0j), (SQRT_HALF + 0j, -SQRT_HALF + 0j)),
        'x': ((0j, 1 + 0j), (1 + 0j, 0j)),
        'z': ((1 + 0j, 0j), (0j, -1 + 0j)),
    }
    for gate in gates:
        if not isinstance(gate, dict):
            raise ValueError('invalid_gate')
        name = gate.get('name')
        if name == 'cx':
            controls, targets = gate.get('controls'), gate.get('targets')
            if (
                not isinstance(controls, list)
                or len(controls) != 1
                or not isinstance(targets, list)
                or len(targets) != 1
            ):
                raise ValueError('invalid_control_target')
            _density_cx(rho, qubits, controls[0], targets[0])
        elif name in matrices:
            targets = gate.get('targets')
            if not isinstance(targets, list) or len(targets) != 1:
                raise ValueError('invalid_gate_target')
            _density_single(rho, qubits, targets[0], matrices[name])
        else:
            raise ValueError('unsupported_gate')
    return rho


def encode_state(state: list[complex]) -> list[list[float]]:
    return [[float(value.real), float(value.imag)] for value in state]


def expected_output(case: dict[str, Any]) -> list[list[float]]:
    state = simulate_state(case)
    if case.get('family') == 'state_vector_circuits':
        return encode_state(state)
    if case.get('family') == 'density_matrix_circuits':
        return encode_state([left * right.conjugate() for left in state for right in state])
    raise ValueError('unsupported_case_family')


def finite_output(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(pair, list)
        and len(pair) == 2
        and all(isinstance(component, (int, float)) and math.isfinite(float(component)) for component in pair)
        for pair in value
    )


def close_output(actual: Any, expected: list[list[float]], tolerance: float = 1e-9) -> bool:
    if not finite_output(actual) or len(actual) != len(expected):
        return False
    return all(
        abs(float(actual[index][component]) - expected[index][component]) <= tolerance
        for index in range(len(expected))
        for component in range(2)
    )


def _rounded_int64(value: float) -> int:
    scaled = value * 1_000_000_000_000.0
    return math.floor(scaled + 0.5) if scaled >= 0 else math.ceil(scaled - 0.5)


def _uint64(value: int) -> bytes:
    return (value & ((1 << 64) - 1)).to_bytes(8, byteorder='big', signed=False)


def expected_fingerprint(case: dict[str, Any]) -> str:
    """Match the host scale runner's deterministic 1e-12 state digest."""

    state = simulate_state(case)
    family = case.get('family')
    if family == 'state_vector_circuits':
        raw_state = state
        family_code = b'S'
    elif family == 'density_matrix_circuits':
        # QuEST stores density matrices column-major in its flattened CPU
        # amplitude buffer. The host runner fingerprints that raw order.
        raw_state = [row * column.conjugate() for column in state for row in state]
        family_code = b'D'
    else:
        raise ValueError('unsupported_case_family')
    digest = hashlib.sha256()
    digest.update(family_code)
    digest.update(_uint64(case['qubits']))
    digest.update(_uint64(len(raw_state)))
    for value in raw_state:
        digest.update(_uint64(_rounded_int64(float(value.real))))
        digest.update(_uint64(_rounded_int64(float(value.imag))))
    return f'sha256:{digest.hexdigest()}'
