#!/usr/bin/env python3
"""Self-contained public verifier for the MHM2 hash-kernel task.

The participant supplies exactly one ``src/hash_funcs.c`` file.  The host
freezes the archive, checks the exported ABI, links a static executable, and
runs eight generated public cases against an independent scalar reference.
The caller cannot select a profile, seed, case, baseline, or timing phase.
Private fixtures and formal scoring are intentionally absent from this tree.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import resource
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_DIR = SCRIPT_DIR.parents[1]
NATIVE_DIR = SCRIPT_DIR / 'native'
WORKSPACE_DIR = PACKAGE_DIR / 'environment' / 'workspace'
PUBLIC_FIXTURE = WORKSPACE_DIR / 'public_fixture.json'
EDITABLE_PATH = 'src/hash_funcs.c'


def _load_local_module(name: str, path: Path) -> Any:
    """Load a public helper by absolute path, independent of ``sys.path``."""

    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError('archive_contract_unavailable')
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous
        raise
    return module


_ARCHIVE_CONTRACT = _load_local_module('accelbench_mhm2_archive_contract', SCRIPT_DIR / 'archive_contract.py')
ArchiveLimits = _ARCHIVE_CONTRACT.ArchiveLimits
ArchiveRejected = _ARCHIVE_CONTRACT.ArchiveRejected
SecureArchiveIntake = _ARCHIVE_CONTRACT.SecureArchiveIntake
SubmissionLayoutPolicy = _ARCHIVE_CONTRACT.SubmissionLayoutPolicy

TASK_SLUG = 'mhm2_cpu'
VERIFIER_SCHEMA_VERSION = 'accelbench.verifier.v1'
PUBLIC_NOTE = (
    'Public-safe feedback only: hidden cases, reference values, and formal '
    'verifier details are not returned.'
)

EXPECTED_SUPPORT = {
    'hash_funcs.h': 'sha256:3d88a98719bd275e58ba4a9062141af25b3dddc83e0dadf12e8586e26d7e0356',
    'mhm2_hash_driver.c': 'sha256:27d310801f1df09fd8e94ff0d717c2c91512f80afc98a2baa858e086beb967b8',
}
STARTER_SHA256 = 'sha256:055f9037c0eca0560ee2c4864793920c9aeeba6153f9190b28731c795060c89c'
PUBLIC_FIXTURE_SHA256 = 'sha256:e6380e7638dadd6cd0c291d52521dcdae963aa66c3c7fd6693fcde16dd4e3775'
EXPECTED_SYMBOLS = frozenset(
    {
        'MurmurHash3_x64_128',
        'MurmurHash3_x64_32',
        'MurmurHash3_x64_64',
        'SuperFastHash',
        'fmix64',
        'murmur_hash2_32',
        'murmur_hash2_64',
        'rotl32',
        'rotl64',
    }
)
COMPILE_FLAGS = (
    '-O3',
    '-std=c11',
    '-march=x86-64-v3',
    '-fno-math-errno',
    '-pipe',
)
FAMILIES = {'murmur3_kmer_windows': 0, 'murmur2_read_chunks': 1}
MAX_FIXTURE_BYTES = 256 * 1024
MAX_STDOUT_BYTES = 4096
MAX_STDERR_BYTES = 4096
BUILD_TIMEOUT_SECONDS = 180
CASE_TIMEOUT_SECONDS = 300
REPLAY_COUNT = 2


class PublicEvaluationError(RuntimeError):
    """Finite, participant-safe error category."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            value.update(chunk)
    return f'sha256:{value.hexdigest()}'


def _safe_regular(path: Path, maximum: int) -> os.stat_result:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    except OSError as error:
        raise PublicEvaluationError('judge_contract_rejected') from error
    try:
        metadata = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > maximum:
        raise PublicEvaluationError('judge_contract_rejected')
    return metadata


def _canonical_case_digest(case: dict[str, Any]) -> str:
    payload = {key: value for key, value in case.items() if key not in {'case_id', 'case_digest'}}
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    return f'sha256:{hashlib.sha256(encoded).hexdigest()}'


