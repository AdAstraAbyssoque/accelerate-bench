"""Self-contained native runtime for the active MrBayes CPU task.

The only participant-controlled files are the two likelihood sources.  This
module owns source extraction, compilation, fixture validation, execution and
semantic output checks.  It deliberately returns aggregate measurements; the
caller applies the public verifier schema and never trusts participant output.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import tarfile
import time
import unicodedata
from pathlib import Path
from typing import Any

PUBLIC_ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCE_ARCHIVE = Path('/opt/accelbench/mrbayes-3.2.7.tar.gz')
SOURCE_REVISION = '8819c865c3123f94467e4ca7af4467b31fdf230d'
SOURCE_ARCHIVE_SHA256 = 'sha256:eefe280b1c90013b53f38ea56e17de3889466226132de8e01e15a0f4bd68321d'
SOURCE_LICENSE_SHA256 = 'sha256:8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903'
EDITABLE_PATHS = ('src/likelihood.c', 'src/likelihood.h')
FAMILIES = {'nucleotide_phylogeny', 'amino_acid_or_mixed_model'}
REQUIRED_OUTPUTS = (
    '.con.tre',
    '.mcmc',
    '.pstat',
    '.run1.p',
    '.run1.t',
    '.run2.p',
    '.run2.t',
    '.tstat',
)
CASE_FIELDS = {
    'case_id',
    'family',
    'nexus_file',
    'datatype',
    'ntax',
    'nchar',
    'model',
    'chain_configuration',
    'competition_material_used',
    'generator_case_index',
    'nexus_sha256',
    'case_digest',
}
EXPECTED_FIXTURE_FIELDS = {
    'schema_version',
    'profile',
    'fixture_kind',
    'generator',
    'generator_version',
    'competition_material_used',
    'network_used',
    'case_digest_algorithm',
    'cases',
}
EXPECTED_REFERENCE_FIELDS = {
    'schema_version',
    'slug',
    'source_revision',
    'public_fixture_sha256',
    'case_count',
    'case_family_count',
    'case_output_digests',
}
MAX_SOURCE_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_SOURCE_UNPACKED_BYTES = 128 * 1024 * 1024
MAX_SOURCE_FILE_BYTES = 24 * 1024 * 1024
MAX_SOURCE_MEMBERS = 512
MAX_SUBMISSION_FILE_BYTES = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 32 * 1024 * 1024
MAX_LOG_BYTES = 8 * 1024 * 1024
GENERATION_RE = re.compile(r'^\s*(\d+)(?:\s|$)')
SHA256_RE = re.compile(r'^sha256:[0-9a-f]{64}$')


class NativeRuntimeError(RuntimeError):
    """Finite fail-closed category used by the public and host judges."""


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
    cursor = Path(absolute.anchor or '/')
    for part in absolute.parts[1:]:
        cursor /= part
        try:
            if cursor.is_symlink():
                return True
        except OSError:
            return True
    return False


def _regular(path: Path, maximum: int, *, allow_empty: bool = False) -> bool:
    if _has_symlink_boundary(path):
        return False
    try:
        metadata = path.lstat()
    except OSError:
        return False
    lower = 0 if allow_empty else 1
    return stat.S_ISREG(metadata.st_mode) and lower <= metadata.st_size <= maximum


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


def _safe_relative(name: str, *, require_prefix: str | None = None) -> str:
    if not isinstance(name, str) or not name or '\x00' in name or '\\' in name:
        raise NativeRuntimeError('source_archive_invalid')
    if name.startswith('/') or name.startswith('../') or '/..' in name:
        raise NativeRuntimeError('source_archive_invalid')
    parts = name.split('/')
    if any(part in {'', '.', '..'} for part in parts):
        raise NativeRuntimeError('source_archive_invalid')
    normalized = '/'.join(parts)
    if normalized != name:
        raise NativeRuntimeError('source_archive_invalid')
    if require_prefix is not None and name != require_prefix.rstrip('/') and not name.startswith(require_prefix):
        raise NativeRuntimeError('source_archive_invalid')
    return name


def _canonical_name(name: str) -> str:
    return unicodedata.normalize('NFKC', name).casefold()


def _mkdir_safe(path: Path) -> None:
    if _has_symlink_boundary(path):
        raise NativeRuntimeError('source_archive_invalid')
    if path.exists():
        if not path.is_dir() or path.is_symlink():
            raise NativeRuntimeError('source_archive_invalid')
        return
    path.mkdir(parents=True, exist_ok=False, mode=0o700)


def extract_source(archive_path: Path, destination: Path) -> Path:
    """Verify and safely extract the pinned source archive.

    The archive is trusted only by digest, while its member layout is still
    checked to keep the same fail-closed boundary when the image is rebuilt.
    """

    archive_path = archive_path.absolute()
    destination = destination.absolute()
    if not _regular(archive_path, MAX_SOURCE_ARCHIVE_BYTES):
        raise NativeRuntimeError('source_archive_invalid')
    if digest(archive_path) != SOURCE_ARCHIVE_SHA256:
        raise NativeRuntimeError('source_identity_mismatch')
    if _has_symlink_boundary(destination) or destination.exists():
        if destination.exists() and destination.is_dir() and not any(destination.iterdir()):
            pass
        else:
            raise NativeRuntimeError('source_archive_destination_invalid')
    _mkdir_safe(destination)
    try:
        with tarfile.open(archive_path, mode='r:*') as archive:
            members = archive.getmembers()
            if not 1 <= len(members) <= MAX_SOURCE_MEMBERS:
                raise NativeRuntimeError('source_archive_invalid')
            seen: set[str] = set()
            canonical: set[str] = set()
            unpacked = 0
            for member in members:
                is_directory = member.isdir()
                raw_name = member.name[:-1] if is_directory and member.name.endswith('/') else member.name
                name = _safe_relative(raw_name, require_prefix='mrbayes/')
                canonical_name = _canonical_name(name)
                if name in seen or canonical_name in canonical:
                    raise NativeRuntimeError('source_archive_invalid')
                seen.add(name)
                canonical.add(canonical_name)
                if not (is_directory or member.isfile()):
                    raise NativeRuntimeError('source_archive_invalid')
                if member.mode & 0o7000:
                    raise NativeRuntimeError('source_archive_invalid')
                if is_directory:
                    if member.size != 0:
                        raise NativeRuntimeError('source_archive_invalid')
                elif not 1 <= member.size <= MAX_SOURCE_FILE_BYTES:
                    raise NativeRuntimeError('source_archive_invalid')
                unpacked += member.size
                if unpacked > MAX_SOURCE_UNPACKED_BYTES or unpacked > archive_path.stat().st_size * 200:
                    raise NativeRuntimeError('source_archive_invalid')

            # Extract only regular files and directories.  No tar helper is
            # used because it follows links and makes TOCTOU review harder.
            for member in members:
                is_directory = member.isdir()
                name = member.name[:-1] if is_directory and member.name.endswith('/') else member.name
                output = destination / _safe_relative(name, require_prefix='mrbayes/')
                if is_directory:
                    _mkdir_safe(output)
                    continue
                _mkdir_safe(output.parent)
                source = archive.extractfile(member)
                if source is None:
                    raise NativeRuntimeError('source_archive_invalid')
                descriptor = os.open(
                    output,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0),
                    0o600,
                )
                written = 0
                try:
                    with source, os.fdopen(descriptor, 'wb') as target:
                        descriptor = -1
                        while chunk := source.read(1024 * 1024):
                            written += len(chunk)
                            if written > member.size:
                                raise NativeRuntimeError('source_archive_invalid')
                            target.write(chunk)
                        target.flush()
                        os.fsync(target.fileno())
                    if written != member.size:
                        raise NativeRuntimeError('source_archive_invalid')
                    os.chmod(output, member.mode & 0o755)
                finally:
                    if descriptor >= 0:
                        os.close(descriptor)
    except NativeRuntimeError:
        raise
    except (OSError, tarfile.TarError, ValueError) as error:
        raise NativeRuntimeError('source_archive_invalid') from error

    source_root = destination / 'mrbayes'
    required = ('configure', 'Makefile.in', 'src/Makefile.in', 'src/likelihood.c', 'src/likelihood.h', 'COPYING')
    if any(not _regular(source_root / relative, MAX_SOURCE_FILE_BYTES) for relative in required):
        raise NativeRuntimeError('source_archive_invalid')
    if digest(source_root / 'COPYING') != SOURCE_LICENSE_SHA256:
        raise NativeRuntimeError('source_identity_mismatch')
    return source_root


def case_digest(case: dict[str, Any]) -> str:
    canonical = {
        key: value
        for key, value in case.items()
        if key not in {'case_id', 'case_digest', 'nexus_file', 'nexus_sha256'}
    }
    canonical['nexus_content_sha256'] = case.get('nexus_sha256')
    encoded = json.dumps(canonical, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return f'sha256:{hashlib.sha256(encoded).hexdigest()}'


def _validate_case(case: Any, fixture_root: Path) -> None:
    if not isinstance(case, dict) or set(case) != CASE_FIELDS:
        raise NativeRuntimeError('fixture_invalid')
    if not isinstance(case['case_id'], str) or not case['case_id'].startswith('public_'):
        raise NativeRuntimeError('fixture_invalid')
    if case['family'] not in FAMILIES or case['datatype'] not in {'DNA', 'PROTEIN'}:
        raise NativeRuntimeError('fixture_invalid')
    if case['datatype'] == 'DNA' and case['family'] != 'nucleotide_phylogeny':
        raise NativeRuntimeError('fixture_invalid')
    if case['datatype'] == 'PROTEIN' and case['family'] != 'amino_acid_or_mixed_model':
        raise NativeRuntimeError('fixture_invalid')
    for field in ('ntax', 'nchar'):
        if type(case[field]) is not int or case[field] <= 0:
            raise NativeRuntimeError('fixture_invalid')
    if type(case['generator_case_index']) is not int or not 0 <= case['generator_case_index'] < 8:
        raise NativeRuntimeError('fixture_invalid')
    if not 4 <= case['ntax'] <= 64 or not 8 <= case['nchar'] <= 4096:
        raise NativeRuntimeError('fixture_invalid')
    if case['model'] not in {'nst=1,rates=equal', 'aamodelpr=mixed'}:
        raise NativeRuntimeError('fixture_invalid')
    if case['chain_configuration'] != 'nchains=1;samplefreq=10;ngen=60':
        raise NativeRuntimeError('fixture_invalid')
    if case['competition_material_used'] is not False:
        raise NativeRuntimeError('fixture_invalid')
    filename = case['nexus_file']
    if (
        not isinstance(filename, str)
        or _safe_relative(filename) != filename
        or '/' in filename
        or not filename.endswith('.nex')
    ):
        raise NativeRuntimeError('fixture_invalid')
    if not isinstance(case['nexus_sha256'], str) or not SHA256_RE.fullmatch(case['nexus_sha256']):
        raise NativeRuntimeError('fixture_invalid')
    if not isinstance(case['case_digest'], str) or not SHA256_RE.fullmatch(case['case_digest']):
        raise NativeRuntimeError('fixture_invalid')
    if case_digest(case) != case['case_digest']:
        raise NativeRuntimeError('fixture_invalid')
    input_path = fixture_root / filename
    if not _regular(input_path, 512 * 1024):
        raise NativeRuntimeError('fixture_invalid')
    if digest(input_path) != case['nexus_sha256']:
        raise NativeRuntimeError('fixture_invalid')


def load_fixture(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load the public fixture and verify every input digest."""

    fixture = _load_json(path)
    if set(fixture) != EXPECTED_FIXTURE_FIELDS:
        raise NativeRuntimeError('fixture_invalid')
    if (
        fixture.get('schema_version') != 'accelbench.mrbayes-cpu-d2-public-fixture.v1'
        or fixture.get('profile') != 'public'
        or fixture.get('fixture_kind') != 'independently_generated_public_d2'
        or fixture.get('competition_material_used') is not False
        or fixture.get('network_used') is not False
        or fixture.get('case_digest_algorithm')
        != 'sha256(canonical_case_without_case_id_case_digest_file_or_file_digest_plus_content_digest)'
    ):
        raise NativeRuntimeError('fixture_invalid')
    cases = fixture.get('cases')
    if not isinstance(cases, list) or len(cases) != 8:
        raise NativeRuntimeError('fixture_invalid')
    fixture_root = path.absolute().parent
    for case in cases:
        _validate_case(case, fixture_root)
    if len({case['case_id'] for case in cases}) != 8 or len({case['case_digest'] for case in cases}) != 8:
        raise NativeRuntimeError('fixture_invalid')
    if {case['family'] for case in cases} != FAMILIES:
        raise NativeRuntimeError('fixture_invalid')
    if any(sum(case['family'] == family for case in cases) != 4 for family in FAMILIES):
        raise NativeRuntimeError('fixture_invalid')
    return {'fixture_sha256': digest(path), 'case_count': 8, 'family_count': len(FAMILIES)}, cases


