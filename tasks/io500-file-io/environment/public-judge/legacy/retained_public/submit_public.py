#!/usr/bin/env python3
"""Archive-only public judge for the native IOR offset-array task."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load_local_archive_contract() -> Any:
    """Load this task's archive contract without consulting ``sys.path``."""

    module_name = 'accelbench_io500_public_archive_contract'
    spec = importlib.util.spec_from_file_location(module_name, HERE / 'archive_contract.py')
    if spec is None or spec.loader is None:
        raise RuntimeError('archive_contract_unavailable')
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous
        raise
    return module


_ARCHIVE_CONTRACT = _load_local_archive_contract()
ArchiveContractError = _ARCHIVE_CONTRACT.ArchiveContractError
freeze_and_validate_archive = _ARCHIVE_CONTRACT.freeze_and_validate_archive

NATIVE = HERE / 'native'
ENGINE = NATIVE / 'native_engine.c'
STUBS = NATIVE / 'runtime_stubs.c'
SUPPORT = NATIVE / 'support'
CASE_MANIFEST = HERE / 'public_cases.json'
REFERENCE = HERE / 'public_reference.json'
TASK_SLUG = 'io500_cpu'
VERIFIER_SCHEMA_VERSION = 'accelbench.verifier.v1'
PUBLIC_NOTE = 'Public-safe judge response: case identities, reference outputs, and runner details are not returned.'
MAX_CASE_BYTES = 4096
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_OUTPUT_BYTES = 1024 * 1024
BUILD_TIMEOUT_SECONDS = 90
CASE_TIMEOUT_SECONDS = 60
REPLAY_COUNT = 2
CHECKSUM_PREFIX = 'fnv64:'

_ALLOWED_FAMILIES = frozenset({'file_per_process', 'shared_file'})
_ALLOWED_MODES = frozenset({'sequential', 'random_write', 'random_read'})
_REQUIRED_CASE_FIELDS = frozenset({'case_id', 'family', 'mode', 'case_file', 'case_sha256'})
_REQUIRED_OUTPUT_FIELDS = frozenset(
    {'schema', 'family', 'mode', 'repeat_count', 'offset_count', 'offset_sum', 'offset_xor', 'checksum'}
)


class PublicEvaluationError(RuntimeError):
    """Finite public error category without participant-controlled details."""


def _result(**fields: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        'schema': 'accelbench.public-result.v2',
        'schema_version': VERIFIER_SCHEMA_VERSION,
        'task': TASK_SLUG,
        'metric_source': 'public_oj',
        'profile': 'public',
        'formal_status': 'certification_pending',
        'status': 'failed',
        'admissible': False,
        'correct': False,
        'correctness_reward': 0.0,
        'case_count': 0,
        'unique_case_count': 0,
        'case_family_count': 0,
        'correct_case_count': 0,
        'deterministic_replay_passed': False,
        'runtime_seconds': None,
        'submitted_runtime_seconds': None,
        'baseline_seconds': None,
        'baseline_runtime_seconds': None,
        'speedup': None,
        'reward': 0.0,
        'error_category': None,
        'error_code': None,
        'failure_reason': '',
        'metric_integrity_note': 'correctness_failed',
        'submission_digest': None,
        'submission_sha256': None,
        'hint': None,
        'public_note': PUBLIC_NOTE,
        'diagnostics': None,
    }
    result.update(fields)
    correct = result.get('correct') is True
    result['schema_version'] = VERIFIER_SCHEMA_VERSION
    result['task'] = TASK_SLUG
    result['metric_source'] = 'public_oj'
    result['formal_status'] = 'certification_pending'
    result['status'] = 'completed' if correct else 'failed'
    result['correctness_reward'] = 1.0 if correct else 0.0
    # Public runtime is diagnostic only.  No denominator or performance score
    # is emitted on this path.
    result['baseline_seconds'] = None
    result['baseline_runtime_seconds'] = None
    result['speedup'] = None
    result['reward'] = 0.0
    result['metric_integrity_note'] = 'public_runtime_diagnostic' if correct else 'correctness_failed'
    result['failure_reason'] = '' if correct else str(result.get('error_category') or 'correctness_failed')
    result['error_code'] = None if correct else result['failure_reason']
    result['submission_sha256'] = result.get('submission_digest')
    return result


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_key')
        result[key] = value
    return result


