"""Self-contained host-owned native runtime for PAC ThunderSVM.

The public judge and the host-only hidden evaluator share this engine.  The
participant source is compiled into a fresh directory, while the reference
binary, generated input, and correctness decision remain host-owned.  This
module deliberately emits only aggregate data to its callers; callers are
responsible for the final public-safe response schema.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

PUBLIC_ROOT = Path(__file__).resolve().parent
DEFAULT_VENDOR_ROOT = Path('/opt/accelbench/pac_thundersvm')
EDITABLE = 'src/thundersvm/kernel/smo_kernel.cpp'
FAMILIES = {'c_smo_binary', 'nu_smo_binary', 'gradient_update_sort'}
CASE_FIELDS = {
    'case_id',
    'family',
    'size',
    'working_set',
    'repetitions',
    'max_iter',
    'input_variant',
    'case_digest',
}
RESULT_KEYS = {
    'alpha_sum',
    'alpha_weighted',
    'diff_sum',
    'f_sum',
    'f_weighted',
    'index_weighted',
    'kernel_seconds',
    'max_abs',
    'sample_count',
}
VENDOR_FILES = {
    'include/thundersvm/clion_cuda.h': '647da5b7cdb3082ae5f321ddd1171e37c34141217cbdd505f2cdbf738565ff67',
    'include/thundersvm/syncarray.h': '8187074239be2c4aeab09f767e9ab0943e44c7e8180239495b9cab2a15ef2cec',
    'include/thundersvm/thundersvm.h': 'f264761b6f06b551cb20c8ad06d0759c27e96a6063f9a0d350d8d1f0ac742d3c',
    'include/thundersvm/kernel/smo_kernel.h': '34e6de41f5d0e4c134f36e6f64d6a8e6c6ba5ad82b88ae9c8512230cbb490eba',
    'thundersvm_smo_driver.cpp': 'ef0e7a2c753e8ebd46e1b3c31e04a5ac82eb6b63c4109d4e6c0d55c579f073eb',
}


class NativeRuntimeError(RuntimeError):
    """Finite fail-closed category for the active native judge."""


def _reject_constant(value: str) -> None:
    raise ValueError(f'nonfinite_json:{value}')


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def _loads(raw: str) -> Any:
    return json.loads(raw, object_pairs_hook=_strict_object, parse_constant=_reject_constant)


def digest(path: Path) -> str:
    value = hashlib.sha256()
    try:
        with path.open('rb') as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                value.update(chunk)
    except OSError as error:
        raise NativeRuntimeError('artifact_unavailable') from error
    return f'sha256:{value.hexdigest()}'


def _has_symlink_boundary(path: Path) -> bool:
    absolute = path.absolute()
    current = Path(absolute.anchor or '/')
    for part in absolute.parts[1:]:
        current /= part
        try:
            if current.is_symlink():
                return True
        except OSError:
            return True
    return False


def _regular(path: Path, maximum: int) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    return not _has_symlink_boundary(path) and stat.S_ISREG(metadata.st_mode) and 0 < metadata.st_size <= maximum


def _load_json(path: Path, maximum: int = 4 * 1024 * 1024) -> dict[str, Any]:
    if not _regular(path, maximum):
        raise NativeRuntimeError('fixture_invalid')
    try:
        value = _loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise NativeRuntimeError('fixture_invalid') from error
    if not isinstance(value, dict):
        raise NativeRuntimeError('fixture_invalid')
    return value


def case_digest(case: dict[str, Any]) -> str:
    identity = {key: value for key, value in case.items() if key not in {'case_id', 'case_digest'}}
    encoded = json.dumps(identity, sort_keys=True, separators=(',', ':')).encode('ascii')
    return f'sha256:{hashlib.sha256(encoded).hexdigest()}'


def _validate_case(case: Any, profile: str) -> None:
    if not isinstance(case, dict) or set(case) != CASE_FIELDS:
        raise NativeRuntimeError('fixture_invalid')
    if not isinstance(case['case_id'], str) or not case['case_id'].startswith(f'{profile}_'):
        raise NativeRuntimeError('fixture_invalid')
    if case['family'] not in FAMILIES:
        raise NativeRuntimeError('fixture_invalid')
    integer_fields = ('size', 'working_set', 'repetitions', 'max_iter', 'input_variant')
    if any(type(case[field]) is not int or case[field] <= 0 for field in integer_fields):
        raise NativeRuntimeError('fixture_invalid')
    size, working_set = case['size'], case['working_set']
    if not 8 <= size <= 200_000 or not 4 <= working_set <= min(size, 4_096):
        raise NativeRuntimeError('fixture_invalid')
    if working_set % 2 or size * working_set > 40_000_000:
        raise NativeRuntimeError('fixture_invalid')
    if case['family'] != 'gradient_update_sort' and working_set != size:
        raise NativeRuntimeError('fixture_invalid')
    if not 1 <= case['repetitions'] <= 2_000 or not 1 <= case['max_iter'] <= 100_000:
        raise NativeRuntimeError('fixture_invalid')
    if not isinstance(case['case_digest'], str) or case_digest(case) != case['case_digest']:
        raise NativeRuntimeError('fixture_invalid')


def load_fixture(
    path: Path, profile: str, *, public_path: Path | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if profile not in {'public', 'private'}:
        raise NativeRuntimeError('fixture_invalid')
    fixture = _load_json(path)
    expected_fields = {
        'schema_version',
        'slug',
        'profile',
        'fixture_kind',
        'reference_backend',
        'competition_input_used',
        'pac2022_payload_used',
        'gpu_runtime_used',
        'participant_receives_seed',
        'duplicate_input_repetitions_used',
        'cases',
    }
    if (
        set(fixture) != expected_fields
        or fixture.get('schema_version') != f'accelbench.pac-thundersvm-native-{profile}-fixture.v1'
    ):
        raise NativeRuntimeError('fixture_invalid')
    if (
        fixture.get('slug') != 'pac_thundersvm_cpu'
        or fixture.get('profile') != profile
        or fixture.get('fixture_kind') != 'host_generated_smo_parameters'
        or fixture.get('reference_backend') != 'independent_host_smo_reimplementation'
        or any(
            fixture.get(field) is not False
            for field in (
                'competition_input_used',
                'pac2022_payload_used',
                'gpu_runtime_used',
                'participant_receives_seed',
                'duplicate_input_repetitions_used',
            )
        )
    ):
        raise NativeRuntimeError('fixture_invalid')
    cases = fixture.get('cases')
    if not isinstance(cases, list) or len(cases) != 8:
        raise NativeRuntimeError('fixture_invalid')
    for case in cases:
        _validate_case(case, profile)
    if len({case['case_id'] for case in cases}) != 8 or len({case['case_digest'] for case in cases}) != 8:
        raise NativeRuntimeError('fixture_invalid')
    if {case['family'] for case in cases} != FAMILIES:
        raise NativeRuntimeError('fixture_invalid')
    if profile == 'private':
        if public_path is None:
            public_path = PUBLIC_ROOT / 'public_fixture.json'
        _, public_cases = load_fixture(public_path, 'public')
        if {case['case_digest'] for case in cases} & {case['case_digest'] for case in public_cases}:
            raise NativeRuntimeError('fixture_invalid')
    return {'fixture_sha256': digest(path), 'case_count': 8, 'family_count': len(FAMILIES)}, cases


def _validate_submission(submission_dir: Path) -> Path:
    if _has_symlink_boundary(submission_dir):
        raise NativeRuntimeError('submission_invalid')
    try:
        if not submission_dir.is_dir() or submission_dir.is_symlink():
            raise NativeRuntimeError('submission_invalid')
        files: set[str] = set()
        for path in submission_dir.rglob('*'):
            if path.is_symlink() or not path.is_file():
                if path.is_dir() and not path.is_symlink():
                    continue
                raise NativeRuntimeError('submission_invalid')
            relative = path.relative_to(submission_dir).as_posix()
            if '..' in Path(relative).parts or '\\' in relative or not _regular(path, 1 * 1024 * 1024):
                raise NativeRuntimeError('submission_invalid')
            files.add(relative)
        if files != {EDITABLE}:
            raise NativeRuntimeError('submission_invalid')
    except OSError as error:
        raise NativeRuntimeError('submission_invalid') from error
    return submission_dir / EDITABLE


def _validate_vendor(vendor_root: Path) -> None:
    if _has_symlink_boundary(vendor_root) or not vendor_root.is_dir():
        raise NativeRuntimeError('judge_contract_invalid')
    for relative, expected in VENDOR_FILES.items():
        path = vendor_root / relative
        if not _regular(path, 8 * 1024 * 1024) or digest(path) != f'sha256:{expected}':
            raise NativeRuntimeError('judge_contract_invalid')


def _compile(compiler: str, command: list[str], cwd: Path, output: Path, env: dict[str, str]) -> float:
    started = time.monotonic()
    try:
        process = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeRuntimeError('native_build_failed') from error
    elapsed = time.monotonic() - started
    if process.returncode != 0 or process.stdout or process.stderr:
        raise NativeRuntimeError('native_build_failed')
    try:
        metadata = output.lstat()
    except OSError as error:
        raise NativeRuntimeError('native_build_failed') from error
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 64 * 1024 * 1024:
        raise NativeRuntimeError('native_build_failed')
    output.chmod(0o500)
    return elapsed


def build_submission(
    submission_dir: Path,
    *,
    vendor_root: Path = DEFAULT_VENDOR_ROOT,
    work_root: Path,
) -> dict[str, Any]:
    # The compiler and native binaries run with ``cwd=build_root``.  Keep all
    # paths passed to those child processes absolute; otherwise a caller that
    # supplies a relative smoke/run directory gets paths prefixed with the
    # build cwd a second time (and an otherwise valid submission fails closed).
    submission_dir = submission_dir.absolute()
    vendor_root = vendor_root.absolute()
    work_root = work_root.absolute()
    source = _validate_submission(submission_dir)
    _validate_vendor(vendor_root)
    if _has_symlink_boundary(work_root) or work_root.exists() and any(work_root.iterdir()):
        raise NativeRuntimeError('work_root_not_empty')
    work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    build_root = work_root / 'build'
    build_root.mkdir(mode=0o700)
    include_root = build_root / 'include'
    shutil.copytree(vendor_root / 'include', include_root)
    editable = build_root / 'smo_kernel.cpp'
    driver = build_root / 'thundersvm_smo_driver.cpp'
    shutil.copyfile(source, editable)
    shutil.copyfile(vendor_root / 'thundersvm_smo_driver.cpp', driver)
    editable.chmod(0o400)
    driver.chmod(0o400)
    compiler = shutil.which('g++')
    if compiler is None:
        raise NativeRuntimeError('native_build_failed')
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': str(work_root),
        'TMPDIR': str(work_root),
        'LC_ALL': 'C',
        'LANG': 'C',
        'OMP_NUM_THREADS': '1',
        'OMP_DYNAMIC': 'FALSE',
    }
    flags = [
        compiler,
        '-std=c++17',
        '-O3',
        '-march=x86-64-v3',
        '-fno-fast-math',
        '-fopenmp',
        '-pipe',
        f'-I{include_root}',
    ]
    participant = work_root / 'participant.bin'
    reference = work_root / 'reference.bin'
    participant_seconds = _compile(
        compiler, [*flags, str(editable), str(driver), '-o', str(participant)], build_root, participant, environment
    )
    reference_seconds = _compile(
        compiler,
        [*flags, '-DTHUNDERSVM_REFERENCE', str(driver), '-o', str(reference)],
        build_root,
        reference,
        environment,
    )
    return {
        'participant': participant,
        'reference': reference,
        'participant_source_sha256': digest(editable),
        'participant_compile_seconds': participant_seconds,
        'reference_compile_seconds': reference_seconds,
        'build_runtime_seconds': participant_seconds + reference_seconds,
    }


def _case_seed(case: dict[str, Any], profile: str) -> int:
    material = f'accelbench-pac-thundersvm-host-seed-v1|{profile}|{case["case_digest"]}|{case["input_variant"]}'.encode(
        'ascii'
    )
    return int.from_bytes(hashlib.sha256(material).digest()[:8], 'big') or 1


def _generate_input(reference: Path, case: dict[str, Any], profile: str, output: Path, timeout: int) -> str:
    command = [
        str(reference),
        '--generate-input',
        str(output),
        '--family',
        str(case['family']),
        '--size',
        str(case['size']),
        '--working-set',
        str(case['working_set']),
        '--repetitions',
        str(case['repetitions']),
        '--max-iter',
        str(case['max_iter']),
        '--seed',
        str(_case_seed(case, profile)),
    ]
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': str(output.parent),
        'TMPDIR': str(output.parent),
        'LC_ALL': 'C',
        'LANG': 'C',
        'OMP_NUM_THREADS': '1',
        'OMP_DYNAMIC': 'FALSE',
    }
    try:
        process = subprocess.run(
            command, cwd=output.parent, env=environment, capture_output=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeRuntimeError('native_run_failed') from error
    if process.returncode != 0 or process.stdout or process.stderr or not _regular(output, 512 * 1024 * 1024):
        raise NativeRuntimeError('native_run_failed')
    return digest(output)


def _execute(binary: Path, input_path: Path, cwd: Path, timeout: int) -> tuple[dict[str, Any], float]:
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': str(cwd),
        'TMPDIR': str(cwd),
        'LC_ALL': 'C',
        'LANG': 'C',
        'OMP_NUM_THREADS': '1',
        'OMP_DYNAMIC': 'FALSE',
    }
    started = time.monotonic()
    try:
        process = subprocess.run(
            [str(binary), '--input', str(input_path)],
            cwd=cwd,
            env=environment,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeRuntimeError('native_run_failed') from error
    elapsed = time.monotonic() - started
    if input_path.exists() or process.returncode != 0 or process.stderr or len(process.stdout.splitlines()) != 1:
        raise NativeRuntimeError('native_run_failed')
    try:
        result = _loads(process.stdout)
    except (json.JSONDecodeError, RecursionError, ValueError) as error:
        raise NativeRuntimeError('native_output_invalid') from error
    if not isinstance(result, dict) or set(result) != RESULT_KEYS:
        raise NativeRuntimeError('native_output_invalid')
    if type(result['sample_count']) is not int or result['sample_count'] <= 0:
        raise NativeRuntimeError('native_output_invalid')
    for key in RESULT_KEYS - {'sample_count'}:
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise NativeRuntimeError('native_output_invalid')
    if float(result['kernel_seconds']) < 0:
        raise NativeRuntimeError('native_output_invalid')
    return result, elapsed


def _equivalent(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    if actual['sample_count'] != expected['sample_count']:
        return False
    for key in RESULT_KEYS - {'kernel_seconds', 'sample_count'}:
        if abs(float(actual[key]) - float(expected[key])) > 1.0e-7 * max(1.0, abs(float(expected[key]))):
            return False
    return True


def _value_tuple(result: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(result[key] for key in sorted(RESULT_KEYS - {'kernel_seconds'}))


def run_cases(
    build: dict[str, Any],
    cases: list[dict[str, Any]],
    *,
    profile: str,
    run_root: Path,
    timeout: int = 1200,
) -> dict[str, Any]:
    # As with build_submission, native commands execute from per-case working
    # directories.  Normalize the run root while preserving lexical symlink
    # checks (Path.absolute() does not resolve links).
    run_root = run_root.absolute()
    if _has_symlink_boundary(run_root):
        raise NativeRuntimeError('run_root_invalid')
    run_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    participant = build['participant']
    reference = build['reference']
    rows: list[dict[str, Any]] = []
    aggregate = 0.0
    all_correct = True
    deterministic = True
    for index, case in enumerate(cases):
        material = run_root / f'material-{index:02d}'
        material.mkdir(mode=0o700)
        generated = material / 'host-input.bin'
        expanded_digest = _generate_input(reference, case, profile, generated, timeout)
        paths: dict[str, Path] = {}
        for role in ('reference', 'participant', 'replay'):
            role_root = run_root / f'case-{index:02d}-{role}'
            role_root.mkdir(mode=0o700)
            target = role_root / 'host-input.bin'
            shutil.copyfile(generated, target)
            target.chmod(0o400)
            paths[role] = target
        generated.unlink()
        expected, _ = _execute(reference, paths['reference'], paths['reference'].parent, timeout)
        actual, elapsed = _execute(participant, paths['participant'], paths['participant'].parent, timeout)
        replay, _ = _execute(participant, paths['replay'], paths['replay'].parent, timeout)
        correct = _equivalent(actual, expected)
        replay_ok = _value_tuple(replay) == _value_tuple(actual)
        aggregate += elapsed
        all_correct = all_correct and correct
        deterministic = deterministic and replay_ok
        rows.append(
            {
                'case_id': case['case_id'],
                'family': case['family'],
                'case_digest': case['case_digest'],
                'expanded_input_sha256': expanded_digest,
                'correct': correct,
                'deterministic_replay': replay_ok,
                'participant_seconds': elapsed,
            }
        )
    return {
        'case_count': len(rows),
        'case_family_count': len({case['family'] for case in cases}),
        'correct_case_count': sum(row['correct'] is True for row in rows),
        'all_cases_passed': all_correct,
        'deterministic_replay_passed': deterministic,
        'runtime_seconds': aggregate,
        'timing_source': 'host_monotonic_wall',
        'rows': rows,
    }
