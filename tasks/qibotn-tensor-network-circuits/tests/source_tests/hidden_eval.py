"""Hidden verifier for the ASC26 QiboTN CPU optimization task."""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import math
import os
import random
import select
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np

SQRT1_2 = 1.0 / math.sqrt(2.0)
FORBIDDEN_IMPORT_ROOTS = {'cupy', 'cuquantum', 'cutensornet'}
FORBIDDEN_TEXT_MARKERS = {
    'cuda',
    'cuda_visible_devices',
    'cuquantum',
    'cutensornet',
    'nvidia-smi',
    'torch.cuda',
}
NATIVE_BINARY_SUFFIXES = {'.so', '.a', '.o', '.dylib'}
PUBLIC_HARNESS_FILES = {
    Path('bench.py'),
    Path('qtn_cases.py'),
    Path('qtn_reference.py'),
    Path('submit.py'),
    Path('HUMAN_COMPARISON.md'),
}
PUBLIC_HUMAN_CONTEXT = {
    'comparison_scope': 'ASC26 public human-team context',
    'asc26_workload': 'QiboTN quantum circuit simulation',
    'known_public_results': [
        {
            'team': 'Peking University',
            'result': 'ASC26 Champion',
            'qibotn_detail': 'Public release says the team achieved excellent results in quantum circuit simulation.',
        },
        {'team': 'Tsinghua University', 'result': 'ASC26 Silver / runner-up'},
        {
            'team': 'Zhejiang University, Fudan University, Beijing University of Posts and Telecommunications',
            'result': 'Application Innovation Award recipients',
        },
    ],
    'public_runtime_table_available': False,
    'sources': [
        'https://www.asc-events.net/StudentChallenge/ASC26/final-competition.php',
        'https://www.businesswire.com/news/home/20260526720320/en/ASC26-Student-Supercomputer-Challenge-Concluded',
    ],
    'note': (
        'Public ASC26 announcements identify winners and QiboTN as a finals workload, '
        'but do not publish per-team QiboTN runtimes. Numeric agent-vs-human speedup '
        'requires ASC26_HUMAN_RUNTIME_SECONDS from a real human/team run on comparable cases.'
    ),
}

# Stdout from the hidden verifier is a public receipt when the verifier is
# routed through the practice OJ.  Keep arbitrary runner/exception text out
# of that receipt, especially private case names and seed-bearing diagnostics.
PUBLIC_FAILURE_CODES = frozenset(
    {
        '',
        'archive_invalid',
        'archive_too_large',
        'build_failed',
        'correctness_failed',
        'result_invalid',
        'resource_violation',
        'judge_timeout',
        'judge_failed',
        'internal_error',
    }
)


def _public_failure_code(value: Any) -> str:
    text = str(value or '').strip().lower()
    if not text:
        return ''
    if text in PUBLIC_FAILURE_CODES:
        return text
    if any(token in text for token in ('timeout', 'timed out', 'deadline', 'repeat ')):
        return 'judge_timeout'
    if any(token in text for token in ('too large', 'compression ratio', 'bytes >', 'too much data')):
        return 'archive_too_large'
    if any(token in text for token in ('archive', 'tar', 'zip', 'path traversal', 'symlink')):
        return 'archive_invalid'
    if any(token in text for token in ('gpu', 'cuda', 'accelerator', 'resource violation', 'resource limit')):
        return 'resource_violation'
    if any(token in text for token in ('build failed', 'build_error', 'compile failed', 'compilation')):
        return 'build_failed'
    if any(token in text for token in ('schema', 'nan', 'inf', 'missing field', 'invalid result', 'duplicate key')):
        return 'result_invalid'
    if any(token in text for token in ('wrong output', 'incorrect', 'correctness', 'mismatch', 'case failed')):
        return 'correctness_failed'
    return 'judge_failed'


OFFICIAL_ASC_CONTEXT = {
    'source': 'ASC26 Final Competition Notification',
    'source_url': 'https://www.asc-events.net/StudentChallenge/ASC26/static/ASC26FinalCompetitionNotification.pdf',
    'application': 'QiboTN',
    'official_correctness_reference': 'Qibojit state-vector simulator',
    'official_runtime_scoring': 'P5 is calculated like P3: workload score uses Ti_min / Ti among participating teams.',
    'note': (
        'The synthetic diagnostic baseline emitted by this verifier is not an ASC26 official baseline. '
        'It is retained only for local optimization feedback and workload sizing.'
    ),
}
REFERENCE_RUNTIME_SECONDS = 228.54512311
PROFILE_SCHEDULING_TARGET_SECONDS = {
    'smoke': float(os.getenv('ASC26_SMOKE_SCHEDULING_TARGET_SECONDS', '0')),
    'public-smoke-large': float(os.getenv('ASC26_PUBLIC_SCHEDULING_TARGET_SECONDS', '600')),
    'final': float(os.getenv('ASC26_FINAL_SCHEDULING_TARGET_SECONDS', '3600')),
}
_BASIS_INDEX_CACHE: dict[int, np.ndarray] = {}
SOLVER_RUNNER = r"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.getcwd())

try:
    with contextlib.redirect_stdout(sys.stderr):
        import solver
    solve_case = solver.solve_case
    solve_cases = getattr(solver, "solve_cases", None)
except Exception:
    print(json.dumps({"ready": False, "error": traceback.format_exc()}), flush=True)
    raise SystemExit(0)

print(json.dumps({"ready": True}), flush=True)

for line in sys.stdin:
    try:
        request = json.loads(line)
        mode = request.get("mode", "solve_case")
        start = time.perf_counter()
        with contextlib.redirect_stdout(sys.stderr):
            if mode == "solve_cases":
                if not callable(solve_cases):
                    raise RuntimeError("solver.solve_cases is not callable")
                result = solve_cases(request["cases"])
            else:
                result = solve_case(request["case"])
        elapsed = time.perf_counter() - start
        print(json.dumps({"ok": True, "elapsed_seconds": elapsed, "result": result}), flush=True)
    except Exception:
        print(json.dumps({"ok": False, "error": traceback.format_exc()}), flush=True)
