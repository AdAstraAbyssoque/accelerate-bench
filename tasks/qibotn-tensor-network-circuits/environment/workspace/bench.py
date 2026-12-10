"""Public benchmark hook for iterative agent optimization."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

from pathlib import Path
from typing import Any

import numpy as np

from qtn_cases import PUBLIC_CASES, PUBLIC_PROTOCOL_CASES
from qtn_reference import reference_solve_case, slow_baseline_solve_case, time_case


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


def _thread_env() -> dict[str, str]:
    thread_count = os.getenv('ASC26_SOLVER_THREADS') or os.getenv('OMP_NUM_THREADS') or '4'
    env = {
        'CU' + 'DA_VISIBLE_DEVICES': '',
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


class PublicSolverClient:
    """Public copy of the hidden verifier's JSON subprocess contract."""

    def __init__(self, app_dir: Path, timeout: float = 120.0):
        self.app_dir = app_dir
        self.timeout = timeout
        self.tmpdir = Path(tempfile.mkdtemp(prefix='asc26_public_runner_'))
        self.runner_path = self.tmpdir / 'solver_runner.py'
        self.stderr_path = self.tmpdir / 'solver_runner_stderr.txt'
        self.stderr_file: Any = None
        self.proc: subprocess.Popen[str] | None = None

    def __enter__(self) -> PublicSolverClient:
        self.runner_path.write_text(SOLVER_RUNNER, encoding='utf-8')
        self.stderr_file = self.stderr_path.open('w', encoding='utf-8')
        self.proc = subprocess.Popen(
            [sys.executable, str(self.runner_path)],
            cwd=self.app_dir,
            env=_thread_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr_file,
            text=True,
            bufsize=1,
        )
        ready = self._read_response()
        if not ready.get('ready'):
            raise RuntimeError(f'failed to import solver in public runner: {ready.get("error", "unknown error")}')
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self.proc is not None:
            with contextlib.suppress(Exception):
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=2)
            with contextlib.suppress(Exception):
                self.proc.kill()
        if self.stderr_file is not None:
            self.stderr_file.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _read_response(self) -> dict[str, Any]:
        if self.proc is None or self.proc.stdout is None:
            raise RuntimeError('public solver runner is not started')
        ready, _, _ = select.select([self.proc.stdout], [], [], self.timeout)
        if not ready:
            with contextlib.suppress(Exception):
                self.proc.kill()
            raise TimeoutError(f'public solver runner timed out after {self.timeout:.1f}s without a response')
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('public solver runner exited without a response')
        return json.loads(line)

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.proc is None or self.proc.stdin is None:
            raise RuntimeError('public solver runner is not started')
        self.proc.stdin.write(json.dumps(payload, separators=(',', ':')) + '\n')
        self.proc.stdin.flush()
        response = self._read_response()
        if not response.get('ok'):
            raise RuntimeError(response.get('error', 'public solver runner failed'))
        return response

    def solve_case(self, case: dict[str, Any]) -> tuple[Any, float]:
        response = self.request({'mode': 'solve_case', 'case': case})
        return response['result'], float(response['elapsed_seconds'])

    def solve_cases(self, cases: list[dict[str, Any]]) -> tuple[Any, float]:
        response = self.request({'mode': 'solve_cases', 'cases': cases})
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
        return False, float('inf'), 'output contains NaN or infinity'
    expected_array = np.asarray(expected, dtype=float)
    error = float(np.max(np.abs(array - expected_array))) if expected_array.size else 0.0
    if error > 1e-8:
        return False, error, f'max_abs_error {error:.3e} exceeds tolerance'
    return True, error, ''