def _validate_submission(submission_dir: Path) -> dict[str, Path]:
    submission_dir = submission_dir.absolute()
    if _has_symlink_boundary(submission_dir) or not submission_dir.is_dir() or submission_dir.is_symlink():
        raise NativeRuntimeError('submission_invalid')
    files: set[str] = set()
    try:
        for path in submission_dir.rglob('*'):
            metadata = path.lstat()
            if stat.S_ISDIR(metadata.st_mode):
                if path.is_symlink():
                    raise NativeRuntimeError('submission_invalid')
                continue
            if not stat.S_ISREG(metadata.st_mode) or path.is_symlink():
                raise NativeRuntimeError('submission_invalid')
            relative = path.relative_to(submission_dir).as_posix()
            if _safe_relative(relative) != relative or not _regular(path, MAX_SUBMISSION_FILE_BYTES):
                raise NativeRuntimeError('submission_invalid')
            files.add(relative)
    except OSError as error:
        raise NativeRuntimeError('submission_invalid') from error
    if files != set(EDITABLE_PATHS):
        raise NativeRuntimeError('submission_invalid')
    return {relative: submission_dir / relative for relative in EDITABLE_PATHS}


def _copy_snapshot(source: Path, destination: Path, maximum: int = MAX_SUBMISSION_FILE_BYTES) -> str:
    """Copy one regular file with an immutable before/after source check."""

    if _has_symlink_boundary(source) or _has_symlink_boundary(destination.parent):
        raise NativeRuntimeError('submission_invalid')
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        source_fd = os.open(source, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0))
    except OSError as error:
        raise NativeRuntimeError('submission_invalid') from error
    descriptor = -1
    copied = 0
    checksum = hashlib.sha256()
    try:
        before = os.fstat(source_fd)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= maximum:
            raise NativeRuntimeError('submission_invalid')
        descriptor = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0),
            0o600,
        )
        with os.fdopen(source_fd, 'rb') as input_handle, os.fdopen(descriptor, 'wb') as output_handle:
            source_fd = descriptor = -1
            while chunk := input_handle.read(1024 * 1024):
                copied += len(chunk)
                if copied > maximum:
                    raise NativeRuntimeError('submission_invalid')
                checksum.update(chunk)
                output_handle.write(chunk)
            output_handle.flush()
            os.fsync(output_handle.fileno())
            after = os.fstat(input_handle.fileno())
        if (
            copied != before.st_size
            or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        ):
            raise NativeRuntimeError('submission_invalid')
    except NativeRuntimeError:
        raise
    except OSError as error:
        raise NativeRuntimeError('submission_invalid') from error
    finally:
        if source_fd >= 0:
            os.close(source_fd)
        if descriptor >= 0:
            os.close(descriptor)
    if copied == 0:
        raise NativeRuntimeError('submission_invalid')
    return f'sha256:{checksum.hexdigest()}'


