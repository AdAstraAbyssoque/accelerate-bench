#!/usr/bin/env python3
"""Self-contained public verifier for the GPAW finite-difference kernel.

The verifier intentionally keeps all host support in this package.  It freezes
one archive, builds the submitted ``fd.c`` against a locked ABI, and runs the
same public cases through a trusted reference and two fresh participant
replays.  No profile, seed, baseline, or timing selector is accepted from the
caller.  Private fixtures and formal scoring are owned by the provider-side
runner and are not present here.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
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
EDITABLE_PATH = 'c/bmgs/fd.c'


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


_ARCHIVE_CONTRACT = _load_local_module('accelbench_gpaw_archive_contract', SCRIPT_DIR / 'archive_contract.py')
ArchiveLimits = _ARCHIVE_CONTRACT.ArchiveLimits
ArchiveRejected = _ARCHIVE_CONTRACT.ArchiveRejected
SecureArchiveIntake = _ARCHIVE_CONTRACT.SecureArchiveIntake
SubmissionLayoutPolicy = _ARCHIVE_CONTRACT.SubmissionLayoutPolicy

TASK_SLUG = 'gpaw_cpu'
VERIFIER_SCHEMA_VERSION = 'accelbench.verifier.v1'
PUBLIC_NOTE = 'Public-safe feedback only: hidden cases, reference values, and formal verifier details are not returned.'

EXPECTED_SUPPORT = {
    'bmgs.h': 'sha256:ddff68b70c0a4635d888f0fcc69d6d3a5aba5e8419dc7de61b67c068d6947034',
    'extensions.h': 'sha256:06cfd3247189cdc77aff222a2a84bdb062b2c8356ece21d176eb9ced1a458948',
    'gpaw_fd_driver.c': 'sha256:4b2ed71970780bb096cce128c120b9ccb0cb411c759a1efb2ca3d4e8f9eefbd6',
    'gpaw_fd_casegen.c': 'sha256:19a02532c0e22a489d045e3e5fec0209f9cff985d1bf05db119f00358b359d67',
}
STARTER_SHA256 = 'sha256:5b3127eafb3d415e200051a75d1c91e5dc3dbb56f09d46d0ebb332c0a1cc3cab'

COMPILE_FLAGS = (
    '-O3',
    '-std=c11',
    '-fopenmp',
    '-march=x86-64-v3',
    '-fno-math-errno',
    '-pipe',
)
MAX_FIXTURE_BYTES = 256 * 1024
MAX_STDOUT_BYTES = 4096
MAX_STDERR_BYTES = 4096
MAX_PAYLOAD_BYTES = 128 * 1024 * 1024
BUILD_TIMEOUT_SECONDS = 180
CASE_TIMEOUT_SECONDS = 300
REPLAY_COUNT = 2
FAMILIES = frozenset({'laplace_density', 'directional_gradient'})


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
    try:
        fixture = json.loads(PUBLIC_FIXTURE.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise PublicEvaluationError('fixture_invalid') from error
    if not isinstance(fixture, dict):
        raise PublicEvaluationError('fixture_invalid')
    if (
        fixture.get('schema_version') != 'accelbench.gpaw-fd-public-fixture.v1'
        or fixture.get('slug') != TASK_SLUG
        or fixture.get('profile') != 'public'
        or fixture.get('competition_material_used') is not False
        or fixture.get('paw_setup_used') is not False
        or fixture.get('reference_backend') != 'independent_scalar_gpaw_fd'
        or fixture.get('case_digest_algorithm') != 'sha256(canonical_case_without_case_id_or_case_digest)'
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
        dimensions = case.get('dimensions')
        spacing = case.get('spacing')
        operator = case.get('operator')
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in identifiers
            or not isinstance(digest, str)
            or digest != _canonical_case_digest(case)
            or digest in digests
            or family not in FAMILIES
            or operator not in {'laplace', 'gradient'}
            or not isinstance(dimensions, list)
            or len(dimensions) != 3
            or any(type(value) is not int or not 12 <= value <= 192 for value in dimensions)
            or not isinstance(spacing, list)
            or len(spacing) != 3
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or not 0.1 <= float(value) <= 1.5
                for value in spacing
            )
            or type(case.get('order')) is not int
            or case['order'] not in {3, 5, 7, 9}
            or type(case.get('direction')) is not int
            or case['direction'] not in {0, 1, 2}
            or type(case.get('repetitions')) is not int
            or not 1 <= case['repetitions'] <= 20_000
            or type(case.get('seed')) is not int
            or not 1 <= case['seed'] < 2**63
            or isinstance(case.get('scale'), bool)
            or not isinstance(case.get('scale'), (int, float))
            or not math.isfinite(float(case['scale']))
            or not 0.01 <= abs(float(case['scale'])) <= 4.0
        ):
            raise PublicEvaluationError('fixture_invalid')
        if (family == 'laplace_density') != (operator == 'laplace'):
            raise PublicEvaluationError('fixture_invalid')
        if operator == 'gradient' and case['order'] != 3:
            raise PublicEvaluationError('fixture_invalid')
        identifiers.add(identifier)
        digests.add(digest)
        families.add(family)
        cases.append(case)
    if families != set(FAMILIES):
        raise PublicEvaluationError('fixture_invalid')
    return cases, _digest(PUBLIC_FIXTURE)


def _copy_regular(source: Path, destination: Path, maximum: int) -> None:
    metadata = _safe_regular(source, maximum)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with source.open('rb') as source_stream, destination.open('xb') as destination_stream:
            copied = 0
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


def _run_command(
    command: list[str], *, cwd: Path, environment: dict[str, str], timeout: float
) -> tuple[int, bytes, bytes]:
    """Run a command with bounded pipes and a drained process group."""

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
            preexec_fn=lambda: _apply_limits(),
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


def _apply_limits() -> None:
    """Apply conservative limits before an untrusted participant starts."""

    try:
        resource.setrlimit(resource.RLIMIT_CPU, (CASE_TIMEOUT_SECONDS, CASE_TIMEOUT_SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (2 * 1024 * 1024 * 1024, 2 * 1024 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_PAYLOAD_BYTES, MAX_PAYLOAD_BYTES))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    except (OSError, ValueError):
        # The parent still enforces a wall timeout and output bound.  A
        # provider sandbox must additionally attest cgroup limits.
        return


def _terminate(process: subprocess.Popen[bytes]) -> None:
    with suppress(OSError, ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=2)


def _compile(build_root: Path, editable: Path) -> tuple[Path, Path, Path]:
    _check_support()
    compiler = '/usr/bin/gcc'
    if not Path(compiler).is_file():
        raise PublicEvaluationError('native_build_tool_unavailable')
    include_root = build_root / 'source' / 'c' / 'bmgs'
    include_root.mkdir(parents=True, mode=0o700)
    copied_editable = include_root / 'fd.c'
    _copy_regular(editable, copied_editable, 512 * 1024)
    _copy_regular(NATIVE_DIR / 'bmgs.h', include_root / 'bmgs.h', 4 * 1024 * 1024)
    _copy_regular(NATIVE_DIR / 'extensions.h', include_root.parent / 'extensions.h', 4 * 1024 * 1024)
    driver = build_root / 'gpaw_fd_driver.c'
    casegen_source = build_root / 'gpaw_fd_casegen.c'
    _copy_regular(NATIVE_DIR / 'gpaw_fd_driver.c', driver, 4 * 1024 * 1024)
    _copy_regular(NATIVE_DIR / 'gpaw_fd_casegen.c', casegen_source, 4 * 1024 * 1024)
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': str(build_root / 'home'),
        'TMPDIR': str(build_root / 'tmp'),
        'LC_ALL': 'C',
        'LANG': 'C',
        'OMP_NUM_THREADS': '1',
        'OMP_DYNAMIC': 'FALSE',
        'PYTHONNOUSERSITE': '1',
    }
    (build_root / 'home').mkdir(mode=0o700)
    (build_root / 'tmp').mkdir(mode=0o700)
    participant_object = build_root / 'participant_fd.o'
    participant = build_root / 'gpaw_fd_participant'
    reference = build_root / 'gpaw_fd_reference'
    case_generator = build_root / 'gpaw_fd_casegen'
    try:
        compile_participant = [
            compiler,
            *COMPILE_FLAGS,
            '-I',
            str(include_root),
            '-c',
            str(copied_editable),
            '-o',
            str(participant_object),
        ]
        result = subprocess.run(
            compile_participant,
            cwd=build_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0 or len(result.stdout) + len(result.stderr) > MAX_STDERR_BYTES:
            raise PublicEvaluationError('native_build_failed')
        nm = '/usr/bin/nm'
        if not Path(nm).is_file():
            raise PublicEvaluationError('native_symbol_validator_unavailable')
        symbols = subprocess.run(
            [nm, '--format=posix', '-g', '--defined-only', str(participant_object)],
            cwd=build_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
        )
        names = {
            line.split()[0] for line in symbols.stdout.decode('ascii', errors='replace').splitlines() if line.split()
        }
        if symbols.returncode != 0 or names != {'bmgs_fd'}:
            raise PublicEvaluationError('participant_symbol_surface_invalid')
        link_common = [compiler, *COMPILE_FLAGS, '-I', str(include_root)]
        result = subprocess.run(
            [*link_common, str(driver), str(participant_object), '-lm', '-static', '-o', str(participant)],
            cwd=build_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0 or len(result.stdout) + len(result.stderr) > MAX_STDERR_BYTES:
            raise PublicEvaluationError('native_build_failed')
        result = subprocess.run(
            [*link_common, '-DUSE_GPAW_REFERENCE', str(driver), '-lm', '-static', '-o', str(reference)],
            cwd=build_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0 or len(result.stdout) + len(result.stderr) > MAX_STDERR_BYTES:
            raise PublicEvaluationError('native_build_failed')
        result = subprocess.run(
            [compiler, *COMPILE_FLAGS, '-I', str(include_root), str(casegen_source), '-lm', '-o', str(case_generator)],
            cwd=build_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=BUILD_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0 or len(result.stdout) + len(result.stderr) > MAX_STDERR_BYTES:
            raise PublicEvaluationError('native_case_generator_build_failed')
    except subprocess.TimeoutExpired as error:
        raise PublicEvaluationError('native_build_timeout') from error
    for binary in (participant, reference, case_generator):
        try:
            metadata = binary.lstat()
        except OSError as error:
            raise PublicEvaluationError('native_build_artifact_invalid') from error
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 32 * 1024 * 1024:
            raise PublicEvaluationError('native_build_artifact_invalid')
        binary.chmod(0o500)
    readelf = '/usr/bin/readelf'
    if not Path(readelf).is_file():
        raise PublicEvaluationError('native_static_validator_unavailable')
    for binary in (participant, reference):
        headers = subprocess.run(
            [readelf, '--program-headers', str(binary)],
            cwd=build_root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if headers.returncode != 0 or b'INTERP' in headers.stdout:
            raise PublicEvaluationError('participant_binary_not_static')
    return participant, reference, case_generator


def _materialize_payload(case_generator: Path, path: Path, case: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    arguments = [
        str(case_generator),
        str(path),
        '0' if case['operator'] == 'laplace' else '1',
        str(case['order']),
        str(case['direction']),
        *(str(value) for value in case['dimensions']),
        *(repr(float(value)) for value in case['spacing']),
        repr(float(case['scale'])),
        str(case['repetitions']),
        str(case['seed']),
    ]
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': '/nonexistent',
        'TMPDIR': str(path.parent),
        'LC_ALL': 'C',
        'LANG': 'C',
        'OMP_NUM_THREADS': '1',
        'OMP_DYNAMIC': 'FALSE',
    }
    try:
        result = subprocess.run(
            arguments,
            cwd=path.parent,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=CASE_TIMEOUT_SECONDS,
            check=False,
            start_new_session=True,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PublicEvaluationError('host_case_generation_failed') from error
    if result.returncode != 0 or result.stdout or result.stderr:
        raise PublicEvaluationError('host_case_generation_failed')
    try:
        metadata = path.lstat()
    except OSError as error:
        raise PublicEvaluationError('host_case_generation_failed') from error
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size <= 0 or metadata.st_size > MAX_PAYLOAD_BYTES:
        raise PublicEvaluationError('host_case_generation_failed')
    path.chmod(0o400)
    try:
        os.chown(path, 65534, 65534)
    except OSError as error:
        raise PublicEvaluationError('sandbox_unavailable') from error


def _parse_output(stdout: bytes, stderr: bytes, returncode: int) -> tuple[int, tuple[float, ...]]:
    if returncode != 0 or stderr or len(stdout) > MAX_STDOUT_BYTES or len(stdout.splitlines()) != 1:
        raise PublicEvaluationError('native_run_failed')
    try:
        fields = stdout.decode('ascii').split()
        count = int(fields[0])
        values = tuple(float(value) for value in fields[1:])
    except (UnicodeDecodeError, ValueError, OverflowError, IndexError) as error:
        raise PublicEvaluationError('native_output_invalid') from error
    if len(fields) != 6 or count < 1 or any(not math.isfinite(value) for value in values):
        raise PublicEvaluationError('native_output_invalid')
    return count, values


def _execute(
    binary: Path, case_generator: Path, case: dict[str, Any], root: Path
) -> tuple[tuple[int, tuple[float, ...]], float]:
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
    payload = work / 'input.bin'
    _materialize_payload(case_generator, payload, case)
    unshare = Path('/usr/bin/unshare')
    if not unshare.is_file():
        raise PublicEvaluationError('sandbox_unavailable')
    environment = {
        'PATH': '/usr/bin:/bin',
        'HOME': '/home',
        'TMPDIR': '/tmp',
        'LC_ALL': 'C',
        'LANG': 'C',
        'OMP_NUM_THREADS': '1',
        'OMP_DYNAMIC': 'FALSE',
        'PYTHONNOUSERSITE': '1',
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
            '/work/input.bin',
        ],
        cwd=root,
        environment=environment,
        timeout=CASE_TIMEOUT_SECONDS,
    )
    if payload.exists():
        raise PublicEvaluationError('opaque_case_input_not_removed')
    return _parse_output(result[1], result[2], result[0]), time.perf_counter() - started


def _close(observed: tuple[int, tuple[float, ...]], expected: tuple[int, tuple[float, ...]]) -> bool:
    if observed[0] != expected[0] or len(observed[1]) != 5 or len(expected[1]) != 5:
        return False
    return all(
        abs(value - target) <= 1e-9 + 5e-10 * max(1.0, abs(target))
        for value, target in zip(observed[1], expected[1], strict=True)
    )


def evaluate_archive(archive: Path) -> dict[str, Any]:
    """Evaluate one archive using only the fixed public profile."""

    base = Path(tempfile.mkdtemp(prefix='accelbench-gpaw-public-'))
    stored = None
    intake = None
    try:
        cases, fixture_digest = _load_public_cases()
        editable, submission_digest, intake, stored = _accept_archive(archive, base / 'intake')
        build_root = base / 'build'
        build_root.mkdir(mode=0o700)
        participant, reference, case_generator = _compile(build_root, editable)
        rows: list[tuple[bool, bool, float]] = []
        total_runtime = 0.0
        for index, case in enumerate(cases, 1):
            expected, _ = _execute(reference, case_generator, case, base / f'case-{index:02d}-reference')
            observed, elapsed = _execute(participant, case_generator, case, base / f'case-{index:02d}-primary')
            replay, _ = _execute(participant, case_generator, case, base / f'case-{index:02d}-replay')
            rows.append((_close(observed, expected), observed == replay, elapsed))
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
            'hint': 'Public GPAW finite-difference cases passed; reward remains zero until formal certification.'
            if correct
            else None,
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
            'failure_reason': error.category,
            'error_category': error.category,
            'hint': None,
            'submission_digest': None,
            'submission_sha256': None,
            'public_note': PUBLIC_NOTE,
            'metric_integrity_note': 'host_rejected_before_scoring',
            'diagnostics': {'participant_reported_metrics_trusted': False},
        }
    except (OSError, ValueError, TypeError, RuntimeError):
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
            'failure_reason': 'public_evaluation_failed',
            'error_category': 'public_evaluation_failed',
            'hint': None,
            'submission_digest': None,
            'submission_sha256': None,
            'public_note': PUBLIC_NOTE,
            'metric_integrity_note': 'host_rejected_before_scoring',
            'diagnostics': {'participant_reported_metrics_trusted': False},
        }
    finally:
        if intake is not None and stored is not None:
            with suppress(OSError, ValueError):
                intake.discard(stored)
        shutil.rmtree(base, ignore_errors=True)


def submit_public(solution_archive: Path) -> dict[str, Any]:
    return evaluate_archive(Path(solution_archive))
