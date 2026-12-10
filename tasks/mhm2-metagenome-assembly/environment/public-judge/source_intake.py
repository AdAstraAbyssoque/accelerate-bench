"""Bounded intake for a complete editable MHM2 source tree."""
import gzip
import os
from pathlib import Path
import stat
import tarfile
import tempfile

MAX_FILES = 12000
MAX_TOTAL = 96 * 1024**2
MAX_FILE = 16 * 1024**2


def _required(root):
    required = (
        'build_application.sh', 'build.sh', 'CMakeLists.txt', 'VERSION',
        'src/main.cpp', 'src/hash_funcs.c', 'include/main.hpp',
        'upcxx-utils/CMakeLists.txt', 'zstr/CMakeLists.txt',
    )
    if any(not (root / name).is_file() for name in required):
        raise ValueError('complete_source_tree_required')


def snapshot(source, destination):
    if not stat.S_ISDIR(source.lstat().st_mode):
        raise ValueError('source_directory_required')
    destination.mkdir(mode=0o755)
    count = total = 0
    for current, directories, files in os.walk(source, followlinks=False):
        relative = Path(current).relative_to(source)
        directories[:] = [name for name in directories if name not in {'.build', 'build', '.git', '__pycache__'}]
        for name in directories:
            path = Path(current) / name
            count += 1
            if count > MAX_FILES or not stat.S_ISDIR(path.lstat().st_mode):
                raise ValueError('source_limits_exceeded')
            (destination / relative / name).mkdir(mode=0o755)
        for name in files:
            if name.endswith(('.pyc', '.o', '.a')):
                continue
            path = Path(current) / name
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('source_symlink_or_special_rejected')
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                count += 1
                total += info.st_size
                if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE or
                        total > MAX_TOTAL or count > MAX_FILES):
                    raise ValueError('source_limits_exceeded')
                data = stream.read(MAX_FILE + 1)
                if len(data) != info.st_size:
                    raise ValueError('source_changed_during_intake')
            target = destination / relative / name
            target.write_bytes(data)
            target.chmod(0o555 if info.st_mode & 0o111 else 0o444)
    _required(destination)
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
                if unpacked > MAX_TOTAL + 16 * 1024**2:
                    raise ValueError('archive_unpacked_size_rejected')
                bounded.write(chunk)
        bounded.seek(0)
        with tarfile.open(fileobj=bounded, mode='r:') as handle:
            for member in handle:
                relative = Path(member.name)
                if (relative.is_absolute() or '..' in relative.parts or not relative.parts or
                        relative.parts[0] != 'mhm2' or member.name in seen or len(seen) >= MAX_FILES):
                    raise ValueError('archive_path_rejected')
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
                with target.open('xb') as output:
                    output.write(data)
                target.chmod(0o555 if member.mode & 0o111 else 0o444)
    root = destination / 'mhm2'
    _required(root)
    return root