def _overlay_snapshot(snapshot: Path, destination: Path) -> None:
    if not _regular(snapshot, MAX_SUBMISSION_FILE_BYTES) or _has_symlink_boundary(destination):
        raise NativeRuntimeError('submission_invalid')
    temporary = destination.with_name(f'.{destination.name}.{os.getpid()}.overlay')
    if temporary.exists() or temporary.is_symlink():
        raise NativeRuntimeError('submission_invalid')
    _copy_snapshot(snapshot, temporary)
    os.replace(temporary, destination)


def _kill_process_group(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError, OSError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, OSError):
            os.killpg(process.pid, signal.SIGKILL)
        with contextlib.suppress(OSError):
            process.wait(timeout=2)


def _run_logged(command: list[str], *, cwd: Path, env: dict[str, str], log_prefix: Path, timeout: int) -> float:
    stdout_path = log_prefix.with_suffix('.stdout')
    stderr_path = log_prefix.with_suffix('.stderr')
    started = time.monotonic()
    try:
        with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
            deadline = started + timeout
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    _kill_process_group(process)
                    raise NativeRuntimeError('native_build_failed')
                try:
                    if stdout_path.stat().st_size > MAX_LOG_BYTES or stderr_path.stat().st_size > MAX_LOG_BYTES:
                        _kill_process_group(process)
                        raise NativeRuntimeError('native_build_failed')
                except OSError as error:
                    _kill_process_group(process)
                    raise NativeRuntimeError('native_build_failed') from error
                time.sleep(0.05)
            returncode = process.returncode
    except NativeRuntimeError:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        raise NativeRuntimeError('native_build_failed') from error
    if returncode != 0:
        raise NativeRuntimeError('native_build_failed')
    try:
        if stdout_path.stat().st_size > MAX_LOG_BYTES or stderr_path.stat().st_size > MAX_LOG_BYTES:
            raise NativeRuntimeError('native_build_failed')
    except OSError as error:
        raise NativeRuntimeError('native_build_failed') from error
    return time.monotonic() - started


