"""Bounded extraction for participant-created public submission archives."""
from __future__ import annotations

import gzip
import os
import stat
import tarfile
import tempfile
from pathlib import Path

MAX_ARCHIVE = 128 * 1024**2
MAX_EXPANDED = 256 * 1024**2
MAX_FILE = 64 * 1024**2
MAX_MEMBERS = 20_000


def extract(archive: Path, destination: Path, allowed_roots: set[str]) -> Path:
    info = archive.lstat()
    if archive.is_symlink() or not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_ARCHIVE:
        raise ValueError("submission_archive_rejected")
    destination.mkdir(mode=0o700)
    seen: set[str] = set()
    total = 0
    with tempfile.TemporaryFile(dir=destination.parent) as flat:
        expanded = 0
        with archive.open("rb") as raw, gzip.GzipFile(fileobj=raw) as compressed:
            while chunk := compressed.read(1024**2):
                expanded += len(chunk)
                if expanded > MAX_EXPANDED + MAX_MEMBERS * 4096:
                    raise ValueError("submission_archive_rejected")
                flat.write(chunk)
        flat.seek(0)
        with tarfile.open(fileobj=flat, mode="r:") as bundle:
            for index, member in enumerate(bundle):
                if index >= MAX_MEMBERS:
                    raise ValueError("submission_archive_rejected")
                name = member.name.rstrip("/")
                relative = Path(name)
                if (
                    not name
                    or name in seen
                    or "\\" in name
                    or relative.is_absolute()
                    or ".." in relative.parts
                    or relative.as_posix() != name
                    or relative.parts[0] not in allowed_roots
                    or member.issym()
                    or member.islnk()
                    or member.isdev()
                    or member.mode & 0o7000
                ):
                    raise ValueError("submission_member_rejected")
                seen.add(name)
                target = destination / relative
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=False)
                    target.chmod(0o755)
                    continue
                if not member.isfile() or not 0 <= member.size <= MAX_FILE:
                    raise ValueError("submission_member_rejected")
                total += member.size
                if total > MAX_EXPANDED:
                    raise ValueError("submission_archive_rejected")
                target.parent.mkdir(parents=True, exist_ok=True)
                source = bundle.extractfile(member)
                if source is None:
                    raise ValueError("submission_member_rejected")
                descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                copied = 0
                with source, os.fdopen(descriptor, "wb") as output:
                    while chunk := source.read(1024**2):
                        copied += len(chunk)
                        if copied > member.size:
                            raise ValueError("submission_member_rejected")
                        output.write(chunk)
                if copied != member.size:
                    raise ValueError("submission_member_rejected")
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
    if not seen:
        raise ValueError("submission_archive_rejected")
    return destination
