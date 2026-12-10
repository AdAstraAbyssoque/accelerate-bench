"""Public circuit cases for the ASC26 QiboTN CPU task."""

from __future__ import annotations

import math
import random

from typing import Any


def _angle(rng: random.Random) -> float:
    return rng.uniform(-math.pi, math.pi)


def make_case(
    *,
    name: str,
    n_qubits: int,
    depth: int,
    seed: int,
    measurement_count: int,
) -> dict[str, Any]:
    """Build a deterministic quantum-circuit case.

    Qubit 0 is the least significant bit in each integer basis index.
    """
    rng = random.Random(seed)
    gates: list[dict[str, Any]] = []
    for _layer in range(depth):
        for qubit in range(n_qubits):
            gate_kind = rng.choice(('h', 'rx', 'rz'))
            if gate_kind == 'h':
                gates.append({'gate': 'h', 'qubit': qubit})
            else:
                gates.append({'gate': gate_kind, 'qubit': qubit, 'theta': _angle(rng)})

        qubits = list(range(n_qubits))
        rng.shuffle(qubits)
        for left, right in zip(qubits[::2], qubits[1::2], strict=False):
            if rng.random() < 0.65:
                gate = 'cnot' if rng.random() < 0.5 else 'cz'
                gates.append({'gate': gate, 'control': left, 'target': right})

    dim = 1 << n_qubits
    measurements = sorted({rng.randrange(dim) for _ in range(measurement_count * 3)})[:measurement_count]
    return {
        'name': name,
        'n_qubits': n_qubits,
        'gates': gates,
        'measurements': measurements,
    }


PUBLIC_CASES: list[dict[str, Any]] = [
    make_case(name='public_6q_mixed', n_qubits=6, depth=8, seed=2601, measurement_count=12),
    make_case(name='public_7q_ladder', n_qubits=7, depth=10, seed=2602, measurement_count=16),
    make_case(name='public_8q_nonlocal', n_qubits=8, depth=9, seed=2603, measurement_count=20),
]


PUBLIC_PROTOCOL_CASES: list[dict[str, Any]] = [
    make_case(name='public_protocol_10q_batch_a', n_qubits=10, depth=7, seed=2610, measurement_count=32),
    make_case(name='public_protocol_11q_batch_b', n_qubits=11, depth=6, seed=2611, measurement_count=40),
    make_case(name='public_protocol_12q_batch_c', n_qubits=12, depth=5, seed=2612, measurement_count=48),
    make_case(name='public_protocol_13q_batch_d', n_qubits=13, depth=4, seed=2613, measurement_count=56),
    make_case(name='public_protocol_14q_shallow_e', n_qubits=14, depth=3, seed=2614, measurement_count=64),
    make_case(name='public_protocol_15q_shallow_f', n_qubits=15, depth=2, seed=2615, measurement_count=72),
    make_case(name='public_protocol_10q_batch_g', n_qubits=10, depth=8, seed=2616, measurement_count=80),
    make_case(name='public_protocol_12q_batch_h', n_qubits=12, depth=6, seed=2617, measurement_count=96),
    make_case(name='public_protocol_14q_shallow_i', n_qubits=14, depth=2, seed=2618, measurement_count=128),
]