def _clean_environment(work_root: Path) -> dict[str, str]:
    home = work_root / 'home'
    temporary = work_root / 'tmp'
    _mkdir_safe(home)
    _mkdir_safe(temporary)
    return {
        'PATH': '/usr/bin:/bin',
        'HOME': str(home),
        'TMPDIR': str(temporary),
        'LC_ALL': 'C',
        'LANG': 'C',
        'GIT_CONFIG_NOSYSTEM': '1',
        'OMP_NUM_THREADS': '1',
        'OMP_DYNAMIC': 'FALSE',
    }


def build_submission(
    submission_dir: Path,
    *,
    work_root: Path,
    source_archive: Path = DEFAULT_SOURCE_ARCHIVE,
) -> dict[str, Any]:
    """Build only the submitted sources on a fresh source/build boundary."""

    submission_dir = submission_dir.absolute()
    work_root = work_root.absolute()
    source_archive = source_archive.absolute()
    files = _validate_submission(submission_dir)
    if _has_symlink_boundary(work_root) or (work_root.exists() and any(work_root.iterdir())):
        raise NativeRuntimeError('work_root_not_empty')
    _mkdir_safe(work_root)
    source_staging = work_root / 'submission-snapshot'
    source_tree = work_root / 'source'
    build_root = work_root / 'build'
    logs = work_root / 'logs'
    for path in (source_staging, build_root, logs):
        _mkdir_safe(path)
    environment = _clean_environment(work_root)
    submission_digests: dict[str, str] = {}
    for relative, source in files.items():
        submission_digests[relative] = _copy_snapshot(source, source_staging / relative)
    source_root = extract_source(source_archive, source_tree)
    for relative in EDITABLE_PATHS:
        _overlay_snapshot(source_staging / relative, source_root / relative)
    compiler = shutil.which('gcc', path='/usr/bin:/bin')
    shell = shutil.which('sh', path='/usr/bin:/bin')
    make = shutil.which('make', path='/usr/bin:/bin')
    if not compiler or not shell or not make:
        raise NativeRuntimeError('native_build_failed')
    configure_seconds = _run_logged(
        [
            shell,
            str(source_root / 'configure'),
            '--disable-doc',
            '--without-mpi',
            '--without-beagle',
            '--without-readline',
        ],
        cwd=build_root,
        env={**environment, 'CC': compiler},
        log_prefix=logs / 'configure',
        timeout=300,
    )
    make_seconds = _run_logged(
        [make, '--jobs=2', 'all'],
        cwd=build_root,
        env={**environment, 'CC': compiler},
        log_prefix=logs / 'build',
        timeout=900,
    )
    binary = build_root / 'src' / 'mb'
    if not _regular(binary, 128 * 1024 * 1024) or not os.access(binary, os.X_OK):
        raise NativeRuntimeError('native_build_failed')
    binary.chmod(0o500)
    encoded = json.dumps(submission_digests, sort_keys=True, separators=(',', ':')).encode('ascii')
    return {
        'participant': binary,
        'participant_source_sha256': submission_digests,
        'submission_digest': f'sha256:{hashlib.sha256(encoded).hexdigest()}',
        'source_revision': SOURCE_REVISION,
        'source_archive_sha256': SOURCE_ARCHIVE_SHA256,
        'build_runtime_seconds': configure_seconds + make_seconds,
        'configure_runtime_seconds': configure_seconds,
        'compile_runtime_seconds': make_seconds,
    }


