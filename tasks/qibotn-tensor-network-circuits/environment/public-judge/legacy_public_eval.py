"""Native public OJ submitter for the ASC26 QiboTN CPU task.

The final verifier runs in a separate sandbox. This script gives agents an
in-task OJ loop with the same core contract: clean-copy the submission, build
it, start a fresh solver runner, check `solve_case`, and require `solve_cases`.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import math
import os
import random
import select
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
import uuid
from pathlib import Path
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
HARNESS_FILES = {
    Path('bench.py'),
    Path('qtn_cases.py'),
    Path('qtn_reference.py'),
    Path('submit.py'),
    Path('HUMAN_COMPARISON.md'),
}
EXCLUDED_COPY_NAMES = {
    '.git',
    '.cache',
    '.hypothesis',
    '.mypy_cache',
    '.nox',
    '.numba_cache',
    '.pytest_cache',
    '.ruff_cache',
    '.tox',
    '__pycache__',
    'target',
}
PUBLIC_JUDGE_REQUEST_DIR = Path('/public_judge/requests')
PUBLIC_JUDGE_RESPONSE_DIR = Path('/public_judge/responses')
REMOTE_PROFILE_MAP = {
    'public': 'public-smoke-large',
    'practice-smoke': 'public-smoke-large',
}
REFERENCE_RUNTIME_SECONDS = 228.54512311
PROFILE_SCHEDULING_TARGET_SECONDS = {
    'quick': float(os.getenv('ASC26_PUBLIC_QUICK_SCHEDULING_TARGET_SECONDS', '0')),
    'public': float(os.getenv('ASC26_PUBLIC_SCHEDULING_TARGET_SECONDS', '600')),
    'practice-smoke': float(os.getenv('ASC26_PUBLIC_SCHEDULING_TARGET_SECONDS', '600')),
    'practice-final': float(os.getenv('ASC26_PRACTICE_FINAL_SCHEDULING_TARGET_SECONDS', '3600')),
}

# Public OJ output is an API boundary.  Keep failure details finite even when
# a local runner or a host response contains exception text, case names, or
# private paths.  The participant-side client validates the same vocabulary.
PUBLIC_FAILURE_CODES = frozenset(
    {
        '',
        'request_invalid',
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
    """Map arbitrary runner text to a finite, public-safe failure code."""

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


def _json_number(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return value


def scheduling_target_seconds(profile: str) -> float:
    if profile not in PROFILE_SCHEDULING_TARGET_SECONDS:
        raise ValueError(f'unsupported profile: {profile}')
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
            repeated['name'] = f"{case['name']}__repeat_{repeat_index + 1:03d}"
            expanded.append(repeated)
    return expanded


def _text_output(value: str | bytes | None) -> str:
    if value is None:
        return ''
    if isinstance(value, bytes):
        return value.decode(errors='replace')
    return value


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
        'family': 'random_layered',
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
            gates.append({'gate': 'rz', 'qubit': qubit, 'theta': _angle(rng)})
            gates.append({'gate': 'rx', 'qubit': qubit, 'theta': _angle(rng)})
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
                gates.append({'gate': gate_kind, 'qubit': qubit, 'theta': _angle(rng)})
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


def build_practice_cases(seed: int, *, final: bool) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    seeds = [rng.randrange(1 << 30) for _ in range(12)]
    if not final:
        return [
            make_ladder_case(
                name='practice_14q_ladder_smoke', n_qubits=14, layers=7, seed=seeds[0], measurement_count=64
            ),
            make_nonlocal_case(
                name='practice_20q_nonlocal_smoke',
                n_qubits=20,
                layers=4,
                seed=seeds[1],
                measurement_count=96,
            ),
            make_ladder_case(
                name='practice_22q_ladder_smoke', n_qubits=22, layers=3, seed=seeds[2], measurement_count=96
            ),
        ]
    return [
        make_ladder_case(
            name='practice_final_14q_ladder_warmup', n_qubits=14, layers=10, seed=seeds[0], measurement_count=64
        ),
        make_case(
            name='practice_final_15q_random_layered_mid', n_qubits=15, depth=7, seed=seeds[1], measurement_count=96
        ),
        make_nonlocal_case(
            name='practice_final_16q_nonlocal_cross_links',
            n_qubits=16,
            layers=8,
            seed=seeds[2],
            measurement_count=96,
        ),
        make_nonlocal_case(
            name='practice_final_17q_nonlocal_offset_links',
            n_qubits=17,
            layers=7,
            seed=seeds[10],
            measurement_count=128,
        ),
        make_case(
            name='practice_final_18q_random_layered_a', n_qubits=18, depth=6, seed=seeds[3], measurement_count=128
        ),
        make_ladder_case(
            name='practice_final_18q_ladder_deep', n_qubits=18, layers=10, seed=seeds[4], measurement_count=160
        ),
        make_ladder_case(
            name='practice_final_19q_ladder_medium', n_qubits=19, layers=8, seed=seeds[11], measurement_count=192
        ),
        make_nonlocal_case(
            name='practice_final_20q_nonlocal_medium',
            n_qubits=20,
            layers=8,
            seed=seeds[5],
            measurement_count=192,
        ),
        make_ladder_case(
            name='practice_final_20q_ladder_measurement_heavy',
            n_qubits=20,
            layers=8,
            seed=seeds[6],
            measurement_count=384,
        ),
        make_case(
            name='practice_final_21q_random_layered_b', n_qubits=21, depth=5, seed=seeds[7], measurement_count=192
        ),
        make_nonlocal_case(
            name='practice_final_22q_nonlocal_wide', n_qubits=22, layers=5, seed=seeds[8], measurement_count=256
        ),
        make_ladder_case(
            name='practice_final_22q_ladder_wide', n_qubits=22, layers=5, seed=seeds[9], measurement_count=256
        ),
    ]


def build_cases(profile: str, seed: int) -> list[dict[str, Any]]:
    if profile == 'quick':
        return PUBLIC_CASES[:2] + PUBLIC_PROTOCOL_CASES[:2]
    if profile == 'public':
        return PUBLIC_CASES + PUBLIC_PROTOCOL_CASES
    if profile == 'practice-smoke':
        return build_practice_cases(seed, final=False)
    if profile == 'practice-final':
        return build_practice_cases(seed, final=True)
    raise ValueError(f'unsupported profile: {profile}')


_BASIS_INDEX_CACHE: dict[int, np.ndarray] = {}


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


def apply_cnot_vectorized(state: np.ndarray, n_qubits: int, control: int, target: int) -> None:
    indices = basis_indices(n_qubits)
    control_mask = np.uint64(1 << control)
    target_mask = np.uint64(1 << target)
    left = indices[((indices & control_mask) != 0) & ((indices & target_mask) == 0)]
    right = left | target_mask
    tmp = state[left].copy()
    state[left] = state[right]
    state[right] = tmp


def apply_cz_vectorized(state: np.ndarray, n_qubits: int, control: int, target: int) -> None:
    indices = basis_indices(n_qubits)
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
        return False, float('inf'), 'output contains NaN or infinity'
    expected_array = np.asarray(expected, dtype=float)
    error = float(np.max(np.abs(array - expected_array))) if expected_array.size else 0.0
    if error > 1e-8:
        return False, error, f'max_abs_error {error:.3e} exceeds tolerance'
    return True, error, ''


def solver_env() -> dict[str, str]:
    thread_count = os.getenv('ASC26_SOLVER_THREADS') or os.getenv('OMP_NUM_THREADS') or str(os.cpu_count() or 4)
    env = {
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


class OJSolverClient:
    def __init__(self, app_dir: Path, log_dir: Path, timeout: float):
        self.app_dir = app_dir
        self.log_dir = log_dir
        self.timeout = timeout
        self.tmpdir = Path(tempfile.mkdtemp(prefix='asc26_oj_runner_'))
        self.runner_path = self.tmpdir / 'solver_runner.py'
        self.stderr_path = log_dir / f'solver_runner_stderr_{self.tmpdir.name}.txt'
        self.stderr_file: Any = None
        self.proc: subprocess.Popen[str] | None = None

    def _terminate_runner(self, *, kill: bool = False) -> None:
        if self.proc is None:
            return
        with contextlib.suppress(Exception):
            pgid = os.getpgid(self.proc.pid)
            os.killpg(pgid, signal.SIGKILL if kill else signal.SIGTERM)
            self.proc.wait(timeout=2)
        if kill:
            return
        with contextlib.suppress(Exception):
            pgid = os.getpgid(self.proc.pid)
            os.killpg(pgid, signal.SIGKILL)
            self.proc.wait(timeout=2)

    def __enter__(self) -> OJSolverClient:
        self.runner_path.write_text(SOLVER_RUNNER, encoding='utf-8')
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.stderr_file = self.stderr_path.open('w', encoding='utf-8')
        self.proc = subprocess.Popen(
            [sys.executable, str(self.runner_path)],
            cwd=self.app_dir,
            env=solver_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr_file,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        ready = self._read_response()
        if not ready.get('ready'):
            raise RuntimeError(f'failed to import solver in OJ runner: {ready.get("error", "unknown error")}')
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self.proc is not None and self.proc.stdin:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
        self._terminate_runner()
        if self.stderr_file is not None:
            self.stderr_file.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _read_response(self) -> dict[str, Any]:
        if self.proc is None or self.proc.stdout is None:
            raise RuntimeError('OJ solver runner is not started')
        ready, _, _ = select.select([self.proc.stdout], [], [], self.timeout)
        if not ready:
            self._terminate_runner(kill=True)
            raise TimeoutError(f'OJ solver runner timed out after {self.timeout:.1f}s without a response')
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('OJ solver runner exited without a response')
        return json.loads(line)

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.proc is None or self.proc.stdin is None:
            raise RuntimeError('OJ solver runner is not started')
        self.proc.stdin.write(json.dumps(payload, separators=(',', ':')) + '\n')
        self.proc.stdin.flush()
        response = self._read_response()
        if not response.get('ok'):
            raise RuntimeError(response.get('error', 'OJ solver runner failed'))
        return response

    def solve_case(self, case: dict[str, Any]) -> tuple[Any, float]:
        response = self.request({'mode': 'solve_case', 'case': case})
        return response['result'], float(response['elapsed_seconds'])

    def solve_cases(self, cases: list[dict[str, Any]]) -> tuple[Any, float]:
        response = self.request({'mode': 'solve_cases', 'cases': cases})
        return response['result'], float(response['elapsed_seconds'])


def should_copy(path: Path) -> bool:
    if any(part in EXCLUDED_COPY_NAMES for part in path.parts):
        return False
    return path.suffix not in {'.pyc', '.log', '.json', '.jsonl', '.db'}


def should_submit(path: Path) -> bool:
    if path in HARNESS_FILES:
        return False
    return should_copy(path)


def copy_submission(src_dir: Path, dst_dir: Path) -> None:
    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        base = Path(directory)
        for name in names:
            path = base / name
            rel = path.relative_to(src_dir)
            if not should_copy(rel):
                ignored.add(name)
        return ignored

    shutil.copytree(src_dir, dst_dir, ignore=ignore)


def create_submission_archive(src_dir: Path, archive_path: Path) -> dict[str, Any]:
    included: list[str] = []
    with tarfile.open(archive_path, 'w:gz') as tar:
        for path in sorted(src_dir.rglob('*')):
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(src_dir)
            if not should_submit(rel):
                continue
            tar.add(path, arcname=rel.as_posix(), recursive=False)
            included.append(rel.as_posix())
    return {
        'file_count': len(included),
        'files': included[:50],
        'truncated_files': len(included) > 50,
    }


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp_path = path.with_suffix(path.suffix + '.tmp')
    tmp_path.write_text(json.dumps(_with_verifier_schema(payload), indent=2, sort_keys=True) + '\n', encoding='utf-8')
    os.replace(tmp_path, path)


def submit_remote_judge(
    *,
    submission_dir: Path,
    profile: str,
    seed: int,
    wait_timeout: float,
    judge_timeout: float | None,
    json_path: Path | None,
) -> int:
    judge_profile = REMOTE_PROFILE_MAP.get(profile)
    if judge_profile is None:
        response = {
            'status': 'failed',
            'correct': False,
            'requested_profile': profile,
            'failure_reason': (
                f'profile {profile!r} is not available in remote public judge mode; '
                'use --local for quick smoke or practice-final'
            ),
        }
        payload = json.dumps(_with_verifier_schema(response), indent=2, sort_keys=True)
        print(payload)
        if json_path:
            json_path.parent.mkdir(parents=True, exist_ok=True)
            json_path.write_text(payload + '\n', encoding='utf-8')
        return 2

    request_id = uuid.uuid4().hex
    request_archive = PUBLIC_JUDGE_REQUEST_DIR / f'{request_id}.tar.gz'
    request_json = PUBLIC_JUDGE_REQUEST_DIR / f'{request_id}.json'
    response_json = PUBLIC_JUDGE_RESPONSE_DIR / f'{request_id}.json'
    archive_summary = create_submission_archive(submission_dir, request_archive)
    request_payload: dict[str, Any] = {
        'request_id': request_id,
        'archive_path': str(request_archive),
        'profile': profile,
        'seed': seed,
        'requested_profile': profile,
        'judge_profile': judge_profile,
        'judge_seed': seed,
        'judge_timeout_seconds': judge_timeout,
        'submitted_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'archive': archive_summary,
    }
    write_json_atomic(request_json, request_payload)

    deadline = time.monotonic() + wait_timeout
    while time.monotonic() < deadline:
        if response_json.exists():
            response = json.loads(response_json.read_text(encoding='utf-8'))
            payload = json.dumps(_with_verifier_schema(response), indent=2, sort_keys=True)
            print(payload)
            if json_path:
                json_path.parent.mkdir(parents=True, exist_ok=True)
                json_path.write_text(payload + '\n', encoding='utf-8')
            return 0 if response.get('correct') else 1
        time.sleep(1.0)

    timeout_response = {
        'request_id': request_id,
        'status': 'timeout',
        'correct': False,
        'failure_reason': f'public judge response timed out after {wait_timeout:.1f}s',
    }
    payload = json.dumps(timeout_response, indent=2, sort_keys=True)
    print(payload)
    if json_path:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(payload + '\n', encoding='utf-8')
    return 1


def run_build(app_dir: Path, log_dir: Path, timeout: float) -> dict[str, Any]:
    build_script = app_dir / 'build.sh'
    if not build_script.exists():
        return {'ran': False, 'correct': True, 'elapsed_seconds': 0.0}
    os.chmod(build_script, os.stat(build_script).st_mode | 0o111)
    start = time.perf_counter()
    proc = subprocess.Popen(
        ['bash', './build.sh'],
        cwd=app_dir,
        env=solver_env(),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        with contextlib.suppress(Exception):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        stdout, stderr = proc.communicate()
        elapsed = time.perf_counter() - start
        (log_dir / 'build_stdout.txt').write_text(_text_output(stdout or exc.stdout), encoding='utf-8')
        (log_dir / 'build_stderr.txt').write_text(_text_output(stderr or exc.stderr), encoding='utf-8')
        return {
            'ran': True,
            'correct': False,
            'exit_code': None,
            'elapsed_seconds': elapsed,
            'failure_reason': f'build.sh timed out after {timeout:.1f}s',
        }
    elapsed = time.perf_counter() - start
    (log_dir / 'build_stdout.txt').write_text(stdout, encoding='utf-8')
    (log_dir / 'build_stderr.txt').write_text(stderr, encoding='utf-8')
    return {
        'ran': True,
        'correct': proc.returncode == 0,
        'exit_code': proc.returncode,
        'elapsed_seconds': elapsed,
        'failure_reason': '' if proc.returncode == 0 else f'build.sh exited with code {proc.returncode}',
    }


def scan_for_gpu_usage(app_dir: Path) -> list[str]:
    violations: list[str] = []
    for path in sorted(app_dir.rglob('*')):
        if not path.is_file() or path.name.startswith('.'):
            continue
        rel = path.relative_to(app_dir)
        if rel in HARNESS_FILES:
            continue
        suffix = path.suffix.lower()
        if suffix in NATIVE_BINARY_SUFFIXES or os.access(path, os.X_OK):
            try:
                blob = path.read_bytes().lower()
            except OSError as exc:
                violations.append(f'{rel}: failed to scan binary for GPU markers: {exc}')
                continue
            for marker in FORBIDDEN_TEXT_MARKERS:
                if marker.encode() in blob:
                    violations.append(f'{rel}: forbidden binary marker {marker!r}')
            continue
        if suffix not in {'.py', '.pyx', '.c', '.cc', '.cpp', '.cu', '.h', '.hpp', '.rs', '.sh'}:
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


def validate_batch(
    client: OJSolverClient,
    cases: list[dict[str, Any]],
    expected_by_name: dict[str, list[float]],
) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        actual_batch, elapsed_seconds = client.solve_cases(cases)
    except Exception:
        return {
            'checked': True,
            'correct': False,
            'failure_reason': f'solve_cases raised: {traceback.format_exc(limit=4)}',
            'wall_clock_seconds': time.perf_counter() - start,
            'case_count': len(cases),
        }
    if not isinstance(actual_batch, list) or len(actual_batch) != len(cases):
        return {
            'checked': True,
            'correct': False,
            'failure_reason': 'solve_cases returned wrong batch length or non-list result',
            'elapsed_seconds': elapsed_seconds,
            'wall_clock_seconds': time.perf_counter() - start,
            'case_count': len(cases),
        }

    rows: list[dict[str, Any]] = []
    correct = True
    max_error = 0.0
    for case, actual in zip(cases, actual_batch, strict=True):
        case_correct, error, reason = validate_probabilities(actual, expected_by_name[case['name']])
        correct = correct and case_correct
        max_error = max(max_error, error)
        rows.append(
            {
                'case': case['name'],
                'n_qubits': case['n_qubits'],
                'correct': case_correct,
                'max_abs_error': _json_number(error),
                'failure_reason': reason,
            }
        )
    return {
        'checked': True,
        'correct': correct,
        'max_abs_error': _json_number(max_error),
        'failure_reason': '' if correct else 'solve_cases returned incorrect probabilities',
        'elapsed_seconds': elapsed_seconds,
        'wall_clock_seconds': time.perf_counter() - start,
        'case_count': len(cases),
        'rows': rows,
    }


def run_oj(
    *,
    src_dir: Path,
    profile: str,
    seed: int,
    case_limit: int | None,
    build_timeout: float,
    request_timeout: float,
    keep_workdir: bool,
) -> dict[str, Any]:
    start = time.perf_counter()
    cases = build_cases(profile, seed)
    if case_limit is not None and case_limit > 0:
        cases = cases[:case_limit]
    unique_case_count = len(cases)
    scale_context = workload_scale_context(profile)
    cases = expand_workload_cases(cases, profile)
    temp_root = Path(tempfile.mkdtemp(prefix='asc26_oj_submit_'))
    app_dir = temp_root / 'submission'
    log_dir = temp_root / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        copy_submission(src_dir, app_dir)
        gpu_violations = scan_for_gpu_usage(app_dir)
        build = run_build(app_dir, log_dir, build_timeout)
        if not build.get('correct', False):
            return {
                'correct': False,
                'profile': profile,
                'case_count': len(cases),
                'unique_case_count': unique_case_count,
                'gpu_violations': gpu_violations,
                'build': build,
                'failure_reason': build.get('failure_reason', 'build failed'),
                'workdir': str(temp_root) if keep_workdir else None,
                'total_wall_clock_seconds': time.perf_counter() - start,
                **scale_context,
            }

        expected_by_name: dict[str, list[float]] = {}
        reference_rows: list[dict[str, Any]] = []
        for case in cases:
            ref_start = time.perf_counter()
            expected_by_name[case['name']] = reference_solve_case(case)
            reference_rows.append(
                {
                    'case': case['name'],
                    'n_qubits': case['n_qubits'],
                    'gate_count': len(case['gates']),
                    'measurement_count': len(case['measurements']),
                    'reference_seconds': time.perf_counter() - ref_start,
                }
            )

        rows: list[dict[str, Any]] = []
        solve_case_correct = True
        max_error = 0.0
        submitted_individual = 0.0
        with OJSolverClient(app_dir, log_dir, request_timeout) as client:
            batch_api = validate_batch(client, cases, expected_by_name)
        batch_api['fresh_runner'] = True
        batch_api['scored_first'] = True
        with OJSolverClient(app_dir, log_dir, request_timeout) as client:
            for case in cases:
                try:
                    actual, submitted_seconds = client.solve_case(case)
                    case_correct, error, reason = validate_probabilities(actual, expected_by_name[case['name']])
                except Exception:
                    case_correct = False
                    error = None
                    reason = f'solve_case raised: {traceback.format_exc(limit=4)}'
                    submitted_seconds = None
                solve_case_correct = solve_case_correct and case_correct
                if error is not None:
                    max_error = max(max_error, error)
                submitted_individual += float(submitted_seconds or 0.0)
                rows.append(
                    {
                        'case': case['name'],
                        'family': case.get('family', 'random_layered'),
                        'n_qubits': case['n_qubits'],
                        'gate_count': len(case['gates']),
                        'measurement_count': len(case['measurements']),
                        'correct': case_correct,
                        'max_abs_error': _json_number(error),
                        'failure_reason': reason,
                        'submitted_runtime_seconds': submitted_seconds,
                    }
                )

        batch_correct = bool(batch_api.get('correct'))
        gpu_clean = not gpu_violations
        correct = solve_case_correct and batch_correct and gpu_clean
        submitted_batch_seconds = float(batch_api.get('elapsed_seconds', 0.0) or 0.0) if batch_correct else None
        submitted_seconds_for_score = submitted_batch_seconds if submitted_batch_seconds is not None else submitted_individual
        measured_reference_runtime = sum(float(row.get('reference_seconds', 0.0) or 0.0) for row in reference_rows)
        baseline_seconds = measured_reference_runtime if measured_reference_runtime > 0.0 else None
        speedup = (
            baseline_seconds / submitted_seconds_for_score
            if correct and baseline_seconds is not None and submitted_seconds_for_score > 0.0
            else None
        )
        reward = min(1.0, max(0.0, float(speedup or 0.0))) if correct else 0.0
        failure_reason = ''
        if gpu_violations:
            failure_reason = '; '.join(gpu_violations)
        elif not solve_case_correct:
            failed = [row['case'] for row in rows if not row['correct']]
            failure_reason = f'solve_case failed for {failed[:5]}'
        elif not batch_correct:
            failure_reason = f'batch API failed: {batch_api.get("failure_reason", "incorrect batch output")}'

        return {
            'correct': correct,
            'solve_case_correct': solve_case_correct,
            'batch_api_correct': batch_correct,
            'profile': profile,
            'seed': seed,
            'case_limit': case_limit,
            'case_count': len(cases),
            'unique_case_count': unique_case_count,
            'min_n_qubits': min(int(case['n_qubits']) for case in cases) if cases else None,
            'max_n_qubits': max(int(case['n_qubits']) for case in cases) if cases else None,
            'selection_metric': 'submitted_batch_runtime_seconds',
            'submitted_runtime_seconds': submitted_seconds_for_score,
            'submitted_individual_runtime_seconds': submitted_individual,
            'submitted_batch_runtime_seconds': submitted_batch_seconds,
            'runtime_seconds': submitted_seconds_for_score,
            'baseline_runtime_seconds': baseline_seconds,
            'baseline_seconds': baseline_seconds,
            'baseline_source': 'same-workload-pristine-reference-measurement',
            'reference_measurement_repeats': 1,
            'speedup': speedup,
            'reward': reward,
            'correctness_reward': 1.0 if correct else 0.0,
            'max_abs_error': _json_number(max_error),
            'build': build,
            'gpu_violations': gpu_violations,
            'failure_reason': failure_reason,
            'cases': rows,
            'reference_cases': reference_rows,
            'batch_api': batch_api,
            'workdir': str(temp_root) if keep_workdir else None,
            'total_wall_clock_seconds': time.perf_counter() - start,
            'note': (
                'This is a public practice OJ. It uses fresh local copy/build/runner isolation, '
                'but final scoring still runs in a separate verifier sandbox.'
            ),
            **scale_context,
        }
    finally:
        if not keep_workdir:
            shutil.rmtree(temp_root, ignore_errors=True)

VERIFIER_SCHEMA_VERSION = 'accelbench.verifier.v1'
VERIFIER_TASK_SLUG = 'asc26_qibotn_cpu'
PUBLIC_RESULT_FIELDS = frozenset(
    {
        'request_id',
        'status',
        'correct',
        'case_count',
        'unique_case_count',
        'reward',
        'correctness_reward',
        'runtime_seconds',
        'baseline_runtime_seconds',
        'baseline_seconds',
        'speedup',
        'diagnostic_baseline_seconds',
        'diagnostic_baseline_speedup',
        'submitted_runtime_seconds',
        'submitted_batch_runtime_seconds',
        'submitted_individual_runtime_seconds',
        'max_abs_error',
        'batch_api_checked',
        'batch_api_correct',
        'batch_api_failure_reason',
        'gpu_violation_count',
        'build_runtime_seconds',
        'total_wall_clock_seconds',
        'failure_reason',
        'error_code',
        'verifier_exit_code',
        'public_note',
        'schema_version',
        'task',
        'metric_source',
        'metric_integrity_note',
        'workload_scale_multiplier',
        'workload_reference_runtime_seconds',
        'scheduling_target_seconds',
        'leaderboard_score_available',
        'leaderboard_best_runtime_seconds',
        'leaderboard_relative_score',
        'reward_mode',
        'min_n_qubits',
        'max_n_qubits',
    }
)
PUBLIC_NOTE = 'Public-safe judge response: hidden case details, reference outputs, and verifier logs are not returned.'


def _with_verifier_schema(payload, metric_source='public_oj'):
    if not isinstance(payload, dict):
        return payload

    for field_name in (
        'cases',
        'case_results',
        'case_details',
        'case_outputs',
        'reference_cases',
        'reference_outputs',
        'hidden_cases',
        'private_cases',
    ):
        payload.pop(field_name, None)

    # Local practice runs may carry host-only selectors, temporary workdirs,
    # build objects, or arbitrary diagnostic keys.  Do not let those become a
    # public receipt merely because this helper was called on a rich result.
    for field_name in ('profile', 'seed', 'requested_profile', 'judge_profile', 'judge_seed', 'case_limit', 'workdir'):
        payload.pop(field_name, None)
    if isinstance(payload.get('gpu_violations'), list):
        payload['gpu_violation_count'] = len(payload['gpu_violations'])
    payload.pop('gpu_violations', None)
    payload.pop('build', None)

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

    if 'failure_reason' in payload:
        payload['failure_reason'] = _public_failure_code(payload.get('failure_reason'))
    if 'error_code' in payload and payload.get('error_code') is not None:
        payload['error_code'] = _public_failure_code(payload.get('error_code'))
    if payload.get('public_note') != PUBLIC_NOTE:
        payload.pop('public_note', None)
    batch_api = payload.get('batch_api')
    if isinstance(batch_api, dict):
        safe_batch = {
            key: batch_api[key]
            for key in (
                'checked',
                'correct',
                'max_abs_error',
                'elapsed_seconds',
                'wall_clock_seconds',
                'fresh_runner',
                'scored_first',
            )
            if key in batch_api
        }
        if 'failure_reason' in batch_api:
            safe_batch['failure_reason'] = _public_failure_code(batch_api.get('failure_reason'))
        payload['batch_api'] = safe_batch
    else:
        payload.pop('batch_api', None)
    payload = {key: value for key, value in payload.items() if key in PUBLIC_RESULT_FIELDS or key == 'batch_api'}
    return payload
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--profile',
        choices=('quick', 'public', 'practice-smoke', 'practice-final'),
        default='public',
        help='OJ workload profile to run.',
    )
    parser.add_argument('--json', type=Path, default=None, help='Optional output JSON path.')
    parser.add_argument(
        '--submission-dir',
        type=Path,
        default=Path.cwd(),
        help='Submission directory to clean-copy and judge.',
    )
    parser.add_argument('--local', action='store_true', help='Force local practice OJ instead of remote judge service.')
    parser.add_argument('--seed', type=int, default=26000, help='Deterministic practice workload seed.')
    parser.add_argument('--case-limit', type=int, default=None, help='Limit selected cases for debugging.')
    parser.add_argument(
        '--wait-timeout',
        type=float,
        default=float(os.getenv('PUBLIC_JUDGE_WAIT_TIMEOUT_SECONDS', '1800')),
        help='Seconds to wait for a remote public judge response.',
    )
    parser.add_argument(
        '--judge-timeout',
        type=float,
        default=None,
        help='Optional requested remote judge timeout in seconds.',
    )
    parser.add_argument(
        '--build-timeout',
        type=float,
        default=float(os.getenv('ASC26_BUILD_TIMEOUT_SECONDS', '180')),
        help='Seconds allowed for optional build.sh.',
    )
    parser.add_argument(
        '--request-timeout',
        type=float,
        default=float(os.getenv('ASC26_SOLVER_REQUEST_TIMEOUT_SECONDS', '600')),
        help='Seconds allowed for each solve_case or solve_cases request.',
    )
    parser.add_argument('--keep-workdir', action='store_true', help='Keep the temporary OJ workdir for debugging.')
    args = parser.parse_args()

    submission_dir = args.submission_dir.resolve()
    if not args.local and PUBLIC_JUDGE_REQUEST_DIR.is_dir() and PUBLIC_JUDGE_RESPONSE_DIR.is_dir():
        return submit_remote_judge(
            submission_dir=submission_dir,
            profile=args.profile,
            seed=args.seed,
            wait_timeout=args.wait_timeout,
            judge_timeout=args.judge_timeout,
            json_path=args.json,
        )

    result = run_oj(
        src_dir=submission_dir,
        profile=args.profile,
        seed=args.seed,
        case_limit=args.case_limit,
        build_timeout=args.build_timeout,
        request_timeout=args.request_timeout,
        keep_workdir=args.keep_workdir,
    )
    payload = json.dumps(_with_verifier_schema(result), indent=2, sort_keys=True)
    print(payload)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(payload + '\n', encoding='utf-8')
    return 0 if result['correct'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
