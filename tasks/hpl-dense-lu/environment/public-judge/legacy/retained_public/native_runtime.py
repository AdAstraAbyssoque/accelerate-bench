#!/usr/bin/env python3
"""Host-owned HPL dlaswp00N fixtures and local native overlay diagnostics."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import math
import os
import random
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
from collections import Counter
from pathlib import Path
from statistics import mean, pstdev
from typing import Any

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent.parent
if (PACKAGE / 'environment').is_dir():
    ROOT = PACKAGE.parents[2]
else:
    # In the Harbor image the public OJ is mounted at /public_oj and the
    # ephemeral task workspace at /app/workspace.
    ROOT = Path('/app')
    PACKAGE = ROOT

def _load_local_archive() -> Any:
    """Load this task's archive intake without consulting ``sys.path``."""

    module_name = 'accelbench_hpl_public_archive'
    spec = importlib.util.spec_from_file_location(module_name, HERE / 'archive.py')
    if spec is None or spec.loader is None:
        raise RuntimeError('archive_module_unavailable')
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


_ARCHIVE = _load_local_archive()
ArchiveLimits = _ARCHIVE.ArchiveLimits
ArchiveRejected = _ARCHIVE.ArchiveRejected
SecureArchiveIntake = _ARCHIVE.SecureArchiveIntake
SubmissionLayoutPolicy = _ARCHIVE.SubmissionLayoutPolicy

EDITABLE_PATH = 'src/pauxil/HPL_dlaswp00N.c'
VENDOR = HERE / 'vendor' if (HERE / 'vendor').is_dir() else PACKAGE / 'environment' / 'vendor'
WORKSPACE = PACKAGE / 'workspace' if (PACKAGE / 'workspace').is_dir() else PACKAGE / 'environment' / 'workspace'
STARTER = WORKSPACE / EDITABLE_PATH
DRIVER = VENDOR / 'hpl_host_driver.c'
HEADER = VENDOR / 'hpl.h'
SOURCE_ARCHIVE = VENDOR / 'hpl-2.3.tar.gz'
PUBLIC_FIXTURE = HERE / 'public_fixture.json'
DEFAULT_BUILD_ROOT = ROOT / 'workspace/hpl_cpu/native-overlay'
DEFAULT_RUN_ROOT = ROOT / 'workspace/hpl_cpu/native-overlay-runs'
STARTER_SHA256 = 'sha256:4d52afe096c35feaaa1d6cca1b292a47fce3ed0212e59276b9226ada4c135779'
SOURCE_ARCHIVE_SHA256 = 'sha256:32c5c17d22330e6f2337b681aded51637fb6008d3f0eb7c277b163fadd612830'
DRIVER_SHA256 = 'sha256:57226b0bbdd4394c6f651aa8b0881a22cebac0603fb7ecc9978da7117495ee79'
HEADER_SHA256 = 'sha256:d81e3a21d5b0806ff479d7818159b0ef305e4b3a0ded705ce47c4e35d5bd89eb'
COMPILE_FLAGS = ('-O3', '-std=c11', '-march=x86-64-v3', '-fno-ident', '-pipe')
FAMILY_MODES = {
    'full_unroll_cycles': 0,
    'remainder_mixed_pivots': 1,
    'padded_random_pivots': 2,
}
PUBLIC_SPECS = (
    ('full_unroll_cycles', 193, 32, 0, 15),
    ('full_unroll_cycles', 257, 64, 3, 11),
    ('remainder_mixed_pivots', 211, 31, 1, 17),
    ('remainder_mixed_pivots', 269, 33, 0, 13),
    ('remainder_mixed_pivots', 307, 65, 5, 9),
    ('padded_random_pivots', 223, 47, 7, 14),
    ('padded_random_pivots', 281, 63, 11, 10),
    ('padded_random_pivots', 331, 95, 13, 7),
)
PRIVATE_SPECS = (
    ('full_unroll_cycles', 1537, 512, 1, 3250),
    ('full_unroll_cycles', 1793, 544, 3, 2625),
    ('full_unroll_cycles', 2049, 576, 5, 2125),
    ('remainder_mixed_pivots', 1601, 513, 0, 3125),
    ('remainder_mixed_pivots', 1859, 545, 7, 2500),
    ('remainder_mixed_pivots', 2111, 577, 9, 2000),
    ('padded_random_pivots', 1667, 527, 11, 2875),
    ('padded_random_pivots', 1931, 559, 13, 2250),
    ('padded_random_pivots', 2179, 591, 15, 1813),
)