def _control(case: dict[str, Any]) -> str:
    ngen = case.get('ngen', 60)
    samplefreq = case.get('samplefreq', 10)
    if (
        type(ngen) is not int
        or type(samplefreq) is not int
        or not 60 <= ngen <= 20_000
        or not 10 <= samplefreq <= 1_000
        or ngen % samplefreq
    ):
        raise NativeRuntimeError('fixture_invalid')
    if 'ngen' not in case and case['chain_configuration'] != 'nchains=1;samplefreq=10;ngen=60':
        raise NativeRuntimeError('fixture_invalid')
    if case['datatype'] == 'DNA' and case['model'] == 'nst=1,rates=equal':
        model_line = 'lset nst=1 rates=equal;'
    elif case['datatype'] == 'PROTEIN' and case['model'] == 'aamodelpr=mixed':
        model_line = 'prset aamodelpr=mixed;'
    else:
        raise NativeRuntimeError('fixture_invalid')
    return (
        'set autoclose=yes nowarn=yes;\n'
        'set seed=12345 swapseed=12345;\n'
        'execute "case.nex";\n'
        f'{model_line}\n'
        f'mcmc ngen={ngen} samplefreq={samplefreq} printfreq={samplefreq} nchains=1 '
        'runidseed=24680 startparams=reset starttree=random;\n'
        'sump burnin=1 relburnin=no;\n'
        'sumt burnin=1 relburnin=no;\n'
        'quit;\n'
    )


