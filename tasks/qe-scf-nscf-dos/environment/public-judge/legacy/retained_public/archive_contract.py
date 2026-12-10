"""Bounded immutable intake for the one-file Quantum ESPRESSO Fortran kernel submission."""

from __future__ import annotations

import hashlib
import os
import stat
import tarfile
import unicodedata
from pathlib import Path

EDITABLE_PATH = "upflib/ylmr2.f90"
ALLOWED_MEMBERS = frozenset({EDITABLE_PATH})
MAX_ARCHIVE_BYTES = 1024 * 1024
MAX_FILE_BYTES = 512 * 1024
MAX_UNPACKED_BYTES = 1024 * 1024
MAX_COMPRESSION_RATIO = 100.0


class ArchiveContractError(RuntimeError):
    """Finite archive-intake category; never include participant details."""


def _freeze(source_path: Path, destination: Path) -> tuple[int, str]:
    try:
        descriptor = os.open(source_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise ArchiveContractError("archive_missing") from error
    digest = hashlib.sha256()
    copied = 0
    try:
        with os.fdopen(descriptor, "rb") as source, destination.open("xb") as frozen:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ArchiveContractError("archive_missing")
            while chunk := source.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_ARCHIVE_BYTES:
                    raise ArchiveContractError("archive_member_rejected")
                digest.update(chunk)
                frozen.write(chunk)
            frozen.flush()
            os.fsync(frozen.fileno())
            after = os.fstat(source.fileno())
            identity = lambda value: (
                value.st_dev,
                value.st_ino,
                value.st_size,
                value.st_mtime_ns,
                value.st_ctime_ns,
            )
            if identity(before) != identity(after):
                raise ArchiveContractError("archive_member_rejected")
    except ArchiveContractError:
        raise
    except OSError as error:
        raise ArchiveContractError("archive_member_rejected") from error
    if copied == 0:
        raise ArchiveContractError("archive_missing")
    return copied, f"sha256:{digest.hexdigest()}"


def _validate_members(frozen: Path, archive_size: int, extraction_root: Path) -> None:
    try:
        with tarfile.open(frozen, "r:*") as archive:
            members = archive.getmembers()
            if len(members) != 1:
                raise ArchiveContractError("archive_member_rejected")
            member = members[0]
            relative = Path(member.name)
            normalized = relative.as_posix()
            canonical = unicodedata.normalize("NFKC", normalized).casefold()
            if (
                member.name not in ALLOWED_MEMBERS
                or normalized != member.name
                or relative.is_absolute()
                or ".." in relative.parts
                or "\\" in member.name
                or canonical != member.name.casefold()
                or not member.isfile()
                or member.mode & 0o7000
                or not 1 <= member.size <= MAX_FILE_BYTES
                or member.size > MAX_UNPACKED_BYTES
                or member.size > max(1, archive_size) * MAX_COMPRESSION_RATIO
            ):
                raise ArchiveContractError("archive_member_rejected")
            source = archive.extractfile(member)
            if source is None:
                raise ArchiveContractError("archive_member_rejected")
            output = extraction_root / member.name
            output.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with source, output.open("xb") as target:
                while chunk := source.read(1024 * 1024):
                    written += len(chunk)
                    if written > member.size:
                        raise ArchiveContractError("archive_member_rejected")
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if written != member.size:
                raise ArchiveContractError("archive_member_rejected")
    except ArchiveContractError:
        raise
    except (OSError, tarfile.TarError) as error:
        raise ArchiveContractError("archive_member_rejected") from error


def freeze_and_validate_archive(source_path: Path, destination: Path) -> tuple[str, Path]:
    archive_size, digest = _freeze(source_path, destination)
    extraction_root = destination.parent / "validated-members"
    extraction_root.mkdir(mode=0o700)
    _validate_members(destination, archive_size, extraction_root)
    return digest, destination
