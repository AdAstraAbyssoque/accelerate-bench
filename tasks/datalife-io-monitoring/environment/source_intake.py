"""Bounded full-source intake; never execute code while traversing its tree."""
import os
import gzip
from pathlib import Path
import stat
import tarfile
import tempfile

MAX_FILES = 5000
MAX_TOTAL = 128 * 1024**2
MAX_FILE = 48 * 1024**2


def snapshot(source, destination):
    current_relative = Path('.')
    try:
        if not stat.S_ISDIR(source.lstat().st_mode):
            raise ValueError('source_directory_required')
        destination.mkdir(mode=0o755)
        count = total = 0
        for current, directories, files in os.walk(source, followlinks=False):
            relative = Path(current).relative_to(source)
            for name in directories:
                current_relative = relative / name
                count += 1
                if count > MAX_FILES:
                    raise ValueError('source_limits_exceeded')
                path = Path(current) / name
                if not stat.S_ISDIR(path.lstat().st_mode):
                    raise ValueError('source_nonregular_member')
                (destination / relative / name).mkdir(mode=0o755)
            for name in files:
                current_relative = relative / name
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
                if data.startswith(b'\x7fELF') or path.suffix in {'.o', '.so', '.a'}:
                    raise ValueError('submitted_native_build_output_rejected')
                target = destination / relative / name
                target.write_bytes(data)
                target.chmod(0o555 if info.st_mode & 0o111 else 0o444)
        required = ['flow-monitor/inc/Histogram.h', 'flow-monitor/src/TrackFile.cpp', 'flow-analysis/src/analyze.py', 'CMakeLists.txt', 'README-License.txt', 'io_stage.c', 'analyze_workflow.py', 'run_workflow.py', 'build_application.sh']
        if count == 0 or not all((destination / name).is_file() for name in required):
            current_relative = next((name for name in required if not (destination / name).is_file()), '.')
            raise ValueError('complete_source_tree_required')
        return {'members': count, 'bytes': total}
    except (ValueError, OSError) as error:
        # Keep the existing failure code for judge callers; the CLI also shows
        # the offending source-relative path without reimplementing intake.
        error.relative_path = str(current_relative)
        raise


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
    return destination / 'datalife'


def _extract_members(handle, destination, seen, total):
    for member in handle:
        relative = Path(member.name)
        if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0] != 'datalife':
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