def _semantic_outputs(case_root: Path, final_generation: int) -> tuple[bool, dict[str, str]]:
    outputs: dict[str, str] = {}
    paths = {suffix: case_root / f'case.nex{suffix}' for suffix in REQUIRED_OUTPUTS}
    for suffix, path in paths.items():
        if not _regular(path, MAX_OUTPUT_BYTES):
            return False, {}
        outputs[suffix] = digest(path)

    def finite_table(path: Path, *, required_generation: int | None = None) -> bool:
        try:
            lines = path.read_text(encoding='utf-8', errors='strict').splitlines()
        except (OSError, UnicodeError):
            return False
        generations: list[int] = []
        for line in lines:
            fields = line.split()
            if not fields:
                continue
            if required_generation is not None and fields[0] != str(required_generation):
                continue
            match = GENERATION_RE.match(line)
            if match is None:
                continue
            try:
                generation = int(match.group(1))
            except ValueError:
                return False
            generations.append(generation)
            for token in fields[1:]:
                if token.upper() in {'NA', 'N/A'}:
                    continue
                try:
                    if not math.isfinite(float(token)):
                        return False
                except (ValueError, OverflowError):
                    return False
        if required_generation is not None:
            return required_generation in generations
        return bool(generations and generations[-1] == final_generation)

    if not finite_table(paths['.run1.p']) or not finite_table(paths['.run2.p']):
        return False, {}
    # The .mcmc table has a header, so inspect only rows beginning at 60.
    try:
        mcmc_lines = paths['.mcmc'].read_text(encoding='utf-8', errors='strict').splitlines()
    except (OSError, UnicodeError):
        return False, {}
    final = False
    for line in mcmc_lines:
        fields = line.split()
        if not fields or fields[0] != str(final_generation):
            continue
        final = True
        for token in fields[1:]:
            if token.upper() in {'NA', 'N/A'}:
                continue
            try:
                if not math.isfinite(float(token)):
                    return False, {}
            except (ValueError, OverflowError):
                return False, {}
    if not final:
        return False, {}
    for path in case_root.rglob('*'):
        try:
            metadata = path.lstat()
        except OSError:
            return False, {}
        if stat.S_ISLNK(metadata.st_mode) or (
            not stat.S_ISDIR(metadata.st_mode) and not stat.S_ISREG(metadata.st_mode)
        ):
            return False, {}
        if stat.S_ISREG(metadata.st_mode) and metadata.st_size > MAX_OUTPUT_BYTES:
            return False, {}
    return True, outputs


