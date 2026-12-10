"""Bounded NEMO source intake without executing submitted code."""
from __future__ import annotations

import gzip
import os
from pathlib import Path
import stat
import tarfile
import tempfile

MAX_FILES = 30000
MAX_TOTAL = 1024 * 1024**2
MAX_FILE = 128 * 1024**2
NATIVE_SUFFIXES = {".o", ".mod", ".a", ".so", ".pyc"}
NATIVE_PATHS = {"application-bin/nemo", "tests/ACCELBENCH/BLD/bin/nemo.exe"}


def snapshot(source: Path, destination: Path) -> dict:
    if not stat.S_ISDIR(source.lstat().st_mode):
        raise ValueError("source_directory_required")
    destination.mkdir(mode=0o755)
    count = total = 0
    for current, directories, files in os.walk(source, followlinks=False):
        relative = Path(current).relative_to(source)
        for name in directories:
            path = Path(current) / name
            count += 1
            if count > MAX_FILES or not stat.S_ISDIR(path.lstat().st_mode):
                raise ValueError("source_nonregular_member")
            (destination / relative / name).mkdir(mode=0o755)
        for name in files:
            path = Path(current) / name
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError as error:
                raise ValueError("source_nonregular_member") from error
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                count += 1
                total += info.st_size
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_size > MAX_FILE
                    or total > MAX_TOTAL
                    or count > MAX_FILES
                ):
                    raise ValueError("source_limits_exceeded")
                data = stream.read(MAX_FILE + 1)
                if len(data) != info.st_size:
                    raise ValueError("source_changed_during_intake")
            rel = (relative / name).as_posix()
            if (
                Path(name).suffix.lower() in NATIVE_SUFFIXES
                or data.startswith((b"\x7fELF", b"!<arch>\n", b"!<thin>\n"))
                or rel in NATIVE_PATHS
            ):
                raise ValueError("submitted_native_build_artifact_rejected")
            target = destination / relative / name
            target.write_bytes(data)
            target.chmod(0o555 if info.st_mode & 0o111 else 0o444)
    required = (
        "makenemo",
        "src/OCE/stpctl.F90",
        "tests/LOCK_EXCHANGE/MY_SRC/usrdef_istate.F90",
        "arch/arch-accelbench_gfortran.fcm",
        "build_application.sh",
        "legacy_solver.F90",
    )
    if count == 0 or any(not (destination / name).is_file() for name in required):
        raise ValueError("complete_source_tree_required")
    return {"members": count, "bytes": total}


def extract(archive: Path, destination: Path) -> Path:
    destination.mkdir(mode=0o755)
    seen: set[str] = set()
    total = 0
    with tempfile.TemporaryFile(dir=destination.parent) as bounded:
        unpacked = 0
        with gzip.open(archive, "rb") as compressed:
            while chunk := compressed.read(1024**2):
                unpacked += len(chunk)
                if unpacked > MAX_TOTAL + 64 * 1024**2:
                    raise ValueError("archive_unpacked_size_rejected")
                bounded.write(chunk)
        bounded.seek(0)
        with tarfile.open(fileobj=bounded, mode="r:") as handle:
            for member in handle:
                relative = Path(member.name)
                if (
                    relative.is_absolute()
                    or ".." in relative.parts
                    or not relative.parts
                    or relative.parts[0] != "nemo"
                    or member.name in seen
                    or len(seen) >= MAX_FILES
                ):
                    raise ValueError("archive_path_rejected")
                seen.add(member.name)
                target = destination / relative
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                total += member.size
                if not member.isfile() or member.size > MAX_FILE or total > MAX_TOTAL:
                    raise ValueError("archive_member_rejected")
                target.parent.mkdir(parents=True, exist_ok=True)
                stream = handle.extractfile(member)
                if stream is None:
                    raise ValueError("archive_member_rejected")
                data = stream.read(MAX_FILE + 1)
                if len(data) != member.size:
                    raise ValueError("archive_truncated")
                with target.open("xb") as output:
                    output.write(data)
                target.chmod(0o555 if member.mode & 0o111 else 0o444)
    return destination / "nemo"