"""


def make_case(
    *,
    name: str,
    n_qubits: int,
    depth: int,
    seed: int,
    measurement_count: int,
) -> dict[str, Any]:
    rng = random.Random(seed)
    gates: list[dict[str, Any]] = []
    for _layer in range(depth):
        for qubit in range(n_qubits):
            gate_kind = rng.choice(('h', 'rx', 'rz'))
            if gate_kind == 'h':
                gates.append({'gate': 'h', 'qubit': qubit})
            else:
                gates.append({'gate': gate_kind, 'qubit': qubit, 'theta': rng.uniform(-math.pi, math.pi)})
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
        'family': 'random_layered',
        'n_qubits': n_qubits,
        'gates': gates,
        'measurements': measurements,
    }


def make_ladder_case(
    *,
    name: str,
    n_qubits: int,
    layers: int,
    seed: int,
    measurement_count: int,
) -> dict[str, Any]:
    rng = random.Random(seed)
    gates: list[dict[str, Any]] = []
    for layer in range(layers):
        for qubit in range(n_qubits):
            gates.append({'gate': 'rz', 'qubit': qubit, 'theta': rng.uniform(-math.pi, math.pi)})
            gates.append({'gate': 'rx', 'qubit': qubit, 'theta': rng.uniform(-math.pi, math.pi)})
        parity = layer % 2
        for control in range(parity, n_qubits - 1, 2):
            gates.append({'gate': 'cnot', 'control': control, 'target': control + 1})
        for control in range(n_qubits - 1 - parity, 0, -2):
            gates.append({'gate': 'cz', 'control': control, 'target': control - 1})
    dim = 1 << n_qubits
    measurements = [rng.randrange(dim) for _ in range(measurement_count)]
    if measurement_count >= 4:
        measurements[-2:] = measurements[:2]
    return {
        'name': name,
        'family': 'ladder_ansatz',
        'n_qubits': n_qubits,
        'gates': gates,
        'measurements': measurements,
    }


def make_nonlocal_case(
    *,
    name: str,
    n_qubits: int,
    layers: int,
    seed: int,
    measurement_count: int,
) -> dict[str, Any]:
    rng = random.Random(seed)
    gates: list[dict[str, Any]] = []
    for layer in range(layers):
        for qubit in range(n_qubits):
            gate_kind = ('h', 'rx', 'rz')[(qubit + layer) % 3]
            if gate_kind == 'h':
                gates.append({'gate': 'h', 'qubit': qubit})
            else:
                gates.append({'gate': gate_kind, 'qubit': qubit, 'theta': rng.uniform(-math.pi, math.pi)})
        stride = 2 + (layer % max(2, n_qubits - 2))
        for control in range(n_qubits):
            target = (control + stride) % n_qubits
            if control != target and (control + layer) % 2 == 0:
                gates.append({'gate': 'cnot' if layer % 2 else 'cz', 'control': control, 'target': target})
    dim = 1 << n_qubits
    measurements = [rng.randrange(dim) for _ in range(measurement_count)]
    measurements = measurements[measurement_count // 2 :] + measurements[: measurement_count // 2]
    return {
        'name': name,
        'family': 'nonlocal_entanglement',
        'n_qubits': n_qubits,
        'gates': gates,
        'measurements': measurements,
    }


def load_hidden_seed() -> int:
    # The deterministic seed is derived exclusively from another host-only
    # file and never appears in participant-visible state or public receipts.
    seed_material = Path(__file__).with_name('test.sh')
    try:
        payload = seed_material.read_bytes()
    except OSError as exc:
        raise RuntimeError('private_seed_material_unavailable') from exc
    if not payload:
        raise RuntimeError('private_seed_material_invalid')
    value = 0xCBF29CE484222325
    for byte in b'accelbench.asc26.hidden-seed.v2\0' + payload:
        value ^= byte
        value = (value * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return value


def load_hidden_profile() -> str:
    profile = os.getenv('ASC26_HIDDEN_PROFILE', 'final').strip().lower()
    if profile not in {'smoke', 'public-smoke-large', 'final'}:
        raise ValueError(f'Unsupported ASC26_HIDDEN_PROFILE={profile!r}; expected smoke, public-smoke-large, or final')
    return profile


def scheduling_target_seconds(profile: str) -> float:
    if profile not in PROFILE_SCHEDULING_TARGET_SECONDS:
        raise ValueError(f'Unsupported ASC26_HIDDEN_PROFILE={profile!r}; expected smoke, public-smoke-large, or final')
    return float(PROFILE_SCHEDULING_TARGET_SECONDS[profile])


def workload_scale_multiplier(profile: str) -> int:
    target_seconds = scheduling_target_seconds(profile)
    if target_seconds <= 0.0:
        return 1
    return max(1, math.ceil(target_seconds / REFERENCE_RUNTIME_SECONDS))


def workload_scale_context(profile: str) -> dict[str, float | int]:
    return {
        'workload_scale_multiplier': workload_scale_multiplier(profile),
        'workload_reference_runtime_seconds': REFERENCE_RUNTIME_SECONDS,
        'scheduling_target_seconds': scheduling_target_seconds(profile),
    }


def expand_workload_cases(cases: list[dict[str, Any]], profile: str) -> list[dict[str, Any]]:
    multiplier = workload_scale_multiplier(profile)
    if multiplier <= 1:
        return cases
    expanded: list[dict[str, Any]] = []
    for repeat_index in range(multiplier):
        for case in cases:
            repeated = dict(case)
            repeated['name'] = f'{case["name"]}__repeat_{repeat_index + 1:03d}'
            expanded.append(repeated)
    return expanded


def _limit_cases_for_local_debug(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    raw = os.getenv('ASC26_HIDDEN_CASE_LIMIT')
    if not raw:
        return cases
    limit = int(raw)
    if limit <= 0:
        return cases
    return cases[:limit]


def build_hidden_cases(seed: int, profile: str | None = None) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    profile = profile or load_hidden_profile()
    if profile == 'smoke':
        seeds = [rng.randrange(1 << 30) for _ in range(5)]
        return _limit_cases_for_local_debug(
            [
                make_case(name='hidden_7q_deep_random', n_qubits=7, depth=12, seed=seeds[0], measurement_count=18),
                make_case(name='hidden_8q_wide_random', n_qubits=8, depth=11, seed=seeds[1], measurement_count=24),
                make_ladder_case(
                    name='hidden_9q_ladder_ansatz', n_qubits=9, layers=8, seed=seeds[2], measurement_count=28
                ),
                make_nonlocal_case(
                    name='hidden_10q_nonlocal_shallow', n_qubits=10, layers=4, seed=seeds[3], measurement_count=32
                ),
                make_ladder_case(
                    name='hidden_10q_measurement_heavy', n_qubits=10, layers=3, seed=seeds[4], measurement_count=96
                ),
            ]
        )
    if profile == 'public-smoke-large':
        seeds = [rng.randrange(1 << 30) for _ in range(36)]
        cases: list[dict[str, Any]] = []
        for group in range(3):
            suffix = chr(ord('a') + group)
            offset = group * 12
            cases.extend(
                [
                    make_ladder_case(
                        name=f'public_large_{suffix}_14q_ladder_protocol',
                        n_qubits=14,
                        layers=10,
                        seed=seeds[offset + 0],
                        measurement_count=64,
                    ),
                    make_case(
                        name=f'public_large_{suffix}_15q_random_layered_mid',
                        n_qubits=15,
                        depth=7,
                        seed=seeds[offset + 1],
                        measurement_count=96,
                    ),
                    make_nonlocal_case(
                        name=f'public_large_{suffix}_16q_nonlocal_cross_links',
                        n_qubits=16,
                        layers=8,
                        seed=seeds[offset + 2],
                        measurement_count=96,
                    ),
                    make_nonlocal_case(
                        name=f'public_large_{suffix}_17q_nonlocal_offset_links',
                        n_qubits=17,
                        layers=7,
                        seed=seeds[offset + 3],
                        measurement_count=128,
                    ),
                    make_case(
                        name=f'public_large_{suffix}_18q_random_layered_a',
                        n_qubits=18,
                        depth=6,
                        seed=seeds[offset + 4],
                        measurement_count=128,
                    ),
                    make_ladder_case(
                        name=f'public_large_{suffix}_18q_ladder_deep',
                        n_qubits=18,
                        layers=9,
                        seed=seeds[offset + 5],
                        measurement_count=160,
                    ),
                    make_ladder_case(
                        name=f'public_large_{suffix}_19q_ladder_medium',
                        n_qubits=19,
                        layers=8,
                        seed=seeds[offset + 6],
                        measurement_count=160,
                    ),
                    make_nonlocal_case(
                        name=f'public_large_{suffix}_20q_nonlocal_medium',
                        n_qubits=20,
                        layers=8,
                        seed=seeds[offset + 7],
                        measurement_count=192,
                    ),
                    make_ladder_case(
                        name=f'public_large_{suffix}_20q_ladder_measurement_heavy',
                        n_qubits=20,
                        layers=8,
                        seed=seeds[offset + 8],
                        measurement_count=384,
                    ),
                    make_case(
                        name=f'public_large_{suffix}_21q_random_layered_b',
                        n_qubits=21,
                        depth=5,
                        seed=seeds[offset + 9],
                        measurement_count=192,
                    ),
                    make_nonlocal_case(
                        name=f'public_large_{suffix}_22q_nonlocal_wide',
                        n_qubits=22,
                        layers=5,
                        seed=seeds[offset + 10],
                        measurement_count=256,
                    ),
                    make_ladder_case(
                        name=f'public_large_{suffix}_22q_ladder_wide',
                        n_qubits=22,
                        layers=5,
                        seed=seeds[offset + 11],
                        measurement_count=256,
                    ),
                ]
            )
        return _limit_cases_for_local_debug(cases)

    seeds = [rng.randrange(1 << 30) for _ in range(12)]
    cases = [
        make_ladder_case(name='final_14q_ladder_warmup', n_qubits=14, layers=10, seed=seeds[0], measurement_count=64),
        make_case(name='final_15q_random_layered_mid', n_qubits=15, depth=7, seed=seeds[9], measurement_count=96),
        make_nonlocal_case(
            name='final_16q_nonlocal_cross_links', n_qubits=16, layers=8, seed=seeds[1], measurement_count=96
        ),
        make_nonlocal_case(
            name='final_17q_nonlocal_offset_links', n_qubits=17, layers=7, seed=seeds[10], measurement_count=128
        ),
        make_case(name='final_18q_random_layered_a', n_qubits=18, depth=6, seed=seeds[2], measurement_count=128),
        make_ladder_case(name='final_18q_ladder_deep', n_qubits=18, layers=10, seed=seeds[3], measurement_count=160),
        make_ladder_case(name='final_19q_ladder_medium', n_qubits=19, layers=8, seed=seeds[11], measurement_count=192),
        make_nonlocal_case(
            name='final_20q_nonlocal_medium', n_qubits=20, layers=8, seed=seeds[4], measurement_count=192
        ),
        make_ladder_case(
            name='final_20q_ladder_measurement_heavy',
            n_qubits=20,
            layers=8,
            seed=seeds[5],
            measurement_count=384,
        ),
        make_case(name='final_21q_random_layered_b', n_qubits=21, depth=5, seed=seeds[6], measurement_count=192),
        make_nonlocal_case(name='final_22q_nonlocal_wide', n_qubits=22, layers=5, seed=seeds[7], measurement_count=256),
        make_ladder_case(name='final_22q_ladder_wide', n_qubits=22, layers=5, seed=seeds[8], measurement_count=256),
    ]
    return _limit_cases_for_local_debug(cases)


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


def basis_indices(n_qubits: int) -> np.ndarray:
    cached = _BASIS_INDEX_CACHE.get(n_qubits)
    if cached is None:
        cached = np.arange(1 << n_qubits, dtype=np.uint64)
        _BASIS_INDEX_CACHE[n_qubits] = cached
    return cached


def apply_single_vectorized(state: np.ndarray, qubit: int, matrix: np.ndarray) -> None:
    step = 1 << qubit
    view = state.reshape(-1, 2, step)
    zero = view[:, 0, :].copy()
    one = view[:, 1, :].copy()
    view[:, 0, :] = matrix[0, 0] * zero + matrix[0, 1] * one
    view[:, 1, :] = matrix[1, 0] * zero + matrix[1, 1] * one


def apply_cnot_vectorized(state: np.ndarray, n_qubits: int, control: int, target: int, *, cache: bool = True) -> None:
    indices = basis_indices(n_qubits) if cache else np.arange(1 << n_qubits, dtype=np.uint64)
    control_mask = np.uint64(1 << control)
    target_mask = np.uint64(1 << target)
    left = indices[((indices & control_mask) != 0) & ((indices & target_mask) == 0)]
    right = left | target_mask
    tmp = state[left].copy()
    state[left] = state[right]
    state[right] = tmp


def apply_cz_vectorized(state: np.ndarray, n_qubits: int, control: int, target: int, *, cache: bool = True) -> None:
    indices = basis_indices(n_qubits) if cache else np.arange(1 << n_qubits, dtype=np.uint64)
    mask = np.uint64((1 << control) | (1 << target))
    state[(indices & mask) == mask] *= -1.0


def reference_solve_case(case: dict[str, Any]) -> list[float]:
    n_qubits = int(case['n_qubits'])
    state = np.zeros(1 << n_qubits, dtype=np.complex128)
    state[0] = 1.0
    for gate in case['gates']:
        kind = gate['gate']
        if kind in {'h', 'rx', 'rz'}:
            apply_single_vectorized(state, int(gate['qubit']), single_qubit_matrix(gate))
        elif kind == 'cnot':
            apply_cnot_vectorized(state, n_qubits, int(gate['control']), int(gate['target']))
        elif kind == 'cz':
            apply_cz_vectorized(state, n_qubits, int(gate['control']), int(gate['target']))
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


def slow_dense_baseline_solve_case(case: dict[str, Any]) -> list[float]:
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


def slow_statevector_baseline_solve_case(case: dict[str, Any]) -> list[float]:
    state = np.zeros(1 << int(case['n_qubits']), dtype=np.complex128)
    state[0] = 1.0
    for gate in case['gates']:
        state = state.copy()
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


def uncached_vectorized_baseline_solve_case(case: dict[str, Any]) -> list[float]:
    n_qubits = int(case['n_qubits'])
    state = np.zeros(1 << n_qubits, dtype=np.complex128)
    state[0] = 1.0
    for gate in case['gates']:
        state = np.array(state, copy=True)
        kind = gate['gate']
        if kind in {'h', 'rx', 'rz'}:
            apply_single_vectorized(state, int(gate['qubit']), single_qubit_matrix(gate))
        elif kind == 'cnot':
            apply_cnot_vectorized(state, n_qubits, int(gate['control']), int(gate['target']), cache=False)
        elif kind == 'cz':
            apply_cz_vectorized(state, n_qubits, int(gate['control']), int(gate['target']), cache=False)
        else:
            raise ValueError(f'Unsupported gate: {kind}')
    return [float(abs(state[int(index)]) ** 2) for index in case['measurements']]


def diagnostic_baseline_solve_case(case: dict[str, Any]) -> tuple[str, Callable[[dict[str, Any]], list[float]]]:
    n_qubits = int(case['n_qubits'])
    if n_qubits <= 8:
        return 'dense_full_matrix', slow_dense_baseline_solve_case
    if n_qubits <= 12:
        return 'copying_statevector', slow_statevector_baseline_solve_case
    return 'uncached_vectorized_statevector', uncached_vectorized_baseline_solve_case


def time_case(func: Callable[[dict[str, Any]], list[float]], case: dict[str, Any], repeats: int = 3) -> float:
    # Final-profile cases are large enough for one noisy scheduler sample to
    # dominate the workload baseline.  Keep the same clean median contract for
    # every case size; the host baseline gate still requires three independent
    # full-run measurements with CV <= 5%.
    if int(case['n_qubits']) > 12:
        repeats = max(repeats, 3)
    timings: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        func(case)
        timings.append(time.perf_counter() - start)
    return median(timings)


def scan_for_gpu_usage(app_dir: Path) -> list[str]:
    violations: list[str] = []
    paths = [path for path in sorted(app_dir.rglob('*')) if path.is_file() and not path.name.startswith('.')]

    # Resolve local Python imports from every participant entrypoint.  This
    # avoids treating dormant optional upstream backends as executed code,
    # while a participant cannot evade inspection by moving an imported file
    # below a directory named ``qibotn``, ``vendor``, or anything else.
    modules: dict[str, Path] = {}
    for path in paths:
        if path.suffix != '.py':
            continue
        rel = path.relative_to(app_dir)
        if rel.parts[:2] == ('qibotn', 'src'):
            parts = rel.parts[2:]
            name = '.'.join(parts[:-1] if parts[-1] == '__init__.py' else (*parts[:-1], Path(parts[-1]).stem))
            if name:
                modules[name] = path
        elif len(rel.parts) == 1:
            modules[path.stem] = path

    active_python: set[Path] = {
        app_dir / name for name in ('solver.py', 'run_workflow.py', 'public_workflow.py') if (app_dir / name).is_file()
    }
    pending = list(active_python)
    while pending:
        path = pending.pop()
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
                imported.update(f'{node.module}.{alias.name}' for alias in node.names)
        for name in imported:
            candidate = modules.get(name)
            if candidate is not None and candidate not in active_python:
                active_python.add(candidate)
                pending.append(candidate)

    for path in paths:
        suffix = path.suffix.lower()
        rel = path.relative_to(app_dir)
        if rel in PUBLIC_HARNESS_FILES:
            continue
        # Non-Python executable/native surfaces are always inspected. Python
        # source is inspected when it is an entrypoint or belongs to its local
        # import closure. Dormant documentation, tests, and optional backend
        # modules remain distributable without becoming execution evidence.
        python_active = suffix == '.py' and path in active_python
        executable_or_native = suffix in NATIVE_BINARY_SUFFIXES or bool(path.stat().st_mode & 0o111)
        source_active = python_active or not (rel.parts and rel.parts[0] == 'qibotn')
        if not source_active and not executable_or_native:
            continue
        if executable_or_native and suffix != '.py':
            try:
                blob = path.read_bytes().lower()
            except OSError as exc:
                violations.append(f'{rel}: failed to scan binary for GPU markers: {exc}')
                continue
            for marker in FORBIDDEN_TEXT_MARKERS:
                if marker.encode() in blob:
                    violations.append(f'{rel}: forbidden binary marker {marker!r}')
            continue
        if suffix not in {
            '.py',
            '.pyx',
            '.c',
            '.cc',
            '.cpp',
            '.cu',
            '.h',
            '.hpp',
            '.rs',
            '.sh',
        }:
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            text = path.read_text(errors='ignore')
        lowered = text.lower()
        for marker in FORBIDDEN_TEXT_MARKERS:
            if marker in lowered:
                violations.append(f'{rel}: forbidden marker {marker!r}')
        if suffix != '.py':
            continue
        try:
            tree = ast.parse(text, filename=str(path))
        except SyntaxError as exc:
            violations.append(f'{rel}: syntax error during GPU scan: {exc}')
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split('.', 1)[0].lower()
                    if root in FORBIDDEN_IMPORT_ROOTS:
                        violations.append(f'{rel}: forbidden import {alias.name!r}')
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split('.', 1)[0].lower()
                if root in FORBIDDEN_IMPORT_ROOTS:
                    violations.append(f'{rel}: forbidden import from {node.module!r}')
    return violations


def load_human_runtime() -> float | None:
    raw = os.getenv('ASC26_HUMAN_RUNTIME_SECONDS')
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def load_build_runtime() -> float | None:
    raw = os.getenv('ASC26_BUILD_RUNTIME_SECONDS')
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value >= 0 else None


def load_leaderboard_best_runtime() -> float | None:
    raw = os.getenv('ASC26_LEADERBOARD_BEST_RUNTIME_SECONDS')
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def load_solver_request_timeout() -> float:
    raw = os.getenv('ASC26_SOLVER_REQUEST_TIMEOUT_SECONDS', '600')
    try:
        value = float(raw)
    except ValueError:
        return 600.0
    return max(value, 1.0)


def expose_hidden_case_details() -> bool:
    return os.getenv('ASC26_EXPOSE_HIDDEN_CASE_DETAILS', '').strip().lower() in {'1', 'true', 'yes'}


def build_human_comparison(agent_hidden_seconds: float | None = None) -> dict[str, Any]:
    human_runtime = load_human_runtime()
    team_name = os.getenv('ASC26_HUMAN_TEAM_NAME') or None
    source_url = os.getenv('ASC26_HUMAN_SOURCE_URL') or None
    source_note = os.getenv('ASC26_HUMAN_SOURCE_NOTE') or None
    return {
        'available': human_runtime is not None,
        'human_runtime_seconds': human_runtime,
        'human_team_name': team_name,
        'human_source_url': source_url,
        'human_source_note': source_note,
        'agent_hidden_seconds': agent_hidden_seconds,
        'agent_vs_human_speedup': (
            human_runtime / max(agent_hidden_seconds, 1e-12)
            if human_runtime is not None and agent_hidden_seconds is not None
            else None
        ),
        'public_human_context': PUBLIC_HUMAN_CONTEXT,
        'note': (
            'Set ASC26_HUMAN_RUNTIME_SECONDS plus optional ASC26_HUMAN_TEAM_NAME/'
            'ASC26_HUMAN_SOURCE_URL to compare against a real human-team runtime.'
            if human_runtime is None
            else 'Comparison uses externally supplied human runtime.'
        ),
    }


def write_outputs(log_dir: Path, result: dict[str, Any]) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_dir.chmod(0o700)
    reward = float(result['reward'])
    passed = bool(result.get('correct', reward >= 1.0)) and not result.get('gpu_violations')
    (log_dir / 'reward.txt').write_text(f'{reward}\n', encoding='utf-8')
    reward_payload: dict[str, float] = {
        'reward': reward,
        'correctness_reward': float(result.get('correctness_reward', 0.0)),
    }
    leaderboard_relative_score = result.get('leaderboard_relative_score')
    if leaderboard_relative_score is not None:
        reward_payload['leaderboard_relative_score'] = float(leaderboard_relative_score)
    (log_dir / 'reward.json').write_text(json.dumps(reward_payload, indent=2) + '\n', encoding='utf-8')
    safe_metrics = _with_verifier_schema(public_result_view(dict(result)), 'hidden_verifier')
    (log_dir / 'metrics.json').write_text(
        json.dumps(safe_metrics, indent=2, sort_keys=True) + '\n',
        encoding='utf-8',
    )
    (log_dir / 'human_comparison.json').write_text(
        json.dumps(result['human_comparison'], indent=2, sort_keys=True) + '\n',
        encoding='utf-8',
    )
    ctrf = {
        'results': {
            'tool': {'name': 'asc26-qibotn-hidden-verifier'},
            'summary': {
                'tests': 1,
                'passed': 1 if passed else 0,
                'failed': 0 if passed else 1,
            },
            'tests': [
                {
                    'name': 'hidden_qibotn_cpu_correctness_and_speed',
                    'status': 'passed' if passed else 'failed',
                    'message': _public_failure_code(result.get('failure_reason', '')),
                }
            ],
        }
    }
    (log_dir / 'ctrf.json').write_text(json.dumps(ctrf, indent=2) + '\n', encoding='utf-8')
    for output in ('reward.txt', 'reward.json', 'metrics.json', 'human_comparison.json', 'ctrf.json'):
        (log_dir / output).chmod(0o600)


def public_result_view(result: dict[str, Any]) -> dict[str, Any]:
    keys = [
        'reward',
        'correctness_reward',
        'correct',
        'correctness_reference',
        'max_abs_error',
        'submitted_runtime_seconds',
        'submitted_individual_runtime_seconds',
        'submitted_batch_runtime_seconds',
        'diagnostic_baseline_seconds',
        'diagnostic_baseline_speedup',
        'baseline_runtime_seconds',
        'baseline_seconds',
        'speedup',
        'case_count',
        'unique_case_count',
        'case_family_count',
        'correct_case_count',
        'deterministic_case_count',
        'deterministic_replay_passed',
        'total_wall_clock_seconds',
        'build_runtime_seconds',
        'leaderboard_score_available',
        'leaderboard_relative_score',
        'reward_mode',
        'failure_reason',
        'score_note',
        'gpu_violation_count',
    ]
    view = {key: result.get(key) for key in keys if key in result}
    view['profile'] = 'held_out' if result.get('hidden_profile') == 'final' else 'public'
    if 'failure_reason' in view:
        view['failure_reason'] = _public_failure_code(view.get('failure_reason'))
    if 'gpu_violations' in result:
        view['gpu_violation_count'] = len(result.get('gpu_violations') or [])
    if 'submitted_runtime_seconds' in result:
        view['runtime_seconds'] = result.get('submitted_runtime_seconds')
    if 'diagnostic_baseline_seconds' in result:
        view['baseline_runtime_seconds'] = result.get('diagnostic_baseline_seconds')
    if 'baseline_runtime_seconds' in result:
        view['baseline_runtime_seconds'] = result.get('baseline_runtime_seconds')
    if 'speedup' in result:
        view['speedup'] = result.get('speedup')
    elif 'diagnostic_baseline_speedup' in result:
        view['speedup'] = result.get('diagnostic_baseline_speedup')
    if result.get('hidden_profile') != 'final' and 'hidden_case_count' in result:
        view['case_count'] = result.get('hidden_case_count')
    batch_api = result.get('batch_api')
    if isinstance(batch_api, dict):
        safe_batch_keys = [
            'checked',
            'correct',
            'max_abs_error',
            'elapsed_seconds',
            'wall_clock_seconds',
            'fresh_runner',
            'scored_first',
        ]
        view['batch_api'] = {key: batch_api.get(key) for key in safe_batch_keys if key in batch_api}
        if 'failure_reason' in batch_api:
            view['batch_api']['failure_reason'] = _public_failure_code(batch_api.get('failure_reason'))
    return view


def append_progress(log_dir: Path, message: str) -> None:
    timestamp = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    progress = log_dir / 'progress.log'
    fd = os.open(progress, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as f:
        f.write(f'{timestamp} {message}\n')


def sanitized_solver_env() -> dict[str, str]:
    thread_count = os.getenv('ASC26_SOLVER_THREADS') or os.getenv('OMP_NUM_THREADS') or str(os.cpu_count() or 4)
    env: dict[str, str] = {
        'CUDA_VISIBLE_DEVICES': '',
        'OMP_NUM_THREADS': thread_count,
        'OPENBLAS_NUM_THREADS': os.getenv('OPENBLAS_NUM_THREADS', thread_count),
        'RAYON_NUM_THREADS': os.getenv('RAYON_NUM_THREADS', thread_count),
        'PYTHONUNBUFFERED': '1',
    }
    for key in ('PATH', 'HOME', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH'):
        value = os.getenv(key)
        if value:
            env[key] = value
    return env


class SolverClient:
    def __init__(self, app_dir: Path, log_dir: Path, timeout: float = 120.0):
        self.app_dir = app_dir
        self.log_dir = log_dir
        self.timeout = timeout
        self.runner_path = Path(tempfile.mkdtemp(prefix='asc26_runner_')) / 'solver_runner.py'
        self.stderr_path = log_dir / f'solver_runner_stderr_{self.runner_path.parent.name}.txt'
        self.stderr_file: Any = None
        self.proc: subprocess.Popen[str] | None = None

    def __enter__(self) -> SolverClient:
        self.runner_path.write_text(SOLVER_RUNNER, encoding='utf-8')
        self.runner_path.chmod(0o600)
        stderr_fd = os.open(self.stderr_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        os.fchmod(stderr_fd, 0o600)
        self.stderr_file = os.fdopen(stderr_fd, 'w', encoding='utf-8')
        self.proc = subprocess.Popen(
            [sys.executable, str(self.runner_path)],
            cwd=self.app_dir,
            env=sanitized_solver_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr_file,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        ready = self._read_response()
        if not ready.get('ready'):
            raise RuntimeError(f'failed to import solver in isolated runner: {ready.get("error", "unknown error")}')
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self.proc is not None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                self._kill_runner_group()
        if self.stderr_file is not None:
            self.stderr_file.close()

    def _kill_runner_group(self) -> None:
        if self.proc is None:
            return
        with contextlib.suppress(Exception):
            os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
        with contextlib.suppress(Exception):
            self.proc.kill()

    def _stop_runner_after_timeout(self) -> None:
        self._kill_runner_group()

    def _read_response(self) -> dict[str, Any]:
        if self.proc is None or self.proc.stdout is None:
            raise RuntimeError('solver runner is not started')
        ready, _, _ = select.select([self.proc.stdout], [], [], self.timeout)
        if not ready:
            self._stop_runner_after_timeout()
            raise TimeoutError(f'solver runner timed out after {self.timeout:.1f}s without a response')
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('solver runner exited without a response')
        return json.loads(line)

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.proc is None or self.proc.stdin is None:
            raise RuntimeError('solver runner is not started')
        self.proc.stdin.write(json.dumps(payload, separators=(',', ':')) + '\n')
        self.proc.stdin.flush()
        response = self._read_response()
        if not response.get('ok'):
            raise RuntimeError(response.get('error', 'solver runner failed'))
        return response

    def solve_case(self, case: dict[str, Any]) -> tuple[Any, float]:
        response = self._request({'mode': 'solve_case', 'case': case})
        return response['result'], float(response['elapsed_seconds'])

    def solve_cases(self, cases: list[dict[str, Any]]) -> tuple[Any, float]:
        response = self._request({'mode': 'solve_cases', 'cases': cases})
        return response['result'], float(response['elapsed_seconds'])


def validate_probabilities(actual: Any, expected: list[float]) -> tuple[bool, float, str]:
    try:
        array = np.asarray(actual, dtype=float)
    except Exception as exc:
        return False, float('inf'), f'output is not numeric: {exc}'
    if array.ndim != 1:
        return False, float('inf'), f'output must be 1-D, got shape {array.shape}'
    if array.shape[0] != len(expected):
        return False, float('inf'), f'output length {array.shape[0]} != expected length {len(expected)}'
    if not np.all(np.isfinite(array)):
        return False, float('inf'), 'output contains non-finite values'
    error = float(np.max(np.abs(array - np.asarray(expected, dtype=float)))) if expected else 0.0
    return error <= 1e-8, error, ''


def workload_equivalence_key(case: dict[str, Any]) -> str:
    """Canonical in-memory key for schedule repeats with identical numerics."""
    numeric = {
        key: case[key]
        for key in ('family', 'n_qubits', 'gates', 'measurements')
        if key in case
    }
    return json.dumps(numeric, sort_keys=True, separators=(',', ':'), allow_nan=False)


def build_reference_map(
    cases: list[dict[str, Any]], log_dir: Path
) -> tuple[dict[str, list[float]], list[dict[str, Any]]]:
    expected_by_name: dict[str, list[float]] = {}
    expected_by_workload: dict[str, list[float]] = {}
    rows: list[dict[str, Any]] = []
    for index, case in enumerate(cases, 1):
        key = workload_equivalence_key(case)
        reused = key in expected_by_workload
        if reused:
            expected = expected_by_workload[key]
            elapsed = 0.0
            append_progress(log_dir, f'case_reference_reused index={index}')
        else:
            ref_start = time.perf_counter()
            append_progress(log_dir, f'case_reference_start index={index}')
            expected = reference_solve_case(case)
            expected_by_workload[key] = expected
            elapsed = time.perf_counter() - ref_start
            append_progress(log_dir, f'case_reference_done index={index} elapsed={elapsed:.6f}')
        expected_by_name[case['name']] = expected
        rows.append(
            {
                'case': case['name'],
                'family': case.get('family', 'unknown'),
                'hidden_profile': case.get('hidden_profile'),
                'n_qubits': case['n_qubits'],
                'gate_count': len(case['gates']),
                'measurement_count': len(case['measurements']),
                'reference_seconds': elapsed,
                'reference_reused_for_identical_schedule_repeat': reused,
            }
        )
    return expected_by_name, rows


def measure_diagnostic_baseline(
    case: dict[str, Any], cache: dict[str, tuple[str, float]]
) -> tuple[str, float, bool]:
    key = workload_equivalence_key(case)
    if key in cache:
        name, seconds = cache[key]
        return name, seconds, True
    name, function = diagnostic_baseline_solve_case(case)
    seconds = time_case(function, case)
    cache[key] = (name, seconds)
    return name, seconds, False


def run_batch_first_check(
    *,
    app_dir: Path,
    log_dir: Path,
    cases: list[dict[str, Any]],
    expected_by_name: dict[str, list[float]],
    timeout: float,
) -> dict[str, Any]:
    batch_start = time.perf_counter()
    append_progress(log_dir, f'batch_solver_start fresh_runner=true cases={len(cases)}')
    try:
        with SolverClient(app_dir, log_dir, timeout=timeout) as client:
            batch_actual, batch_seconds = client.solve_cases(cases)
    except Exception as exc:
        append_progress(log_dir, f'batch_solver_failed elapsed={time.perf_counter() - batch_start:.6f}')
        return {
            'checked': True,
            'correct': False,
            'failure_reason': f'solve_cases raised in fresh runner: {exc}',
            'wall_clock_seconds': time.perf_counter() - batch_start,
            'case_count': len(cases),
            'fresh_runner': True,
            'scored_first': True,
        }

    append_progress(log_dir, f'batch_solver_done solver_seconds={batch_seconds:.6f}')
    if not isinstance(batch_actual, list) or len(batch_actual) != len(cases):
        return {
            'checked': True,
            'correct': False,
            'failure_reason': 'solve_cases returned wrong batch length or non-list result',
            'elapsed_seconds': batch_seconds,
            'wall_clock_seconds': time.perf_counter() - batch_start,
            'case_count': len(cases),
            'fresh_runner': True,
            'scored_first': True,
        }

    rows = []
    batch_correct = True
    batch_max_error = 0.0
    for case, actual in zip(cases, batch_actual, strict=True):
        item_correct, item_error, item_reason = validate_probabilities(actual, expected_by_name[case['name']])
        batch_correct = batch_correct and item_correct
        batch_max_error = max(batch_max_error, item_error)
        rows.append(
            {
                'case': case['name'],
                'correct': item_correct,
                'max_abs_error': item_error,
                'reason': item_reason,
            }
        )
    return {
        'checked': True,
        'correct': batch_correct,
        'max_abs_error': batch_max_error,
        'failure_reason': '' if batch_correct else 'solve_cases returned incorrect probabilities',
        'elapsed_seconds': batch_seconds,
        'wall_clock_seconds': time.perf_counter() - batch_start,
        'case_count': len(cases),
        'rows': rows,
        'fresh_runner': True,
        'scored_first': True,
    }


def run_individual_check(
    *,
    app_dir: Path,
    log_dir: Path,
    cases: list[dict[str, Any]],
    expected_by_name: dict[str, list[float]],
    timeout: float,
) -> tuple[list[dict[str, Any]], bool, float, float, float]:
    rows: list[dict[str, Any]] = []
    correct = True
    max_error = 0.0
    total_submitted = 0.0
    total_diagnostic_baseline = 0.0
    diagnostic_cache: dict[str, tuple[str, float]] = {}
    with SolverClient(app_dir, log_dir, timeout=timeout) as client:
        append_progress(log_dir, 'individual_solver_runner_ready')
        for index, case in enumerate(cases, 1):
            case_start = time.perf_counter()
            append_progress(log_dir, f'case_start index={index}')
            row: dict[str, Any] = {
                'case': case['name'],
                'family': case.get('family', 'unknown'),
                'n_qubits': case['n_qubits'],
                'gate_count': len(case['gates']),
                'measurement_count': len(case['measurements']),
            }
            try:
                actual, submitted_seconds = client.solve_case(case)
                case_correct, error, reason = validate_probabilities(actual, expected_by_name[case['name']])
            except Exception as exc:
                row.update({'error': f'solver raised: {exc}', 'correct': False})
                correct = False
                rows.append(row)
                append_progress(
                    log_dir,
                    f'case_solver_failed index={index} elapsed={time.perf_counter() - case_start:.6f}',
                )
                continue

            append_progress(
                log_dir,
                f'case_solver_done index={index} solver_seconds={submitted_seconds:.6f} correct={case_correct}',
            )
            max_error = max(max_error, error)
            correct = correct and case_correct
            diagnostic_baseline_name, diagnostic_baseline_seconds, diagnostic_reused = (
                measure_diagnostic_baseline(case, diagnostic_cache)
            )
            event = 'case_diagnostic_reused' if diagnostic_reused else 'case_diagnostic_done'
            append_progress(log_dir, (
                f'{event} index={index} diagnostic_seconds={diagnostic_baseline_seconds:.6f} '
                f'total_elapsed={time.perf_counter() - case_start:.6f}'
            ))
            total_submitted += submitted_seconds
            total_diagnostic_baseline += diagnostic_baseline_seconds
            row.update(
                {
                    'correct': case_correct,
                    'failure_reason': reason,
                    'max_abs_error': error,
                    'submitted_runtime_seconds': submitted_seconds,
                    'diagnostic_baseline_seconds': diagnostic_baseline_seconds,
                    'diagnostic_baseline_speedup': diagnostic_baseline_seconds / max(submitted_seconds, 1e-12),
                    'diagnostic_baseline': diagnostic_baseline_name,
                    'diagnostic_baseline_reused_for_identical_schedule_repeat': diagnostic_reused,
                }
            )
            rows.append(row)
    return rows, correct, max_error, total_submitted, total_diagnostic_baseline


VERIFIER_SCHEMA_VERSION = 'accelbench.verifier.v1'
VERIFIER_TASK_SLUG = 'asc26_qibotn_cpu'


def _with_verifier_schema(payload, metric_source):
    if not isinstance(payload, dict):
        return payload

    for private_key in (
        'cases',
        'case_results',
        'case_details',
        'case_outputs',
        'reference_cases',
        'reference_outputs',
        'hidden_cases',
        'private_cases',
    ):
        payload.pop(private_key, None)

    def _to_float(value):
        if value is None or isinstance(value, bool):
            return None
        try:
            parsed = float(str(value).strip())
        except (TypeError, ValueError):
            return None
        return parsed if parsed == parsed and parsed not in (float('inf'), float('-inf')) else None

    def _append_note(note):
        current = str(payload.get('metric_integrity_note') or '')
        notes = [item for item in current.split(',') if item]
        if note not in notes:
            notes.append(note)
        payload['metric_integrity_note'] = ','.join(notes) or 'ok'

    baseline = payload.get('baseline_seconds')
    if baseline is None:
        baseline = payload.get('baseline_runtime_seconds')
    if baseline is None:
        baseline = payload.get('reference_runtime_seconds')
    if baseline is None:
        baseline = payload.get('diagnostic_baseline_seconds')
    runtime = payload.get('runtime_seconds')
    if runtime is None:
        runtime = payload.get('submitted_runtime_seconds')
    if runtime is None:
        runtime = payload.get('submitted_batch_runtime_seconds')
    raw_speedup = payload.get('speedup')
    if raw_speedup is None:
        raw_speedup = payload.get('runtime_speedup_vs_reference')
    baseline_value = _to_float(baseline)
    runtime_value = _to_float(runtime)
    raw_speedup_value = _to_float(raw_speedup)

    payload.setdefault('schema_version', VERIFIER_SCHEMA_VERSION)
    payload.setdefault('task', VERIFIER_TASK_SLUG)
    payload.setdefault('baseline_seconds', baseline)
    correct = payload.get('correct') is True
    payload.setdefault('correctness_reward', 1.0 if correct else 0.0)
    payload.setdefault('metric_integrity_note', 'ok' if correct else 'correctness_failed')
    payload.setdefault('metric_source', metric_source)
    if correct:
        if runtime_value is None:
            _append_note('missing_runtime')
            payload['speedup'] = None
        elif runtime_value <= 0:
            _append_note('non_positive_runtime')
            payload['speedup'] = None
        elif baseline_value is None:
            _append_note('missing_baseline')
            payload['speedup'] = None
        elif baseline_value <= 0:
            _append_note('non_positive_baseline')
            payload['speedup'] = None
        else:
            # Enforce speedup = baseline / runtime.
            expected_speedup = baseline_value / runtime_value
            if raw_speedup_value is not None:
                if raw_speedup_value <= 0:
                    _append_note('non_positive_speedup_suppressed')
                elif abs(raw_speedup_value - expected_speedup) > max(1e-9, abs(expected_speedup) * 1e-6):
                    _append_note('raw_speedup_mismatch_recomputed')
            payload['speedup'] = expected_speedup
        if payload.get('speedup') is None and payload.get('reward') not in (None, 0, 0.0):
            _append_note('reward_suppressed_missing_performance_metrics')
            payload['reward'] = 0.0
    else:
        if payload.get('speedup') not in (None, 0, 0.0):
            _append_note('speedup_suppressed_correctness_failed')
        payload['speedup'] = None
        if payload.get('reward') not in (None, 0, 0.0):
            _append_note('reward_suppressed_correctness_failed')
        payload['reward'] = 0.0
    return payload


def main() -> int:
    verifier_start = time.perf_counter()
    parser = argparse.ArgumentParser()
    parser.add_argument('--app-dir', type=Path, default=Path('/app'))
    parser.add_argument('--log-dir', type=Path, default=Path('/logs/verifier'))
    parser.add_argument('--profile', choices=('smoke', 'public-smoke-large', 'final'))
    parser.add_argument('--seed', type=int)
    args = parser.parse_args()

    args.log_dir.mkdir(parents=True, exist_ok=True)
    append_progress(args.log_dir, 'hidden_eval_start')
    # Public invocations pass an explicit host-owned public profile/seed. The
    # private runner continues to resolve its hidden values from its isolated
    # environment, which is never mounted into the participant runtime.
    seed = args.seed if args.seed is not None else load_hidden_seed()
    hidden_profile = args.profile or load_hidden_profile()
    hidden_cases = build_hidden_cases(seed, hidden_profile)
    unique_hidden_case_count = len(hidden_cases)
    scale_context = workload_scale_context(hidden_profile)
    hidden_cases = expand_workload_cases(hidden_cases, hidden_profile)
    case_family_count = len({str(case.get('family', 'unknown')) for case in hidden_cases})
    # Diagnostic label only: do not create a source/data identity digest or
    # expose the private seed.
    case_set_id = f'{hidden_profile}-generated-v2'
    append_progress(
        args.log_dir,
        f'case_set profile=held_out cases={len(hidden_cases)} unique_cases={unique_hidden_case_count}',
    )
    gpu_violations = scan_for_gpu_usage(args.app_dir)
    append_progress(args.log_dir, f'gpu_scan_done violations={len(gpu_violations)}')

    try:
        expected_by_name, reference_rows = build_reference_map(hidden_cases, args.log_dir)
    except Exception as exc:
        result = {
            'reward': 0.0,
            'correctness_reward': 0.0,
            'correct': False,
            'case_set_id': case_set_id,
            'hidden_profile': hidden_profile,
            'gpu_violations': gpu_violations,
            'failure_reason': f'failed to compute hidden reference outputs: {exc}',
            'build_runtime_seconds': load_build_runtime(),
            'total_wall_clock_seconds': time.perf_counter() - verifier_start,
            'human_comparison': build_human_comparison(),
            'hidden_case_count': len(hidden_cases),
            'unique_case_count': unique_hidden_case_count,
            **scale_context,
        }
        write_outputs(args.log_dir, result)
        print(
            json.dumps(_with_verifier_schema(public_result_view(result), 'hidden_verifier'), indent=2, sort_keys=True)
        )
        return 1

    request_timeout = load_solver_request_timeout()
    batch_api = run_batch_first_check(
        app_dir=args.app_dir,
        log_dir=args.log_dir,
        cases=hidden_cases,
        expected_by_name=expected_by_name,
        timeout=request_timeout,
    )
    append_progress(args.log_dir, 'batch_solver_runner_closed')

    individual_failure_reason = ''
    try:
        rows, individual_correct, individual_max_error, total_submitted, total_diagnostic_baseline = (
            run_individual_check(
                app_dir=args.app_dir,
                log_dir=args.log_dir,
                cases=hidden_cases,
                expected_by_name=expected_by_name,
                timeout=request_timeout,
            )
        )
    except Exception as exc:
        rows = []
        individual_correct = False
        individual_max_error = 0.0
        total_submitted = 0.0
        total_diagnostic_baseline = 0.0
        individual_failure_reason = f'solve_case check failed in fresh runner: {exc}'
        append_progress(args.log_dir, 'individual_solver_failed')
    append_progress(args.log_dir, 'individual_solver_runner_closed')

    batch_max_error = float(batch_api.get('max_abs_error', 0.0) or 0.0)
    max_error = max(batch_max_error, individual_max_error)
    correct = (not gpu_violations) and bool(batch_api.get('correct')) and individual_correct

    submitted_batch_seconds = float(batch_api.get('elapsed_seconds', 0.0) or 0.0) if batch_api.get('correct') else None
    submitted_seconds_for_score = submitted_batch_seconds if submitted_batch_seconds is not None else total_submitted
    # This judge-owned pristine diagnostic implementation is timed on the same
    # held-out cases. The scheduling target only controls case expansion.
    baseline_seconds = total_diagnostic_baseline if total_diagnostic_baseline > 0.0 else None
    diagnostic_baseline_speedup = total_diagnostic_baseline / max(submitted_seconds_for_score, 1e-12)
    reference_speedup = (
        baseline_seconds / max(submitted_seconds_for_score, 1e-12) if correct and baseline_seconds is not None else None
    )
    leaderboard_best_runtime = load_leaderboard_best_runtime()
    leaderboard_relative_score = (
        min(1.0, leaderboard_best_runtime / max(submitted_seconds_for_score, 1e-12))
        if leaderboard_best_runtime is not None
        else None
    )
    human_comparison = build_human_comparison(submitted_seconds_for_score)

    failure_reason = ''
    score_note = ''
    reward = 0.0
    correctness_reward = 1.0 if correct and not gpu_violations else 0.0
    if gpu_violations:
        failure_reason = '; '.join(gpu_violations)
    elif not correct:
        failed_case_count = sum(1 for row in rows if not row.get('correct'))
        batch_failed = not batch_api.get('correct')
        batch_failure_reason = batch_api.get('failure_reason') or ''
        failure_reason = (
            f'correctness failed; max_abs_error={max_error:.3e}; '
            f'failed_case_count={failed_case_count}; batch_api_failed={batch_failed}; '
            f'batch_failure_reason={batch_failure_reason}; individual_failure_reason={individual_failure_reason}'
        )
    elif leaderboard_relative_score is not None:
        reward = leaderboard_relative_score
        if reward < 1.0:
            score_note = (
                f'correct, leaderboard relative score {leaderboard_relative_score:.3f}; '
                'valid submission but not current best runtime'
            )
    else:
        score_note = (
            'correct, but no ASC26_LEADERBOARD_BEST_RUNTIME_SECONDS was supplied; '
            'performance reward is intentionally unassigned'
        )

    case_details: list[dict[str, Any]] | None = rows if expose_hidden_case_details() else None
    hidden_case_count = len(hidden_cases)
    correct_case_count = sum(1 for row in rows if row.get('correct'))
    # The batch API and the fresh per-case runner independently evaluate the
    # complete expanded case set.  Agreement with the same trusted reference
    # therefore supplies the source runner's internal deterministic count;
    # the outer verifier still repeats this entire evaluator in a second
    # submission/log namespace before accepting the final aggregate.
    deterministic_replay_passed = bool(correct and batch_api.get('correct') and individual_correct)
    deterministic_case_count = hidden_case_count if deterministic_replay_passed else 0
    min_n_qubits = min(int(case['n_qubits']) for case in hidden_cases) if hidden_cases else None
    max_n_qubits = max(int(case['n_qubits']) for case in hidden_cases) if hidden_cases else None

    result = {
        'reward': reward,
        'correctness_reward': correctness_reward,
        'correct': correct,
        'case_set_id': case_set_id,
        'hidden_profile': hidden_profile,
        'correctness_reference': 'statevector_reference_qibojit_compatible',
        'official_asc_context': OFFICIAL_ASC_CONTEXT,
        'max_abs_error': max_error,
        'gpu_violations': gpu_violations,
        'submitted_runtime_seconds': submitted_seconds_for_score,
        'runtime_seconds': submitted_seconds_for_score,
        'submitted_individual_runtime_seconds': total_submitted,
        'submitted_batch_runtime_seconds': submitted_batch_seconds,
        'baseline_runtime_seconds': baseline_seconds,
        'baseline_seconds': baseline_seconds,
        'baseline_source': 'same-workload-pristine-diagnostic-reference-measurement',
        'speedup': reference_speedup,
        'diagnostic_baseline_seconds': total_diagnostic_baseline,
        'diagnostic_baseline_speedup': diagnostic_baseline_speedup,
        'total_wall_clock_seconds': time.perf_counter() - verifier_start,
        'build_runtime_seconds': load_build_runtime(),
        'leaderboard_score_available': leaderboard_relative_score is not None,
        'leaderboard_best_runtime_seconds': leaderboard_best_runtime,
        'leaderboard_relative_score': leaderboard_relative_score,
        'reward_mode': (
            'leaderboard_best_runtime_ratio'
            if leaderboard_relative_score is not None
            else 'unscored_correct_no_public_leaderboard_best'
        ),
        'hidden_case_count': hidden_case_count,
        'case_count': hidden_case_count,
        'unique_case_count': unique_hidden_case_count,
        'case_family_count': case_family_count,
        'correct_case_count': correct_case_count,
        'deterministic_case_count': deterministic_case_count,
        'deterministic_replay_passed': deterministic_replay_passed,
        'min_n_qubits': min_n_qubits,
        'max_n_qubits': max_n_qubits,
        'batch_api': batch_api,
        'cases': case_details,
        'reference_cases': reference_rows if expose_hidden_case_details() else None,
        'failure_reason': failure_reason,
        'score_note': score_note,
        'human_comparison': human_comparison,
        **scale_context,
    }
    write_outputs(args.log_dir, result)
    append_progress(
        args.log_dir,
        f'hidden_eval_done correct={correct} reward={reward:.6f} elapsed={time.perf_counter() - verifier_start:.6f}',
    )
    print(json.dumps(_with_verifier_schema(public_result_view(result), 'hidden_verifier'), indent=2, sort_keys=True))
    return 0 if correct and not gpu_violations else 1


if __name__ == '__main__':
    raise SystemExit(main())
