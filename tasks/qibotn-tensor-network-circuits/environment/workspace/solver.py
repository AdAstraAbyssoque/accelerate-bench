"""Legacy ASC26 API retained as an additional regression surface."""

from __future__ import annotations

import math

from typing import Any

import numpy as np


SQRT1_2 = 1.0 / math.sqrt(2.0)

_H = 0
_RX = 1
_RZ = 2
_CNOT_HIGH_CONTROL = 3
_CNOT_LOW_CONTROL = 4
_CZ = 5
_U = 6

_PLAN_CACHE: dict[int, tuple[dict[str, Any], tuple[Any, ...]]] = {}


def _single_shape(n_qubits: int, qubit: int) -> tuple[int, int, int]:
    return (1 << (n_qubits - qubit - 1), 2, 1 << qubit)


def _two_shape(n_qubits: int, a: int, b: int) -> tuple[int, int, int, int, int, int, int]:
    low = a if a < b else b
    high = b if a < b else a
    return (
        1 << (n_qubits - high - 1),
        2,
        1 << (high - low - 1),
        2,
        1 << low,
        low,
        high,
    )


def _single_matrix(gate: dict[str, Any]) -> tuple[complex, complex, complex, complex]:
    kind = gate['gate']
    if kind == 'h':
        return (SQRT1_2, SQRT1_2, SQRT1_2, -SQRT1_2)
    theta = 0.5 * float(gate['theta'])
    if kind == 'rx':
        c = math.cos(theta)
        ms = complex(0.0, -math.sin(theta))
        return (c, ms, ms, c)
    if kind == 'rz':
        c = math.cos(theta)
        s = math.sin(theta)
        return (complex(c, -s), 0j, 0j, complex(c, s))
    raise ValueError(f'Unsupported single-qubit gate: {kind}')


def _compose_single(
    left: tuple[complex, complex, complex, complex],
    right: tuple[complex, complex, complex, complex],
) -> tuple[complex, complex, complex, complex]:
    la, lb, lc, ld = left
    ra, rb, rc, rd = right
    return (
        la * ra + lb * rc,
        la * rb + lb * rd,
        lc * ra + ld * rc,
        lc * rb + ld * rd,
    )


def _single_op(n_qubits: int, gate: dict[str, Any]) -> tuple[Any, ...]:
    kind = gate['gate']
    shape = _single_shape(n_qubits, int(gate['qubit']))
    if kind == 'h':
        return (_H, shape)
    if kind == 'rx':
        theta = 0.5 * float(gate['theta'])
        return (_RX, shape, math.cos(theta), complex(0.0, -math.sin(theta)))
    if kind == 'rz':
        theta = 0.5 * float(gate['theta'])
        c = math.cos(theta)
        s = math.sin(theta)
        return (_RZ, shape, complex(c, -s), complex(c, s))
    raise ValueError(f'Unsupported single-qubit gate: {kind}')


def _compile_case(
    case: dict[str, Any],
) -> tuple[Any, ...]:
    n_qubits = int(case['n_qubits'])
    ops: list[tuple[Any, ...]] = []
    needs_work = False
    pending_counts = [0] * n_qubits
    pending_matrices: list[tuple[complex, complex, complex, complex] | None] = [None] * n_qubits
    pending_single_ops: list[tuple[Any, ...] | None] = [None] * n_qubits

    def flush(qubit: int) -> None:
        nonlocal needs_work
        count = pending_counts[qubit]
        if count == 0:
            return
        if count == 1:
            op = pending_single_ops[qubit]
            if op is not None:
                ops.append(op)
                if op[0] == _RX:
                    needs_work = True
        else:
            matrix = pending_matrices[qubit]
            if matrix is None:
                raise ValueError('Missing pending matrix')
            a, b, c, d = matrix
            shape = _single_shape(n_qubits, qubit)
            if b == 0j and c == 0j:
                ops.append((_RZ, shape, a, d))
            else:
                ops.append((_U, shape, a, b, c, d))
                needs_work = True
        pending_counts[qubit] = 0
        pending_matrices[qubit] = None
        pending_single_ops[qubit] = None

    for gate in case['gates']:
        kind = gate['gate']
        if kind in {'h', 'rx', 'rz'}:
            qubit = int(gate['qubit'])
            matrix = _single_matrix(gate)
            if pending_counts[qubit] == 0:
                pending_matrices[qubit] = matrix
                pending_single_ops[qubit] = _single_op(n_qubits, gate)
            else:
                previous = pending_matrices[qubit]
                if previous is None:
                    raise ValueError('Missing pending matrix')
                pending_matrices[qubit] = _compose_single(matrix, previous)
            pending_counts[qubit] += 1
        elif kind == 'cnot':
            control = int(gate['control'])
            target = int(gate['target'])
            flush(control)
            flush(target)
            shape = _two_shape(n_qubits, control, target)
            ops.append((_CNOT_HIGH_CONTROL if control == shape[6] else _CNOT_LOW_CONTROL, shape[:5]))
        elif kind == 'cz':
            control = int(gate['control'])
            target = int(gate['target'])
            flush(control)
            flush(target)
            ops.append((_CZ, _two_shape(n_qubits, control, target)[:5]))
        else:
            raise ValueError(f'Unsupported gate: {kind}')

    for qubit in range(n_qubits):
        flush(qubit)

    measurements = tuple(int(index) for index in case['measurements'])
    measurement_array = np.asarray(measurements, dtype=np.intp)
    dim = 1 << n_qubits
    scratch0 = np.empty(max(1, dim >> 1), dtype=np.complex128)
    scratch1 = np.empty_like(scratch0) if needs_work else scratch0
    initial_state = np.zeros(dim, dtype=np.complex128)
    initial_state[0] = 1.0
    return n_qubits, tuple(ops), measurements, measurement_array, scratch0, scratch1, initial_state