def _load_public_cases() -> tuple[list[dict[str, Any]], str]:
    _safe_regular(PUBLIC_FIXTURE, MAX_FIXTURE_BYTES)
    if _digest(PUBLIC_FIXTURE) != PUBLIC_FIXTURE_SHA256:
        raise PublicEvaluationError('fixture_invalid')
    try:
        fixture = json.loads(PUBLIC_FIXTURE.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise PublicEvaluationError('fixture_invalid') from error
    if not isinstance(fixture, dict):
        raise PublicEvaluationError('fixture_invalid')
    if (
        fixture.get('schema_version') != 'accelbench.mhm2-hash-public-fixture.v1'
        or fixture.get('slug') != TASK_SLUG
        or fixture.get('profile') != 'public'
        or fixture.get('competition_material_used') is not False
        or fixture.get('arcticsynth_payload_used') is not False
        or fixture.get('reference_backend') != 'independent_scalar_mhm2_hash'
        or fixture.get('case_digest_algorithm')
        != 'sha256(canonical_case_without_case_id_or_case_digest)'
        or not isinstance(fixture.get('cases'), list)
        or len(fixture['cases']) != 8
    ):
        raise PublicEvaluationError('fixture_invalid')
    cases: list[dict[str, Any]] = []
    identifiers: set[str] = set()
    digests: set[str] = set()
    families: set[str] = set()
    for raw in fixture['cases']:
        if not isinstance(raw, dict):
            raise PublicEvaluationError('fixture_invalid')
        case = dict(raw)
        identifier = case.get('case_id')
        digest = case.get('case_digest')
        family = case.get('family')
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in identifiers
            or not isinstance(digest, str)
            or digest != _canonical_case_digest(case)
            or digest in digests
            or family not in FAMILIES
            or case.get('algorithm') != FAMILIES.get(str(family))
            or type(case.get('buffer_bytes')) is not int
            or not 4096 <= case['buffer_bytes'] <= 1 << 28
            or type(case.get('record_length')) is not int
            or not 8 <= case['record_length'] <= 4096
            or case['record_length'] > case['buffer_bytes']
            or type(case.get('stride')) is not int
            or not 8 <= case['stride'] <= 4096
            or case['stride'] % 8 != 0
            or type(case.get('repetitions')) is not int
            or not 1 <= case['repetitions'] <= 100_000
            or type(case.get('seed')) is not int
            or not 1 <= case['seed'] < 2**63
        ):
            raise PublicEvaluationError('fixture_invalid')
        identifiers.add(identifier)
        digests.add(digest)
        families.add(str(family))
        cases.append(case)
    if families != set(FAMILIES):
        raise PublicEvaluationError('fixture_invalid')
    return cases, _digest(PUBLIC_FIXTURE)


def _copy_regular(source: Path, destination: Path, maximum: int) -> None:
    metadata = _safe_regular(source, maximum)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    copied = 0
    try:
        with source.open('rb') as source_stream, destination.open('xb') as destination_stream:
            while chunk := source_stream.read(1024 * 1024):
                copied += len(chunk)
                if copied > maximum:
                    raise PublicEvaluationError('native_build_support_unavailable')
                destination_stream.write(chunk)
            destination_stream.flush()
            os.fsync(destination_stream.fileno())
    except (OSError, ValueError) as error:
        raise PublicEvaluationError('native_build_support_unavailable') from error
    if copied != metadata.st_size:
        raise PublicEvaluationError('native_build_support_unavailable')
    destination.chmod(0o400)


def _check_support() -> None:
    for name, expected in EXPECTED_SUPPORT.items():
        path = NATIVE_DIR / name
        _safe_regular(path, 4 * 1024 * 1024)
        if _digest(path) != expected:
            raise PublicEvaluationError('native_build_support_unavailable')


def _accept_archive(archive: Path, staging: Path) -> tuple[Path, str, SecureArchiveIntake, Any]:
    if archive.is_dir() or archive.is_symlink():
        raise PublicEvaluationError('archive_member_rejected')
    intake = SecureArchiveIntake(
        staging,
        limits=ArchiveLimits(
            max_archive_bytes=8 * 1024 * 1024,
            max_unpacked_bytes=32 * 1024 * 1024,
            max_file_bytes=512 * 1024,
            max_members=1,
            max_compression_ratio=100.0,
            max_staged_submissions=4,
        ),
        layout_policy=SubmissionLayoutPolicy(
            protected_paths=('tests', 'judge', 'private', 'baseline', 'task.toml', '.git'),
            editable_roots=(EDITABLE_PATH,),
        ),
    )
    try:
        stored = intake.accept(archive)
    except (ArchiveRejected, OSError, ValueError) as error:
        raise PublicEvaluationError('archive_member_rejected') from error
    observed: set[str] = set()
    try:
        for path in stored.extracted_root.rglob('*'):
            metadata = path.lstat()
            if stat.S_ISDIR(metadata.st_mode):
                continue
            if not stat.S_ISREG(metadata.st_mode):
                raise PublicEvaluationError('archive_member_rejected')
            observed.add(path.relative_to(stored.extracted_root).as_posix())
    except OSError as error:
        raise PublicEvaluationError('archive_member_rejected') from error
    if stored.file_count != 1 or observed != {EDITABLE_PATH}:
        raise PublicEvaluationError('archive_member_rejected')
    return stored.extracted_root / EDITABLE_PATH, stored.archive_digest, intake, stored