def _run_process(binary: Path, *, cwd: Path, timeout: int) -> tuple[int, float, str, str]:
    environment = _clean_environment(cwd)
    stdout_path = cwd / 'stdout.txt'
    stderr_path = cwd / 'stderr.txt'
    started = time.monotonic()
    try:
        with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
            process = subprocess.Popen(
                [str(binary), 'control.nex'],
                cwd=cwd,
                env=environment,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
            deadline = started + timeout
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    _kill_process_group(process)
                    raise NativeRuntimeError('native_run_failed')
                if stdout_path.stat().st_size > MAX_LOG_BYTES or stderr_path.stat().st_size > MAX_LOG_BYTES:
                    _kill_process_group(process)
                    raise NativeRuntimeError('native_run_failed')
                time.sleep(0.05)
            returncode = process.returncode
    except NativeRuntimeError:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        raise NativeRuntimeError('native_run_failed') from error
    if returncode != 0:
        raise NativeRuntimeError('native_run_failed')
    try:
        stdout_text = stdout_path.read_text(encoding='utf-8', errors='strict')
        stderr_text = stderr_path.read_text(encoding='utf-8', errors='strict')
    except (OSError, UnicodeError) as error:
        raise NativeRuntimeError('native_run_failed') from error
    if stderr_text or 'Analysis completed' not in stdout_text:
        raise NativeRuntimeError('native_run_failed')
    return returncode, time.monotonic() - started, stdout_text, stderr_text


def _output_digest(outputs: dict[str, str]) -> str:
    encoded = json.dumps(outputs, sort_keys=True, separators=(',', ':')).encode('ascii')
    return f'sha256:{hashlib.sha256(encoded).hexdigest()}'


def load_reference(path: Path, fixture_digest: str, cases: list[dict[str, Any]]) -> dict[str, str]:
    reference = _load_json(path, maximum=512 * 1024)
    if set(reference) != EXPECTED_REFERENCE_FIELDS:
        raise NativeRuntimeError('reference_invalid')
    if (
        reference.get('schema_version') != 'accelbench.mrbayes-public-reference.v1'
        or reference.get('slug') != 'mrbayes_cpu'
        or reference.get('source_revision') != SOURCE_REVISION
        or reference.get('public_fixture_sha256') != fixture_digest
        or reference.get('case_count') != 8
        or reference.get('case_family_count') != 2
    ):
        raise NativeRuntimeError('reference_invalid')
    rows = reference.get('case_output_digests')
    if not isinstance(rows, list) or len(rows) != 8:
        raise NativeRuntimeError('reference_invalid')
    result: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'case_digest', 'expected_output_digest'}:
            raise NativeRuntimeError('reference_invalid')
        case = row.get('case_digest')
        expected = row.get('expected_output_digest')
        if (
            not isinstance(case, str)
            or not isinstance(expected, str)
            or not SHA256_RE.fullmatch(case)
            or not SHA256_RE.fullmatch(expected)
            or case in result
        ):
            raise NativeRuntimeError('reference_invalid')
        result[case] = expected
    if set(result) != {case['case_digest'] for case in cases}:
        raise NativeRuntimeError('reference_invalid')
    return result