def _read_json(path: Path, *, max_bytes: int) -> dict[str, Any]:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise PublicEvaluationError('judge_contract_rejected') from error
    if path.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size > max_bytes:
        raise PublicEvaluationError('judge_contract_rejected')
    try:
        payload = json.loads(
            path.read_text(encoding='utf-8'),
            object_pairs_hook=_strict_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise PublicEvaluationError('judge_contract_rejected') from error
    if not isinstance(payload, dict):
        raise PublicEvaluationError('judge_contract_rejected')
    return payload


def _sha256(path: Path) -> str:
    """Hash one trusted regular file without following a final symlink."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    except OSError as error:
        raise PublicEvaluationError('judge_contract_rejected') from error
    digest = hashlib.sha256()
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise PublicEvaluationError('judge_contract_rejected')
        with os.fdopen(fd, 'rb') as stream:
            for chunk in iter(lambda: stream.read(64 * 1024), b''):
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        if (
            before.st_dev != after.st_dev
            or before.st_ino != after.st_ino
            or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ctime_ns != after.st_ctime_ns
        ):
            raise PublicEvaluationError('judge_contract_rejected')
    except PublicEvaluationError:
        raise
    except OSError as error:
        raise PublicEvaluationError('judge_contract_rejected') from error
    return f'sha256:{digest.hexdigest()}'


def _load_public_contract() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    cases_payload = _read_json(CASE_MANIFEST, max_bytes=MAX_MANIFEST_BYTES)
    reference_payload = _read_json(REFERENCE, max_bytes=MAX_MANIFEST_BYTES)
    if (
        cases_payload.get('schema_version') != 'accelbench.ior-native-public-cases.v1'
        or cases_payload.get('slug') != TASK_SLUG
        or cases_payload.get('profile') != 'public'
        or reference_payload.get('schema_version') != 'accelbench.ior-native-public-reference.v1'
        or reference_payload.get('slug') != TASK_SLUG
        or reference_payload.get('profile') != 'public'
    ):
        raise PublicEvaluationError('judge_contract_rejected')
    rows = cases_payload.get('cases')
    outputs = reference_payload.get('outputs')
    if not isinstance(rows, list) or len(rows) != 8 or not isinstance(outputs, dict):
        raise PublicEvaluationError('judge_contract_rejected')
    case_ids: set[str] = set()
    families: set[str] = set()
    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != _REQUIRED_CASE_FIELDS:
            raise PublicEvaluationError('judge_contract_rejected')
        case_id, family, mode = row['case_id'], row['family'], row['mode']
        case_file, case_digest = row['case_file'], row['case_sha256']
        if (
            not isinstance(case_id, str)
            or not case_id.startswith('pub-')
            or case_id in case_ids
            or family not in _ALLOWED_FAMILIES
            or mode not in _ALLOWED_MODES
            or not isinstance(case_file, str)
            or not isinstance(case_digest, str)
            or not case_digest.startswith('sha256:')
        ):
            raise PublicEvaluationError('judge_contract_rejected')
        path = Path(case_file)
        if (
            path.is_absolute()
            or path.parts[:1] != ('cases',)
            or len(path.parts) != 2
            or path.name != f'{case_id}.case'
        ):
            raise PublicEvaluationError('judge_contract_rejected')
        case_path = HERE / path
        if _sha256(case_path) != case_digest or case_path.stat().st_size > MAX_CASE_BYTES:
            raise PublicEvaluationError('judge_contract_rejected')
        case_ids.add(case_id)
        families.add(family)
        normalized_rows.append(dict(row))
    if families != _ALLOWED_FAMILIES or set(outputs) != case_ids:
        raise PublicEvaluationError('judge_contract_rejected')
    row_by_id = {row['case_id']: row for row in normalized_rows}
    normalized_outputs: dict[str, dict[str, Any]] = {}
    for case_id, output in outputs.items():
        if not isinstance(case_id, str) or not isinstance(output, dict) or set(output) != _REQUIRED_OUTPUT_FIELDS:
            raise PublicEvaluationError('judge_contract_rejected')
        if (
            output.get('schema') != 'accelbench.ior-offset-output.v1'
            or output.get('family') not in _ALLOWED_FAMILIES
            or output.get('mode') not in _ALLOWED_MODES
            or type(output.get('repeat_count')) is not int
            or output['repeat_count'] < 1
            or any(type(output.get(field)) is not int or output[field] < 0 for field in ('offset_count', 'offset_sum', 'offset_xor'))
            or not isinstance(output.get('checksum'), str)
            or not output['checksum'].startswith(CHECKSUM_PREFIX)
            or len(output['checksum']) != len(CHECKSUM_PREFIX) + 16
            or output.get('family') != row_by_id[case_id].get('family')
            or output.get('mode') != row_by_id[case_id].get('mode')
        ):
            raise PublicEvaluationError('judge_contract_rejected')
        normalized_outputs[case_id] = dict(output)
    return normalized_rows, normalized_outputs


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (CASE_TIMEOUT_SECONDS + 1, CASE_TIMEOUT_SECONDS + 1))
    resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))


def _build_limits() -> None:
    """Keep compiler children bounded before a provider cgroup is attached."""
    resource.setrlimit(resource.RLIMIT_CPU, (BUILD_TIMEOUT_SECONDS + 1, BUILD_TIMEOUT_SECONDS + 1))
    resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))


def _group_has_members(group_id: int) -> bool:
    proc_root = Path('/proc')
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return True
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / 'stat').read_text(encoding='ascii')
            closing = raw.rfind(')')
            fields = raw[closing + 2:].split() if closing >= 0 else []
            if len(fields) >= 3 and int(fields[2]) == group_id and fields[0] != 'Z':
                return True
        except (OSError, UnicodeDecodeError, ValueError):
            continue
    return False


def _terminate_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


def _run_build(command: list[str], build_root: Path, label: str) -> None:
    stdout_path = build_root / f'{label}.stdout'
    stderr_path = build_root / f'{label}.stderr'
    process: subprocess.Popen[bytes] | None = None
    try:
        with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
            process = subprocess.Popen(
                command,
                cwd=build_root,
                env={
                    'PATH': '/usr/bin:/bin',
                    'HOME': str(build_root),
                    'TMPDIR': str(build_root),
                    'LC_ALL': 'C',
                    'LANG': 'C',
                },
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                preexec_fn=_build_limits,
            )
            try:
                process.wait(timeout=BUILD_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as error:
                _terminate_group(process)
                raise PublicEvaluationError('native_build_timeout') from error
    except PublicEvaluationError:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        if process is not None:
            _terminate_group(process)
        raise PublicEvaluationError('native_build_failed') from error
    if process is None or process.returncode != 0:
        raise PublicEvaluationError('native_build_failed')
    if _group_has_members(process.pid):
        _terminate_group(process)
        raise PublicEvaluationError('participant_process_group_not_drained')


def _build(source: Path, build_root: Path) -> Path:
    headers = tuple(
        SUPPORT / name
        for name in ('mpi.h', 'ior.h', 'iordef.h', 'option.h', 'aiori.h', 'utilities.h', 'ior-internal.h', 'parse_options.h')
    )
    trusted = (ENGINE, STUBS, *headers)
    if shutil.which('gcc') != '/usr/bin/gcc' or any(path.is_symlink() or not path.is_file() for path in trusted):
        raise PublicEvaluationError('native_build_tool_unavailable')
    common = [
        '/usr/bin/gcc',
        '-std=gnu11',
        '-O3',
        '-march=x86-64-v3',
        '-ffunction-sections',
        '-fdata-sections',
        f'-I{SUPPORT}',
    ]
    _run_build(common + ['-c', str(source), '-o', str(build_root / 'ior.o')], build_root, 'participant')
    _run_build(common + ['-c', str(ENGINE), '-o', str(build_root / 'engine.o')], build_root, 'engine')
    _run_build(common + ['-c', str(STUBS), '-o', str(build_root / 'stubs.o')], build_root, 'stubs')
    binary = build_root / 'native_engine'
    _run_build(
        ['/usr/bin/gcc', '-Wl,--gc-sections', str(build_root / 'ior.o'), str(build_root / 'engine.o'), str(build_root / 'stubs.o'), '-lm', '-o', str(binary)],
        build_root,
        'link',
    )
    if binary.is_symlink() or not binary.is_file():
        raise PublicEvaluationError('native_build_failed')
    os.chmod(binary, 0o500)
    return binary


def _run_case(binary: Path, case_path: Path, run_root: Path) -> tuple[dict[str, Any], float]:
    metadata = case_path.lstat()
    if case_path.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_CASE_BYTES:
        raise PublicEvaluationError('judge_contract_rejected')
    run_root.mkdir(mode=0o700)
    stdout_path, stderr_path = run_root / 'stdout.json', run_root / 'stderr'
    started = time.monotonic()
    process: subprocess.Popen[bytes] | None = None
    try:
        case_fd = os.open(case_path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(case_fd, 'rb') as stdin, stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
            process = subprocess.Popen(
                [str(binary)],
                cwd=run_root,
                env={
                    'PATH': '/usr/bin:/bin',
                    'HOME': str(run_root),
                    'TMPDIR': str(run_root),
                    'LC_ALL': 'C',
                    'LANG': 'C',
                },
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                preexec_fn=_limits,
            )
            try:
                process.wait(timeout=CASE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as error:
                _terminate_group(process)
                raise PublicEvaluationError('native_run_timeout') from error
    except (OSError, subprocess.SubprocessError) as error:
        if process is not None:
            _terminate_group(process)
        raise PublicEvaluationError('native_run_failed') from error
    if process is None:
        raise PublicEvaluationError('native_run_failed')
    group_alive = _group_has_members(process.pid)
    if group_alive:
        _terminate_group(process)
        raise PublicEvaluationError('participant_process_group_not_drained')
    try:
        stdout_size = stdout_path.stat().st_size
        stderr_size = stderr_path.stat().st_size
        raw = stdout_path.read_bytes()
    except OSError as error:
        raise PublicEvaluationError('native_run_failed') from error
    if process.returncode != 0 or stdout_size > MAX_OUTPUT_BYTES or stderr_size != 0:
        raise PublicEvaluationError('native_run_failed')
    lines = raw.splitlines()
    if len(lines) != 1 or len(raw) > MAX_OUTPUT_BYTES:
        raise PublicEvaluationError('native_output_invalid')
    try:
        payload = json.loads(
            lines[0].decode('utf-8'),
            object_pairs_hook=_strict_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise PublicEvaluationError('native_output_invalid') from error
    if not isinstance(payload, dict):
        raise PublicEvaluationError('native_output_invalid')
    return payload, time.monotonic() - started


def _output_matches(actual: Any, expected: dict[str, Any]) -> bool:
    if not isinstance(actual, dict) or set(actual) != _REQUIRED_OUTPUT_FIELDS:
        return False
    if actual.get('schema') != 'accelbench.ior-offset-output.v1':
        return False
    if actual.get('family') != expected.get('family') or actual.get('mode') != expected.get('mode'):
        return False
    for field in ('repeat_count', 'offset_count', 'offset_sum', 'offset_xor'):
        if type(actual.get(field)) is not int or actual[field] != expected.get(field):
            return False
    checksum = actual.get('checksum')
    return isinstance(checksum, str) and len(checksum) == len(CHECKSUM_PREFIX) + 16 and checksum == expected.get('checksum')


def evaluate(solution_archive: Path) -> dict[str, Any]:
    submission_digest: str | None = None
    try:
        rows, outputs = _load_public_contract()
        with tempfile.TemporaryDirectory(prefix='io500-public-') as temporary:
            root = Path(temporary)
            submission_digest, source = freeze_and_validate_archive(solution_archive, root / 'submission.tar')
            binary = _build(source, root)
            passed = 0
            aggregate_seconds = 0.0
            replay_ok = True
            for index, row in enumerate(rows, start=1):
                case_path = HERE / row['case_file']
                expected = outputs[row['case_id']]
                first_payload: dict[str, Any] | None = None
                case_replay_ok = True
                for replay in range(REPLAY_COUNT):
                    payload, elapsed = _run_case(binary, case_path, root / f'case-{index:02d}-{replay}')
                    aggregate_seconds += elapsed
                    if replay == 0:
                        first_payload = payload
                    elif payload != first_payload:
                        case_replay_ok = False
                        replay_ok = False
                if first_payload is not None and _output_matches(first_payload, expected) and case_replay_ok:
                    passed += 1
            correct = passed == len(rows) and replay_ok
            return _result(
                admissible=True,
                correct=correct,
                case_count=len(rows),
                unique_case_count=len(rows),
                case_family_count=len({_row['family'] for _row in rows}),
                correct_case_count=passed,
                deterministic_replay_passed=replay_ok,
                runtime_seconds=aggregate_seconds,
                submitted_runtime_seconds=aggregate_seconds,
                error_category=None if correct else 'correctness_mismatch',
                hint='native public offset cases passed; formal timing and non-public workloads are host-owned' if correct else None,
                submission_digest=submission_digest,
                diagnostics={
                    'replay_count': REPLAY_COUNT,
                    'native_execution': True,
                    'runtime_scored': False,
                },
            )
    except ArchiveContractError as error:
        return _result(error_category=str(error), submission_digest=submission_digest)
    except (OSError, subprocess.SubprocessError, PublicEvaluationError) as error:
        category = str(error) if isinstance(error, PublicEvaluationError) else 'public_evaluation_failed'
        return _result(error_category=category, submission_digest=submission_digest)
    except Exception:
        return _result(error_category='public_evaluation_failed', submission_digest=submission_digest)


def submit_public(solution_archive: str | Path) -> dict[str, Any]:
    """Submit one immutable archive; all workload and metric choices stay host-owned."""
    return evaluate(Path(solution_archive))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('solution_archive', type=Path)
    args = parser.parse_args()
    result = submit_public(args.solution_archive)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result['admissible'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