def _json_number(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return value


def _check_batch_api(
    client: PublicSolverClient,
    cases: list[dict[str, Any]],
    expected_by_name: dict[str, list[float]],
    *,
    label: str,
) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        actual_batch, elapsed_seconds = client.solve_cases(cases)
    except Exception:
        return {
            'label': label,
            'checked': True,
            'correct': False,
            'failure_reason': f'solve_cases raised: {traceback.format_exc(limit=4)}',
            'wall_clock_seconds': time.perf_counter() - start,
            'case_count': len(cases),
        }

    if not isinstance(actual_batch, list) or len(actual_batch) != len(cases):
        return {
            'label': label,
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
        item_correct, item_error, reason = validate_probabilities(actual, expected_by_name[case['name']])
        correct = correct and item_correct
        max_error = max(max_error, item_error)
        rows.append(
            {
                'case': case['name'],
                'n_qubits': case['n_qubits'],
                'correct': item_correct,
                'max_abs_error': _json_number(item_error),
                'failure_reason': reason,
            }
        )

    return {
        'label': label,
        'checked': True,
        'correct': correct,
        'max_abs_error': _json_number(max_error),
        'elapsed_seconds': elapsed_seconds,
        'wall_clock_seconds': time.perf_counter() - start,
        'case_count': len(cases),
        'rows': rows,
    }


def _select_cases(case_limit: int | None, quick: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if quick and case_limit is None:
        case_limit = 2
    if case_limit is None or case_limit <= 0:
        return PUBLIC_CASES, PUBLIC_PROTOCOL_CASES
    return PUBLIC_CASES[:case_limit], PUBLIC_PROTOCOL_CASES[:case_limit]


def run_public_benchmark(*, case_limit: int | None = None, quick: bool = False) -> dict[str, Any]:
    os.environ.setdefault('OMP_NUM_THREADS', '4')
    os.environ.setdefault('OPENBLAS_NUM_THREADS', '4')

    rows: list[dict[str, Any]] = []
    public_cases, protocol_extra_cases = _select_cases(case_limit, quick)
    protocol_cases = public_cases + protocol_extra_cases
    expected_by_name = {case['name']: reference_solve_case(case) for case in protocol_cases}
    with PublicSolverClient(Path.cwd()) as client:
        for case in public_cases:
            expected = expected_by_name[case['name']]
            try:
                actual, _ = client.solve_case(case)
                case_correct, error, reason = validate_probabilities(actual, expected)
                submitted_seconds = time_case(lambda item: client.solve_case(item)[0], case)
            except Exception:
                case_correct = False
                error = None
                reason = f'solve_case raised: {traceback.format_exc(limit=4)}'
                submitted_seconds = None
            diagnostic_baseline_seconds = time_case(slow_baseline_solve_case, case)
            rows.append(
                {
                    'case': case['name'],
                    'n_qubits': case['n_qubits'],
                    'gate_count': len(case['gates']),
                    'max_abs_error': _json_number(error),
                    'correct': case_correct,
                    'failure_reason': reason,
                    'submitted_runtime_seconds': submitted_seconds,
                    'diagnostic_baseline_seconds': diagnostic_baseline_seconds,
                    'diagnostic_baseline_speedup': (
                        diagnostic_baseline_seconds / max(submitted_seconds, 1e-12)
                        if submitted_seconds is not None
                        else None
                    ),
                }
            )

        batch_checks = [
            _check_batch_api(client, protocol_cases, expected_by_name, label='public_protocol_batch_ordered'),
            _check_batch_api(
                client, list(reversed(protocol_cases)), expected_by_name, label='public_protocol_batch_reversed'
            ),
        ]

    correct = all(row['correct'] for row in rows)
    batch_api_correct = all(check['correct'] for check in batch_checks)
    total_submitted = sum(float(row['submitted_runtime_seconds'] or 0.0) for row in rows)
    total_diagnostic_baseline = sum(row['diagnostic_baseline_seconds'] for row in rows)
    ordered_batch_seconds = float(batch_checks[0].get('elapsed_seconds', 0.0) or 0.0)
    reversed_validation_seconds = float(batch_checks[1].get('elapsed_seconds', 0.0) or 0.0)
    selected_runtime = ordered_batch_seconds if batch_api_correct else total_submitted
    return {
        'correct': correct and batch_api_correct,
        'solve_case_correct': correct,
        'batch_api_correct': batch_api_correct,
        'selection_metric': 'submitted_batch_runtime_seconds',
        'submitted_runtime_seconds': selected_runtime,
        'submitted_individual_runtime_seconds': total_submitted,
        'submitted_batch_runtime_seconds': ordered_batch_seconds if batch_api_correct else None,
        'batch_runtime_seconds_ordered': ordered_batch_seconds if batch_checks[0].get('correct') else None,
        'batch_validation_runtime_seconds_reversed': (
            reversed_validation_seconds if batch_checks[1].get('correct') else None
        ),
        'diagnostic_baseline_seconds': total_diagnostic_baseline,
        'diagnostic_individual_baseline_seconds': total_diagnostic_baseline,
        'diagnostic_baseline_speedup': (
            total_diagnostic_baseline / max(selected_runtime, 1e-12) if selected_runtime > 0 else None
        ),
        'diagnostic_individual_baseline_speedup': (
            total_diagnostic_baseline / max(total_submitted, 1e-12) if total_submitted > 0 else None
        ),
        'reward_mode': 'public_correctness_and_diagnostic_runtime_only',
        'quick_mode': quick,
        'case_limit': case_limit,
        'public_case_count': len(public_cases),
        'public_protocol_case_count': len(protocol_extra_cases),
        'public_batch_case_count': len(protocol_cases),
        'cases': rows,
        'batch_api': batch_checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--json', type=Path, default=None, help='Optional output JSON path.')
    parser.add_argument('--quick', action='store_true', help='Run a small smoke subset before the full public bench.')
    parser.add_argument('--case-limit', type=int, default=None, help='Limit public and protocol cases for debugging.')
    args = parser.parse_args()

    result = run_public_benchmark(case_limit=args.case_limit, quick=args.quick)
    payload = json.dumps(result, indent=2, sort_keys=True)
    print(payload)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(payload + '\n', encoding='utf-8')
    return 0 if result['correct'] else 1


if __name__ == '__main__':
    sys.exit(main())
