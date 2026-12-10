"""Bounded full-source intake; never execute code while traversing its tree."""
import os
import gzip
from pathlib import Path
import stat
import tarfile
import tempfile

MAX_FILES = 24000
MAX_TOTAL = 512 * 1024**2
MAX_FILE = 64 * 1024**2


def snapshot(source, destination):
    if not stat.S_ISDIR(source.lstat().st_mode):
        raise ValueError('source_directory_required')
    destination.mkdir(mode=0o755)
    count = total = 0
    for current, directories, files in os.walk(source, followlinks=False):
        relative = Path(current).relative_to(source)
        for name in directories:
            count += 1
            if count > MAX_FILES:
                raise ValueError('source_limits_exceeded')
            path = Path(current) / name
            if not stat.S_ISDIR(path.lstat().st_mode):
                raise ValueError('source_nonregular_member')
            (destination / relative / name).mkdir(mode=0o755)
        for name in files:
            path = Path(current) / name
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                count += 1
                total += info.st_size
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE or total > MAX_TOTAL or count > MAX_FILES:
                    raise ValueError('source_limits_exceeded')
                data = stream.read(MAX_FILE + 1)
                if len(data) != info.st_size:
                    raise ValueError('source_changed_during_intake')
            if Path(name).suffix in {'.o', '.mod', '.a', '.so', '.pyc'} or data.startswith((b'\x7fELF', b'!<arch>\n', b'!<thin>\n')) or (relative / name).as_posix() in {'atmosphere_model','init_atmosphere_model'}:
                raise ValueError('submitted_native_build_artifact_rejected')
            target = destination / relative / name
            target.write_bytes(data)
            target.chmod(0o555 if info.st_mode & 0o111 else 0o444)
    required = ('src/operators/mpas_tracer_advection_std.F','src/core_atmosphere/Registry.xml','src/core_init_atmosphere/Registry.xml','Makefile','build_application.sh')
    if count == 0 or any(not (destination / name).is_file() for name in required):
        raise ValueError('complete_source_tree_required')
    return {'members': count, 'bytes': total}


def extract(archive, destination):
    destination.mkdir(mode=0o755)
    seen = set()
    total = 0
    with tempfile.TemporaryFile(dir=destination.parent) as bounded:
        unpacked = 0
        with gzip.open(archive, 'rb') as compressed:
            while chunk := compressed.read(1024**2):
                unpacked += len(chunk)
                if unpacked > MAX_TOTAL + 32 * 1024**2:
                    raise ValueError('archive_unpacked_size_rejected')
                bounded.write(chunk)
        bounded.seek(0)
        with tarfile.open(fileobj=bounded, mode='r:') as handle:
            _extract_members(handle, destination, seen, total)
    return destination / 'mpas'


def _extract_members(handle, destination, seen, total):
    for member in handle:
        relative = Path(member.name)
        if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0] != 'mpas':
            raise ValueError('archive_path_rejected')
        if member.name in seen or len(seen) >= MAX_FILES:
            raise ValueError('archive_members_rejected')
        seen.add(member.name)
        target = destination / relative
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        total += member.size
        if not member.isfile() or member.size > MAX_FILE or total > MAX_TOTAL:
            raise ValueError('archive_member_rejected')
        target.parent.mkdir(parents=True, exist_ok=True)
        with handle.extractfile(member) as stream:
            data = stream.read(MAX_FILE + 1)
        if len(data) != member.size:
            raise ValueError('archive_truncated')
        with target.open('xb') as stream:
            stream.write(data)
        target.chmod(0o555 if member.mode & 0o111 else 0o444)