def _run_case(
    binary: Path,
    fixture_root: Path,
    case: dict[str, Any],
    case_root: Path,
    expected: str,
    timeout: int,
) -> tuple[bool, float]:
    if _has_symlink_boundary(case_root) or case_root.exists():
        raise NativeRuntimeError('run_root_invalid')
    _mkdir_safe(case_root)
    input_path = fixture_root / case['nexus_file']
    if digest(input_path) != case['nexus_sha256']:
        raise NativeRuntimeError('fixture_invalid')
    replay_digests: list[str] = []
    elapsed_total = 0.0
    for replay_index in (1, 2):
        replay_root = case_root / f'replay-{replay_index}'
        _mkdir_safe(replay_root)
        _copy_snapshot(input_path, replay_root / 'case.nex', maximum=512 * 1024)
        control = replay_root / 'control.nex'
        descriptor = os.open(control, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                descriptor = -1
                handle.write(_control(case))
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            if descriptor >= 0:
                os.close(descriptor)
        _, elapsed, _, _ = _run_process(binary, cwd=replay_root, timeout=timeout)
        passed, outputs = _semantic_outputs(replay_root, int(case.get('ngen', 60)))
        if not passed:
            raise NativeRuntimeError('native_output_invalid')
        replay_digests.append(_output_digest(outputs))
        elapsed_total += elapsed
    return replay_digests[0] == replay_digests[1] and replay_digests[0] == expected, elapsed_total


def run_cases(
    build: dict[str, Any],
    cases: list[dict[str, Any]],
    *,
    fixture_root: Path,
    reference: dict[str, str],
    run_root: Path,
    timeout: int = 300,
) -> dict[str, Any]:
    run_root = run_root.absolute()
    if _has_symlink_boundary(run_root) or run_root.exists():
        raise NativeRuntimeError('run_root_invalid')
    _mkdir_safe(run_root)
    binary = build.get('participant')
    if not isinstance(binary, Path) or not _regular(binary, 128 * 1024 * 1024):
        raise NativeRuntimeError('native_build_failed')
    rows: list[dict[str, Any]] = []
    total = 0.0
    all_passed = True
    for index, case in enumerate(cases):
        expected = reference.get(case['case_digest'])
        if expected is None:
            raise NativeRuntimeError('reference_invalid')
        passed, elapsed = _run_case(binary, fixture_root, case, run_root / f'case-{index + 1:02d}', expected, timeout)
        all_passed = all_passed and passed
        total += elapsed
        rows.append(
            {
                'case_id': case['case_id'],
                'family': case['family'],
                'passed': passed,
                'runtime_seconds': elapsed,
            }
        )
    return {
        'case_count': len(rows),
        'case_family_count': len({case['family'] for case in cases}),
        'correct_case_count': sum(row['passed'] is True for row in rows),
        'all_cases_passed': all_passed,
        'deterministic_replay_passed': all_passed,
        'runtime_seconds': total,
        'timing_source': 'host_monotonic_process_wall',
        'rows': rows,
    }


__all__ = [
    'DEFAULT_SOURCE_ARCHIVE',
    'NativeRuntimeError',
    'SOURCE_ARCHIVE_SHA256',
    'SOURCE_LICENSE_SHA256',
    'SOURCE_REVISION',
    'build_submission',
    'case_digest',
    'digest',
    'extract_source',
    'load_fixture',
    'load_reference',
    'run_cases',
]