def _apply_limits() -> None:
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (CASE_TIMEOUT_SECONDS, CASE_TIMEOUT_SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (2 * 1024 * 1024 * 1024, 2 * 1024 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_FSIZE, (32 * 1024 * 1024, 32 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    except (OSError, ValueError):
        # The parent still enforces wall/output limits. Formal execution must
        # additionally attest provider cgroups.
        return


def _terminate(process: subprocess.Popen[bytes]) -> None:
    with suppress(OSError, ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=2)


def _run_command(
    command: list[str], *, cwd: Path, environment: dict[str, str], timeout: float
) -> tuple[int, bytes, bytes]:
    """Run with bounded pipes and keep draining the complete process group."""

    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
            preexec_fn=_apply_limits,
        )
    except OSError as error:
        raise PublicEvaluationError('native_run_failed') from error
    assert process.stdout is not None and process.stderr is not None
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ, 'stdout')
    selector.register(process.stderr, selectors.EVENT_READ, 'stderr')
    chunks = {'stdout': bytearray(), 'stderr': bytearray()}
    started = time.monotonic()
    overflow = False
    while selector.get_map():
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            _terminate(process)
            raise PublicEvaluationError('native_run_timeout')
        for key, _ in selector.select(min(0.1, remaining)):
            stream = key.fileobj
            try:
                data = stream.read(8192)
            except OSError:
                data = b''
            if not data:
                selector.unregister(stream)
                stream.close()
                continue
            bucket = chunks[key.data]
            bucket.extend(data)
            if len(bucket) > (MAX_STDOUT_BYTES if key.data == 'stdout' else MAX_STDERR_BYTES):
                overflow = True
                _terminate(process)
                selector.unregister(stream)
                stream.close()
                break
        if overflow:
            break
    try:
        returncode = process.wait(timeout=max(0.1, timeout - (time.monotonic() - started)))
    except subprocess.TimeoutExpired as error:
        _terminate(process)
        raise PublicEvaluationError('native_run_timeout') from error
    if overflow:
        raise PublicEvaluationError('native_output_invalid')
    return returncode, bytes(chunks['stdout']), bytes(chunks['stderr'])


def _compile(build_root: Path, editable: Path) -> tuple[Path, Path]:
    _check_support()
    if _digest(WORKSPACE_DIR / EDITABLE_PATH) != STARTER_SHA256:
        raise PublicEvaluationError('native_build_support_unavailable')
    compiler = Path('/usr/bin/gcc')
    nm = Path('/usr/bin/nm')
    readelf = Path('/usr/bin/readelf')
    if not compiler.is_file() or not nm.is_file() or not readelf.is_file():
        raise PublicEvaluationError('native_build_tool_unavailable')
    source_root = build_root / 'source' / 'src'
    source_root.mkdir(parents=True, mode=0o700)
    copied_editable = source_root / 'hash_funcs.c'
    header = source_root / 'hash_funcs.h'
    driver = build_root / 'mhm2_hash_driver.c'
    _copy_regular(editable, copied_editable, 512 * 1024)
    _copy_regular(NATIVE_DIR / 'hash_funcs.h', header, 4 * 1024 * 1024)
    _copy_regular(NATIVE_DIR / 'mhm2_hash_driver.c', driver, 4 * 1024 * 1024)
    home = build_root / 'home'
    temporary = build_root / 'tmp'
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': str(home),
        'TMPDIR': str(temporary),
        'LC_ALL': 'C',
        'LANG': 'C',
    }
    participant_object = build_root / 'participant_hash_funcs.o'
    participant = build_root / 'mhm2_hash_participant'
    reference = build_root / 'mhm2_hash_reference'

    def compile_checked(command: list[str]) -> None:
        try:
            result = subprocess.run(
                command,
                cwd=build_root,
                env=environment,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=BUILD_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise PublicEvaluationError('native_build_timeout') from error
        if result.returncode != 0 or len(result.stdout) + len(result.stderr) > MAX_STDERR_BYTES:
            raise PublicEvaluationError('native_build_failed')

    compile_checked(
        [
            str(compiler),
            *COMPILE_FLAGS,
            '-I',
            str(source_root),
            '-c',
            str(copied_editable),
            '-o',
            str(participant_object),
        ]
    )
    try:
        symbols = subprocess.run(
            [str(nm), '--format=posix', '-g', '--defined-only', str(participant_object)],
            cwd=build_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise PublicEvaluationError('native_symbol_validator_unavailable') from error
    names = {
        line.split()[0]
        for line in symbols.stdout.decode('ascii', errors='replace').splitlines()
        if line.split()
    }
    if symbols.returncode != 0 or names != EXPECTED_SYMBOLS:
        raise PublicEvaluationError('participant_symbol_surface_invalid')
    link_common = [str(compiler), *COMPILE_FLAGS, '-static', '-I', str(source_root)]
    compile_checked([*link_common, str(driver), str(participant_object), '-o', str(participant)])
    compile_checked([*link_common, '-DUSE_MHM2_REFERENCE', str(driver), '-o', str(reference)])
    for binary in (participant, reference):
        try:
            metadata = binary.lstat()
        except OSError as error:
            raise PublicEvaluationError('native_build_artifact_invalid') from error
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 32 * 1024 * 1024:
            raise PublicEvaluationError('native_build_artifact_invalid')
        binary.chmod(0o500)
        try:
            headers = subprocess.run(
                [str(readelf), '--program-headers', str(binary)],
                cwd=build_root,
                env=environment,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise PublicEvaluationError('native_static_validator_unavailable') from error
        if headers.returncode != 0 or b'INTERP' in headers.stdout:
            raise PublicEvaluationError('participant_binary_not_static')
    return participant, reference


def _arguments(case: dict[str, Any]) -> list[str]:
    return [
        str(case['algorithm']),
        str(case['buffer_bytes']),
        str(case['record_length']),
        str(case['stride']),
        str(case['repetitions']),
        str(case['seed']),
    ]


def _parse_output(stdout: bytes, stderr: bytes, returncode: int) -> tuple[int, ...]:
    if returncode != 0 or stderr or len(stdout) > MAX_STDOUT_BYTES or len(stdout.splitlines()) != 1:
        raise PublicEvaluationError('native_run_failed')
    try:
        fields = stdout.decode('ascii').split()
        values = tuple(int(value) for value in fields)
    except (UnicodeDecodeError, ValueError, OverflowError) as error:
        raise PublicEvaluationError('native_output_invalid') from error
    if len(values) != 6 or values[0] < 1 or any(value < 0 or value >= 2**64 for value in values):
        raise PublicEvaluationError('native_output_invalid')
    return values


def _execute(binary: Path, case: dict[str, Any], root: Path) -> tuple[tuple[int, ...], float]:
    root.mkdir(mode=0o700)
    sandbox = root / 'sandbox'
    sandbox.mkdir(mode=0o755)
    home, temporary, work = (sandbox / name for name in ('home', 'tmp', 'work'))
    for directory in (home, temporary, work):
        directory.mkdir(mode=0o700)
        try:
            os.chown(directory, 65534, 65534)
        except OSError as error:
            raise PublicEvaluationError('sandbox_unavailable') from error
    sandbox_binary = sandbox / 'participant'
    _copy_regular(binary, sandbox_binary, 32 * 1024 * 1024)
    sandbox_binary.chmod(0o555)
    unshare = Path('/usr/bin/unshare')
    if not unshare.is_file():
        raise PublicEvaluationError('sandbox_unavailable')
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': '/home',
        'TMPDIR': '/tmp',
        'LC_ALL': 'C',
        'LANG': 'C',
    }
    started = time.perf_counter()
    result = _run_command(
        [
            str(unshare),
            '--net',
            '--ipc',
            '--pid',
            '--fork',
            '--kill-child',
            f'--root={sandbox}',
            '--setgid=65534',
            '--setuid=65534',
            '/participant',
            *_arguments(case),
        ],
        cwd=root,
        environment=environment,
        timeout=CASE_TIMEOUT_SECONDS,
    )
    return _parse_output(result[1], result[2], result[0]), time.perf_counter() - started


def _failure(category: str) -> dict[str, Any]:
    return {
        'schema': 'accelbench.public-result.v2',
        'schema_version': VERIFIER_SCHEMA_VERSION,
        'task': TASK_SLUG,
        'metric_source': 'public_oj',
        'profile': 'public',
        'formal_status': 'certification_pending',
        'status': 'failed',
        'admissible': False,
        'correct': False,
        'case_count': 0,
        'unique_case_count': 0,
        'case_family_count': 0,
        'correct_case_count': 0,
        'deterministic_case_count': 0,
        'deterministic_replay_passed': False,
        'runtime_seconds': None,
        'submitted_runtime_seconds': None,
        'baseline_seconds': None,
        'baseline_runtime_seconds': None,
        'speedup': None,
        'correctness_reward': 0.0,
        'reward': 0.0,
        'failure_reason': category,
        'error_category': category,
        'hint': None,
        'submission_digest': None,
        'submission_sha256': None,
        'public_note': PUBLIC_NOTE,
        'metric_integrity_note': 'host_rejected_before_scoring',
        'diagnostics': {'participant_reported_metrics_trusted': False},
    }


def evaluate_archive(archive: Path) -> dict[str, Any]:
    """Evaluate one immutable archive using only the fixed public profile."""

    base = Path(tempfile.mkdtemp(prefix='accelbench-mhm2-public-'))
    stored = None
    intake = None
    try:
        cases, fixture_digest = _load_public_cases()
        editable, submission_digest, intake, stored = _accept_archive(archive, base / 'intake')
        build_root = base / 'build'
        build_root.mkdir(mode=0o700)
        participant, reference = _compile(build_root, editable)
        rows: list[tuple[bool, bool, float]] = []
        total_runtime = 0.0
        for index, case in enumerate(cases, 1):
            expected, _ = _execute(reference, case, base / f'case-{index:02d}-reference')
            observed, elapsed = _execute(participant, case, base / f'case-{index:02d}-primary')
            replay, _ = _execute(participant, case, base / f'case-{index:02d}-replay')
            rows.append((observed == expected, observed == replay, elapsed))
            total_runtime += elapsed
        correct_count = sum(correct for correct, _, _ in rows)
        deterministic_count = sum(deterministic for _, deterministic, _ in rows)
        correct = correct_count == len(rows) and deterministic_count == len(rows)
        return {
            'schema': 'accelbench.public-result.v2',
            'schema_version': VERIFIER_SCHEMA_VERSION,
            'task': TASK_SLUG,
            'metric_source': 'public_oj',
            'profile': 'public',
            'formal_status': 'certification_pending',
            'status': 'completed' if correct else 'failed',
            'admissible': True,
            'correct': correct,
            'case_count': len(rows),
            'unique_case_count': len(rows),
            'case_family_count': len(FAMILIES),
            'correct_case_count': correct_count,
            'deterministic_case_count': deterministic_count,
            'deterministic_replay_passed': deterministic_count == len(rows),
            'runtime_seconds': float(total_runtime),
            'submitted_runtime_seconds': None,
            'baseline_seconds': None,
            'baseline_runtime_seconds': None,
            'speedup': None,
            'correctness_reward': 1.0 if correct else 0.0,
            'reward': 0.0,
            'failure_reason': None if correct else 'correctness_mismatch',
            'error_category': None if correct else 'correctness_mismatch',
            'hint': (
                'Public MHM2 hash cases passed; reward remains zero until formal certification.'
                if correct
                else None
            ),
            'submission_digest': submission_digest,
            'submission_sha256': submission_digest.removeprefix('sha256:'),
            'public_note': PUBLIC_NOTE,
            'metric_integrity_note': 'host_computed_public_correctness_only',
            'diagnostics': {
                'fixture_sha256': fixture_digest,
                'case_replay_count': len(rows) * REPLAY_COUNT,
                'reference_and_replay_excluded_from_runtime': True,
                'participant_reported_metrics_trusted': False,
            },
        }
    except PublicEvaluationError as error:
        return _failure(error.category)
    except (OSError, ValueError, TypeError, RuntimeError):
        return _failure('public_evaluation_failed')
    finally:
        if intake is not None and stored is not None:
            with suppress(OSError, ValueError):
                intake.discard(stored)
        shutil.rmtree(base, ignore_errors=True)


def submit_public(solution_archive: Path) -> dict[str, Any]:
    return evaluate_archive(Path(solution_archive))