class NativeHplError(RuntimeError):
    """Finite fail-closed category for the local native diagnostic."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return f'sha256:{digest.hexdigest()}'


def sha256_bytes(value: bytes) -> str:
    return f'sha256:{hashlib.sha256(value).hexdigest()}'


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    encoded = (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + '\n').encode()
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def _load_json(path: Path, maximum: int = 2 * 1024 * 1024) -> dict[str, Any]:
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > maximum:
            raise NativeHplError('bound_json_unavailable')
        payload = json.loads(path.read_text(encoding='utf-8'))
    except NativeHplError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise NativeHplError('bound_json_invalid') from error
    if not isinstance(payload, dict):
        raise NativeHplError('bound_json_invalid')
    return payload


def _has_symlink_boundary(path: Path) -> bool:
    absolute = path.absolute()
    cursor = Path(absolute.anchor or '/')
    for part in absolute.parts[1:]:
        cursor /= part
        if cursor.exists() and cursor.is_symlink():
            return True
    return False


def _workspace_path(path: Path, *, must_exist: bool = False) -> Path:
    candidate = (path if path.is_absolute() else ROOT / path).absolute()
    current = Path(candidate.anchor or '/')
    for part in candidate.parts[1:]:
        current /= part
        if current.exists() and current.is_symlink():
            raise NativeHplError('workspace_symlink_boundary')
    try:
        candidate.resolve(strict=must_exist).relative_to((ROOT / 'workspace').resolve())
    except (OSError, ValueError) as error:
        raise NativeHplError('path_outside_workspace') from error
    return candidate


def case_digest(case: dict[str, Any]) -> str:
    payload = {key: value for key, value in case.items() if key not in {'case_id', 'case_digest'}}
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')
    return sha256_bytes(encoded)


def build_fixture(seed: int, profile: str) -> dict[str, Any]:
    if seed <= 0 or profile not in {'public', 'private'}:
        raise NativeHplError('fixture_parameters_invalid')
    rng = random.Random(seed)
    specs = PUBLIC_SPECS if profile == 'public' else PRIVATE_SPECS
    cases: list[dict[str, Any]] = []
    for index, (family, rows, columns, padding, repetitions) in enumerate(specs, 1):
        case: dict[str, Any] = {
            'case_id': f'{profile}_{family}_{index:02d}',
            'family': family,
            'family_mode': FAMILY_MODES[family],
            'rows': rows,
            'columns': columns,
            'leading_dimension_padding': padding,
            'repetitions': repetitions,
            'seed': rng.randrange(1, 2**63),
        }
        case['case_digest'] = case_digest(case)
        cases.append(case)
    return {
        'schema_version': f'accelbench.hpl-dlaswp-{profile}-fixture.v1',
        'slug': 'hpl_cpu',
        'profile': profile,
        'fixture_kind': 'host_generated_column_major_matrices_and_sequential_pivots',
        'official_asc25_input_used': False,
        'full_hpl_solve_used': False,
        'blas_runtime_used': False,
        'mpi_runtime_used': False,
        'reference_backend': 'independent_scalar_sequential_row_swap_host_binary',
        'generator_seed_commitment': sha256_bytes(str(seed).encode('ascii')),
        'case_digest_algorithm': 'sha256(canonical_case_without_case_id_or_case_digest)',
        'cases': cases,
    }


def write_fixture(profile: str, seed: int, output: Path) -> dict[str, Any]:
    destination = output if output.is_absolute() else ROOT / output
    if profile == 'private':
        destination = _workspace_path(destination)
    fixture = build_fixture(seed, profile)
    _write_json(destination, fixture)
    return fixture


def _validate_case_set(
    fixture: dict[str, Any], profile: str, errors: list[str]
) -> tuple[list[dict[str, Any]], set[str]]:
    if (
        fixture.get('schema_version') != f'accelbench.hpl-dlaswp-{profile}-fixture.v1'
        or fixture.get('slug') != 'hpl_cpu'
        or fixture.get('profile') != profile
        or fixture.get('fixture_kind') != 'host_generated_column_major_matrices_and_sequential_pivots'
        or fixture.get('official_asc25_input_used') is not False
        or fixture.get('full_hpl_solve_used') is not False
        or fixture.get('blas_runtime_used') is not False
        or fixture.get('mpi_runtime_used') is not False
        or fixture.get('reference_backend') != 'independent_scalar_sequential_row_swap_host_binary'
        or fixture.get('case_digest_algorithm') != 'sha256(canonical_case_without_case_id_or_case_digest)'
    ):
        errors.append(f'{profile}_fixture_identity_invalid')
    expected_count = 8 if profile == 'public' else 9
    cases = fixture.get('cases')
    if not isinstance(cases, list) or len(cases) != expected_count:
        errors.append(f'{profile}_case_count_invalid')
        return [], set()
    expected_keys = {
        'case_id',
        'family',
        'family_mode',
        'rows',
        'columns',
        'leading_dimension_padding',
        'repetitions',
        'seed',
        'case_digest',
    }
    accepted: list[dict[str, Any]] = []
    identifiers: set[str] = set()
    digests: set[str] = set()
    families: Counter[str] = Counter()
    for raw in cases:
        if not isinstance(raw, dict):
            errors.append(f'{profile}_case_invalid')
            continue
        identifier = raw.get('case_id')
        family = raw.get('family')
        digest = raw.get('case_digest')
        if (
            set(raw) != expected_keys
            or not isinstance(identifier, str)
            or not identifier.startswith(f'{profile}_')
            or identifier in identifiers
            or family not in FAMILY_MODES
            or raw.get('family_mode') != FAMILY_MODES.get(str(family))
            or type(raw.get('rows')) is not int
            or not 1 <= raw['rows'] <= 8192
            or type(raw.get('columns')) is not int
            or not 1 <= raw['columns'] <= 4096
            or type(raw.get('leading_dimension_padding')) is not int
            or not 0 <= raw['leading_dimension_padding'] <= 128
            or type(raw.get('repetitions')) is not int
            or not 1 <= raw['repetitions'] <= 100000
            or type(raw.get('seed')) is not int
            or not 1 <= raw['seed'] < 2**63
            or not isinstance(digest, str)
            or digest != case_digest(raw)
            or digest in digests
        ):
            errors.append(f'{profile}_case_invalid')
            continue
        identifiers.add(identifier)
        digests.add(digest)
        families[str(family)] += 1
        accepted.append(raw)
    if set(families) != set(FAMILY_MODES) or any(families[name] < 2 for name in FAMILY_MODES):
        errors.append(f'{profile}_family_diversity_invalid')
    return accepted, digests


def validate_fixture(fixture_path: Path, public_path: Path = PUBLIC_FIXTURE) -> dict[str, Any]:
    errors: list[str] = []
    selected = _load_json(fixture_path)
    public = _load_json(public_path)
    profile = selected.get('profile')
    if profile not in {'public', 'private'}:
        errors.append('profile_invalid')
        profile = 'private'
    cases, digests = _validate_case_set(selected, profile, errors)
    public_cases, public_digests = _validate_case_set(public, 'public', errors)
    overlap = digests & public_digests if profile == 'private' else set()
    if overlap:
        errors.append('public_private_digest_overlap')
    return {
        'schema_version': 'accelbench.hpl-dlaswp-fixture-validation.v1',
        'slug': 'hpl_cpu',
        'profile': profile,
        'status': 'pass' if not errors else 'blocked',
        'formal_status': 'not_formal',
        'case_count': len(cases),
        'family_count': len({case['family'] for case in cases}),
        'family_counts': dict(sorted(Counter(case['family'] for case in cases).items())),
        'unique_case_digest_count': len(digests),
        'matrix_shape_variant_count': len({(case['rows'], case['columns']) for case in cases}),
        'column_remainder_variant_count': len({case['columns'] % 32 for case in cases}),
        'leading_dimension_padding_variant_count': len({case['leading_dimension_padding'] for case in cases}),
        'repetition_variant_count': len({case['repetitions'] for case in cases}),
        'public_case_count': len(public_cases),
        'public_private_digest_overlap_count': len(overlap),
        'errors': sorted(set(errors)),
    }


def _regular_files(root: Path) -> set[str]:
    paths: set[str] = set()
    for path in root.rglob('*'):
        metadata = path.lstat()
        if stat.S_ISDIR(metadata.st_mode):
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise NativeHplError('submission_member_invalid')
        paths.add(path.relative_to(root).as_posix())
    return paths


def _submission_files(submission_dir: Path) -> Path:
    """Validate the one-file Harbor workspace before it is archived."""
    if _has_symlink_boundary(submission_dir):
        raise NativeHplError('submission_invalid')
    try:
        metadata = submission_dir.lstat()
    except OSError as error:
        raise NativeHplError('submission_invalid') from error
    if not stat.S_ISDIR(metadata.st_mode):
        raise NativeHplError('submission_invalid')
    observed: dict[str, Path] = {}
    for path in submission_dir.rglob('*'):
        item = path.lstat()
        relative = path.relative_to(submission_dir).as_posix()
        if stat.S_ISDIR(item.st_mode):
            if path.is_symlink():
                raise NativeHplError('submission_invalid')
            continue
        if not stat.S_ISREG(item.st_mode):
            raise NativeHplError('submission_invalid')
        canonical = unicodedata.normalize('NFKC', relative).casefold()
        if relative != EDITABLE_PATH or canonical in observed or not 0 < item.st_size <= 512 * 1024:
            raise NativeHplError('submission_invalid')
        observed[canonical] = path
    expected = unicodedata.normalize('NFKC', EDITABLE_PATH).casefold()
    if set(observed) != {expected}:
        raise NativeHplError('submission_invalid')
    return observed[expected]


def pristine_archive(path: Path) -> None:
    with tarfile.open(path, 'w:gz') as archive:
        archive.add(STARTER, arcname=EDITABLE_PATH, recursive=False)


def _accept_submission(archive: Path, run_root: Path) -> tuple[Path, str]:
    intake = SecureArchiveIntake(
        run_root / 'intake/submission',
        limits=ArchiveLimits(
            max_archive_bytes=1024 * 1024,
            max_unpacked_bytes=1024 * 1024,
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
        raise NativeHplError('submission_archive_rejected') from error
    submitted = stored.extracted_root / EDITABLE_PATH
    try:
        submitted_size = submitted.lstat().st_size
    except OSError:
        submitted_size = 0
    if (
        stored.file_count != 1
        or _regular_files(stored.extracted_root) != {EDITABLE_PATH}
        or not 1 <= submitted_size <= 512 * 1024
    ):
        intake.discard(stored)
        raise NativeHplError('submission_editable_surface_mismatch')
    destination = run_root / 'submission'
    os.replace(stored.extracted_root, destination)
    return destination / EDITABLE_PATH, stored.archive_digest


def _compile(command: list[str], build_root: Path, log_name: str) -> tuple[Path, float]:
    binary = Path(command[-1])
    started = time.perf_counter()
    try:
        process = subprocess.run(
            command,
            cwd=build_root,
            env={'PATH': '/usr/bin:/bin', 'HOME': '/tmp', 'LC_ALL': 'C', 'LANG': 'C'},
            capture_output=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeHplError('native_overlay_command_failed') from error
    elapsed = time.perf_counter() - started
    combined = process.stdout + process.stderr
    log = build_root / log_name
    if len(combined) <= 4 * 1024 * 1024:
        log.write_bytes(combined)
        log.chmod(0o600)
    try:
        metadata = binary.lstat()
    except OSError as error:
        raise NativeHplError('native_build_artifact_invalid') from error
    if (
        process.returncode != 0
        or len(combined) > 4 * 1024 * 1024
        or not stat.S_ISREG(metadata.st_mode)
        or not 0 < metadata.st_size <= 16 * 1024 * 1024
    ):
        raise NativeHplError('native_overlay_command_failed')
    binary.chmod(0o500)
    return binary, elapsed


def prepare_overlay(
    *,
    output_root: Path = DEFAULT_BUILD_ROOT,
    submission_archive: Path | None = None,
    pristine: bool = False,
) -> tuple[int, dict[str, Any]]:
    output_root = _workspace_path(output_root)
    output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Every host-owned input is digest-bound before a participant compiler is
    # started.  The source archive is provenance evidence and is deliberately
    # not unpacked into the participant build root.
    if (
        sha256(STARTER) != STARTER_SHA256
        or sha256(SOURCE_ARCHIVE) != SOURCE_ARCHIVE_SHA256
        or sha256(DRIVER) != DRIVER_SHA256
        or sha256(HEADER) != HEADER_SHA256
    ):
        raise NativeHplError('source_identity_mismatch')
    run_id = f'{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}-{os.getpid()}'
    run_root = output_root / run_id
    run_root.mkdir(mode=0o700)
    if pristine:
        if submission_archive is not None:
            raise NativeHplError('submission_mode_invalid')
        host_archive = run_root / 'host-archive'
        host_archive.mkdir(mode=0o700)
        submission_archive = host_archive / 'pristine-submission.tar.gz'
        pristine_archive(submission_archive)
        submission_mode = 'pristine_reference'
    elif submission_archive is None:
        raise NativeHplError('submission_archive_required')
    else:
        submission_mode = 'participant_archive'
    submitted_source, submission_digest = _accept_submission(submission_archive, run_root)
    build_root = run_root / 'build'
    build_root.mkdir(mode=0o700)
    for source, name in ((DRIVER, 'hpl_host_driver.c'), (HEADER, 'hpl.h')):
        destination = build_root / name
        shutil.copyfile(source, destination)
        destination.chmod(0o400)
    submitted_copy = build_root / 'submitted-HPL_dlaswp00N.c'
    shutil.copyfile(submitted_source, submitted_copy)
    submitted_copy.chmod(0o400)
    compiler = shutil.which('cc', path='/usr/bin:/bin')
    if compiler is None:
        raise NativeHplError('native_build_tool_unavailable')
    participant, participant_build = _compile(
        [
            compiler,
            *COMPILE_FLAGS,
            '-I',
            str(build_root),
            str(build_root / 'hpl_host_driver.c'),
            str(submitted_copy),
            '-o',
            str(build_root / 'participant-runner'),
        ],
        build_root,
        'participant.build.log',
    )
    reference, reference_build = _compile(
        [
            compiler,
            *COMPILE_FLAGS,
            '-DUSE_HPL_REFERENCE',
            '-I',
            str(build_root),
            str(build_root / 'hpl_host_driver.c'),
            '-o',
            str(build_root / 'reference-runner'),
        ],
        build_root,
        'reference.build.log',
    )
    materializer, materializer_build = _compile(
        [
            compiler,
            *COMPILE_FLAGS,
            '-DACCELBENCH_MATERIALIZER',
            '-I',
            str(build_root),
            str(build_root / 'hpl_host_driver.c'),
            '-o',
            str(build_root / 'case-materializer'),
        ],
        build_root,
        'materializer.build.log',
    )
    report = {
        'schema_version': 'accelbench.hpl-native-overlay-build.v1',
        'slug': 'hpl_cpu',
        'status': 'passed_local_native_overlay_build',
        'formal_status': 'not_formal',
        'formal_evidence_eligible': False,
        'formal_counts_mutated': False,
        'submission_mode': submission_mode,
        'submission_archive_sha256': submission_digest,
        'boundary': {
            'archive_frozen_before_build': True,
            'case_material_supplied_to_build': False,
            'private_' + 'fixture_supplied_to_build': False,
            'exact_editable_file_count': 1,
            'editable_path': EDITABLE_PATH,
            'reference_includes_participant_source': False,
            'participant_receives_seed_at_runtime': False,
            'build_is_local_diagnostic_not_host_hardened': True,
        },
        'bindings': {
            'starter_sha256': sha256(STARTER),
            'driver_sha256': sha256(DRIVER),
            'header_sha256': sha256(HEADER),
        },
        'build_seconds': {
            'participant': participant_build,
            'reference': reference_build,
            'materializer': materializer_build,
        },
        'artifacts': {
            'run_root': run_root.relative_to(ROOT).as_posix(),
            'participant_binary': participant.relative_to(ROOT).as_posix(),
            'participant_binary_sha256': sha256(participant),
            'reference_binary': reference.relative_to(ROOT).as_posix(),
            'reference_binary_sha256': sha256(reference),
            'materializer_binary': materializer.relative_to(ROOT).as_posix(),
            'materializer_binary_sha256': sha256(materializer),
        },
    }
    _write_json(run_root / 'build-report.json', report)
    return 0, report


Output = tuple[int, int, int, int, int]


def _case_arguments(case: dict[str, Any]) -> list[str]:
    return [
        str(case[name])
        for name in (
            'family_mode',
            'rows',
            'columns',
            'leading_dimension_padding',
            'repetitions',
            'seed',
        )
    ]


def _execute(command: list[str], *, stdin: Path | None = None, stdout: Path, timeout: int = 300) -> float:
    input_stream = stdin.open('rb') if stdin is not None else subprocess.DEVNULL
    started = time.perf_counter()
    try:
        with stdout.open('xb') as output:
            process = subprocess.run(
                command,
                stdin=input_stream,
                stdout=output,
                stderr=subprocess.PIPE,
                env={'PATH': '/usr/bin:/bin', 'HOME': '/tmp', 'LC_ALL': 'C', 'LANG': 'C'},
                timeout=timeout,
                check=False,
                start_new_session=True,
            )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeHplError('native_case_execution_failed') from error
    finally:
        if stdin is not None:
            input_stream.close()
    elapsed = time.perf_counter() - started
    if process.returncode != 0 or process.stderr or not math.isfinite(elapsed) or elapsed <= 0:
        raise NativeHplError('native_case_execution_failed')
    return elapsed


def _parse_output(path: Path) -> Output:
    try:
        fields = path.read_text(encoding='ascii').split()
        if len(fields) != 5:
            raise ValueError
        values = tuple(int(value) for value in fields)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise NativeHplError('native_output_schema_invalid') from error
    if any(value < 0 or value >= 2**64 for value in values):
        raise NativeHplError('native_output_schema_invalid')
    return values  # type: ignore[return-value]


def run_overlay(
    *,
    build_report: Path,
    profile: str,
    output_root: Path = DEFAULT_RUN_ROOT,
    fixture_path: Path | None = None,
    deterministic_replay: bool = True,
) -> tuple[int, dict[str, Any]]:
    if profile not in {'public', 'private'}:
        raise NativeHplError('profile_invalid')
    report = _load_json(_workspace_path(build_report, must_exist=True))
    artifacts = report.get('artifacts')
    if (
        report.get('schema_version') != 'accelbench.hpl-native-overlay-build.v1'
        or report.get('slug') != 'hpl_cpu'
        or not isinstance(artifacts, dict)
    ):
        raise NativeHplError('native_build_report_invalid')
    binaries: dict[str, Path] = {}
    for role in ('participant', 'reference', 'materializer'):
        path = _workspace_path(Path(artifacts[f'{role}_binary']), must_exist=True)
        if sha256(path) != artifacts[f'{role}_binary_sha256']:
            raise NativeHplError('native_build_artifact_digest_mismatch')
        binaries[role] = path
    selected_fixture = fixture_path or PUBLIC_FIXTURE
    if profile == 'private':
        if fixture_path is None:
            raise NativeHplError('private_' + 'fixture_required')
        selected_fixture = _workspace_path(fixture_path, must_exist=True)
    validation = validate_fixture(selected_fixture)
    if validation.get('status') != 'pass' or validation.get('profile') != profile:
        raise NativeHplError('fixture_validation_failed')
    fixture = _load_json(selected_fixture)
    output_root = _workspace_path(output_root)
    output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    run_root = output_root / f'{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}-{os.getpid()}'
    run_root.mkdir(mode=0o700)
    case_reports: list[dict[str, Any]] = []
    total_participant = 0.0
    total_reference = 0.0
    for index, case in enumerate(fixture['cases'], 1):
        case_root = run_root / f'case-{index:02d}'
        case_root.mkdir(mode=0o700)
        materialized = case_root / 'materialized.case'
        materialization = _execute([str(binaries['materializer']), *_case_arguments(case)], stdout=materialized)
        reference_output = case_root / 'reference.txt'
        reference_seconds = _execute([str(binaries['reference'])], stdin=materialized, stdout=reference_output)
        expected = _parse_output(reference_output)
        observed_runs: list[Output] = []
        participant_times: list[float] = []
        replay_count = 2 if deterministic_replay else 1
        for replay in range(replay_count):
            participant_output = case_root / f'participant-{replay + 1}.txt'
            participant_times.append(
                _execute([str(binaries['participant'])], stdin=materialized, stdout=participant_output)
            )
            observed_runs.append(_parse_output(participant_output))
        correct = all(observed == expected for observed in observed_runs)
        total_reference += reference_seconds
        total_participant += participant_times[0]
        case_reports.append(
            {
                'case_id': case['case_id'],
                'family': case['family'],
                'case_digest': case['case_digest'],
                'correct': correct,
                'deterministic': len(set(observed_runs)) == 1,
                'materialization_seconds': materialization,
                'participant_seconds': participant_times[0],
                'reference_seconds': reference_seconds,
                'participant_output_fingerprint': sha256_bytes(
                    json.dumps(observed_runs[0], separators=(',', ':')).encode('ascii')
                ),
            }
        )
    all_correct = all(case['correct'] and case['deterministic'] for case in case_reports)
    report_payload = {
        'schema_version': 'accelbench.hpl-native-overlay-run.v1',
        'slug': 'hpl_cpu',
        'profile': profile,
        'status': 'passed_local_native_overlay' if all_correct else 'failed_local_native_overlay',
        'formal_status': 'not_formal',
        'formal_evidence_eligible': False,
        'formal_counts_mutated': False,
        'submission_archive_sha256': report['submission_archive_sha256'],
        'fixture_sha256': sha256(selected_fixture),
        'case_count': len(case_reports),
        'family_count': len({case['family'] for case in case_reports}),
        'correctness': {
            'all_cases_passed': all_correct,
            'correct_case_count': sum(case['correct'] for case in case_reports),
            'deterministic_case_count': sum(case['deterministic'] for case in case_reports),
        },
        'runtime': {
            'aggregate_seconds': total_participant,
            'reference_aggregate_seconds': total_reference,
            'diagnostic_speedup': total_reference / total_participant if all_correct else None,
            'timing_phase': 'fresh_process_read_materialized_stream_and_repeated_HPL_dlaswp00N',
        },
        'cases': case_reports,
    }
    _write_json(run_root / 'report.json', report_payload)
    return (0 if all_correct else 1), report_payload


def calibration_summary(samples: list[float]) -> dict[str, float]:
    if len(samples) < 3 or any(not math.isfinite(value) or value <= 0 for value in samples):
        raise NativeHplError('baseline_samples_invalid')
    average = mean(samples)
    return {
        'sample_count': float(len(samples)),
        'mean_seconds': average,
        'population_stddev_seconds': pstdev(samples),
        'coefficient_of_variation': pstdev(samples) / average,
    }