def _get_plan(
    case: dict[str, Any],
) -> tuple[Any, ...]:
    key = id(case)
    cached = _PLAN_CACHE.get(key)
    if cached is not None and cached[0] is case:
        return cached[1]
    plan = _compile_case(case)
    _PLAN_CACHE[key] = (case, plan)
    return plan


def _execute_plan(plan: tuple[Any, ...]) -> list[float]:
    _n_qubits, ops, _measurements, measurement_array, scratch0, scratch1, initial_state = plan
    state = initial_state.copy()
    copyto = np.copyto
    add = np.add
    subtract = np.subtract
    multiply = np.multiply
    scale_h = SQRT1_2

    for op in ops:
        code = op[0]
        if code == _H:
            view = state.reshape(op[1])
            zero = view[:, 0, :]
            one = view[:, 1, :]
            tmp = scratch0[: zero.size].reshape(zero.shape)
            copyto(tmp, zero)
            add(zero, one, out=zero)
            zero *= scale_h
            subtract(tmp, one, out=one)
            one *= scale_h
        elif code == _RX:
            view = state.reshape(op[1])
            zero = view[:, 0, :]
            one = view[:, 1, :]
            tmp = scratch0[: zero.size].reshape(zero.shape)
            work = scratch1[: zero.size].reshape(zero.shape)
            c = op[2]
            ms = op[3]
            copyto(tmp, zero)
            multiply(tmp, ms, out=work)
            multiply(one, ms, out=zero)
            multiply(tmp, c, out=tmp)
            add(zero, tmp, out=zero)
            multiply(one, c, out=one)
            add(one, work, out=one)
        elif code == _RZ:
            view = state.reshape(op[1])
            view[:, 0, :] *= op[2]
            view[:, 1, :] *= op[3]
        elif code == _U:
            view = state.reshape(op[1])
            zero = view[:, 0, :]
            one = view[:, 1, :]
            tmp = scratch0[: zero.size].reshape(zero.shape)
            work = scratch1[: zero.size].reshape(zero.shape)
            copyto(tmp, zero)
            multiply(tmp, op[4], out=work)
            multiply(one, op[3], out=zero)
            multiply(tmp, op[2], out=tmp)
            add(zero, tmp, out=zero)
            multiply(one, op[5], out=one)
            add(one, work, out=one)
        elif code == _CNOT_HIGH_CONTROL:
            view = state.reshape(op[1])
            left = view[:, 1, :, 0, :]
            right = view[:, 1, :, 1, :]
            tmp = scratch0[: left.size].reshape(left.shape)
            copyto(tmp, left)
            copyto(left, right)
            copyto(right, tmp)
        elif code == _CNOT_LOW_CONTROL:
            view = state.reshape(op[1])
            left = view[:, 0, :, 1, :]
            right = view[:, 1, :, 1, :]
            tmp = scratch0[: left.size].reshape(left.shape)
            copyto(tmp, left)
            copyto(left, right)
            copyto(right, tmp)
        elif code == _CZ:
            state.reshape(op[1])[:, 1, :, 1, :] *= -1.0
        else:
            raise ValueError(f'Unsupported op code: {code}')

    amps = state[measurement_array]
    return (amps.real * amps.real + amps.imag * amps.imag).tolist()


def solve_case(case: dict[str, Any]) -> list[float]:
    return _execute_plan(_get_plan(case))


def solve_cases(cases: list[dict[str, Any]]) -> list[list[float]]:
    return [_execute_plan(_get_plan(case)) for case in cases]
