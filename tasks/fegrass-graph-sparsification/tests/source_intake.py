"""Bounded intake for the complete six-file sparsification application."""
from __future__ import annotations

import gzip
import os
from pathlib import Path
import stat
import tarfile
import tempfile


MEMBERS = frozenset({
    "application_solver.py",
    "build.sh",
    "graph_io.py",
    "legacy_solver.py",
    "run_workflow.py",
    "solver.py",
})
MAX_ARCHIVE = 8 * 1024**2
MAX_FILE = 2 * 1024**2
MAX_TOTAL = 8 * 1024**2


def _identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def snapshot(source: Path, destination: Path) -> dict[str, int]:
    info = source.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("source_directory_required")
    names = {entry.name for entry in source.iterdir()}
    missing = MEMBERS - names
    extra = names - MEMBERS - {"__pycache__"}
    if missing or extra:
        raise ValueError("complete_source_tree_required: missing=" + ",".join(sorted(missing))
                         + "; unexpected=" + ",".join(sorted(extra)))
    # compileall creates this local cache; never traverse or submit its contents.
    if "__pycache__" in names and not stat.S_ISDIR((source / "__pycache__").lstat().st_mode):
        raise ValueError("source_cache_directory_required")
    destination.mkdir(mode=0o755)
    total = 0
    for name in sorted(MEMBERS):
        path = source / name
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not 1 <= before.st_size <= MAX_FILE:
                raise ValueError("source_nonregular_member")
            data = stream.read(MAX_FILE + 1)
            after = os.fstat(stream.fileno())
        if len(data) != before.st_size or _identity(before) != _identity(after):
            raise ValueError("source_changed_during_intake")
        total += len(data)
        if total > MAX_TOTAL:
            raise ValueError("source_limits_exceeded")
        target = destination / name
        target.write_bytes(data)
        target.chmod(0o555 if name in {"build.sh", "run_workflow.py"} else 0o444)
    return {"members": len(MEMBERS), "bytes": total}


def extract(archive: Path, destination: Path) -> Path:
    info = archive.lstat()
    if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= MAX_ARCHIVE:
        raise ValueError("archive_size_rejected")
    destination.mkdir(mode=0o755)
    with tempfile.TemporaryFile(dir=destination.parent) as bounded:
        expanded = 0
        try:
            with gzip.open(archive, "rb") as compressed:
                while chunk := compressed.read(1024**2):
                    expanded += len(chunk)
                    if expanded > MAX_TOTAL + 2 * 1024**2:
                        raise ValueError("archive_unpacked_size_rejected")
                    bounded.write(chunk)
        except (OSError, EOFError) as error:
            raise ValueError("archive_format_rejected") from error
        bounded.seek(0)
        try:
            with tarfile.open(fileobj=bounded, mode="r:") as handle:
                seen: set[str] = set()
                for member in handle:
                    relative = Path(member.name)
                    if relative.is_absolute() or ".." in relative.parts or not relative.parts or relative.parts[0] != "sparsify":
                        raise ValueError("archive_path_rejected")
                    if member.isdir() and relative.parts == ("sparsify",):
                        continue
                    if len(relative.parts) != 2 or relative.parts[1] not in MEMBERS or member.name.casefold() in seen:
                        raise ValueError("archive_member_rejected")
                    if not member.isfile() or not 1 <= member.size <= MAX_FILE:
                        raise ValueError("archive_member_rejected")
                    seen.add(member.name.casefold())
                    stream = handle.extractfile(member)
                    if stream is None:
                        raise ValueError("archive_member_rejected")
                    data = stream.read(MAX_FILE + 1)
                    if len(data) != member.size:
                        raise ValueError("archive_truncated")
                    target = destination / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as output:
                        output.write(data)
                    target.chmod(0o555 if target.name in {"build.sh", "run_workflow.py"} else 0o444)
        except tarfile.TarError as error:
            raise ValueError("archive_format_rejected") from error
    root = destination / "sparsify"
    if not root.is_dir() or {entry.name for entry in root.iterdir()} != MEMBERS:
        raise ValueError("complete_source_tree_required")
    return root
