"""Bounded immutable intake for the one-file native HPL submission."""

from __future__ import annotations

import hashlib
import os
import stat
import tarfile
import unicodedata
from pathlib import Path

ALLOWED_MEMBERS = frozenset({'src/pauxil/HPL_dlaswp00N.c'})
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024
MAX_FILE_BYTES = 512 * 1024
MAX_UNPACKED_BYTES = 1024 * 1024
MAX_COMPRESSION_RATIO = 100.0


class ArchiveContractError(RuntimeError):
    """Finite archive-intake category; never include participant details."""


def _freeze(source_path: Path, destination: Path) -> tuple[int, str]:
    try:
        descriptor = os.open(source_path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    except OSError as error:
        raise ArchiveContractError('archive_missing') from error
    digest = hashlib.sha256()
    copied = 0
    try:
        with os.fdopen(descriptor, 'rb') as source, destination.open('xb') as frozen:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ArchiveContractError('archive_missing')
            while chunk := source.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_ARCHIVE_BYTES:
                    raise ArchiveContractError('archive_member_rejected')
                digest.update(chunk)
                frozen.write(chunk)
            frozen.flush()
            os.fsync(frozen.fileno())
            after = os.fstat(source.fileno())
            if (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
                before.st_ctime_ns,
            ) != (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise ArchiveContractError('archive_member_rejected')
    except ArchiveContractError:
        raise
    except OSError as error:
        raise ArchiveContractError('archive_member_rejected') from error
    if copied == 0:
        raise ArchiveContractError('archive_missing')
    return copied, f'sha256:{digest.hexdigest()}'


def _validate_members(frozen: Path, archive_size: int, extraction_root: Path) -> None:
    max_compression_ratio = MAX_COMPRESSION_RATIO
    try:
        with tarfile.open(frozen, 'r:*') as archive:
            members = archive.getmembers()
            if len(members) != len(ALLOWED_MEMBERS):
                raise ArchiveContractError('archive_member_rejected')
            names: set[str] = set()
            canonical_names: set[str] = set()
            unpacked = 0
            for member in members:
                relative = Path(member.name)
                normalized = relative.as_posix()
                canonical = unicodedata.normalize('NFKC', normalized).casefold()
                if (
                    member.name not in ALLOWED_MEMBERS
                    or normalized != member.name
                    or relative.is_absolute()
                    or '..' in relative.parts
                    or '\\' in member.name
                    or normalized in names
                    or canonical in canonical_names
                    or not member.isfile()
                    or member.mode & 0o7000
                    or not 1 <= member.size <= MAX_FILE_BYTES
                ):
                    raise ArchiveContractError('archive_member_rejected')
                names.add(normalized)
                canonical_names.add(canonical)
                unpacked += member.size
                if unpacked > MAX_UNPACKED_BYTES or unpacked > max(1, archive_size) * max_compression_ratio:
                    raise ArchiveContractError('archive_member_rejected')
            if names != ALLOWED_MEMBERS:
                raise ArchiveContractError('archive_member_rejected')
            for member in members:
                source = archive.extractfile(member)
                if source is None:
                    raise ArchiveContractError('archive_member_rejected')
                output = extraction_root / member.name
                output.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with source, output.open('xb') as target:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if written > member.size:
                            raise ArchiveContractError('archive_member_rejected')
                        target.write(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                if written != member.size:
                    raise ArchiveContractError('archive_member_rejected')
    except ArchiveContractError:
        raise
    except (OSError, tarfile.TarError) as error:
        raise ArchiveContractError('archive_member_rejected') from error


def freeze_and_validate_archive(source_path: Path, destination: Path) -> tuple[str, Path]:
    """Freeze once, validate the exact surface, and return the immutable path."""

    archive_size, digest = _freeze(source_path, destination)
    extraction_root = destination.parent / 'validated-members'
    extraction_root.mkdir(mode=0o700)
    _validate_members(destination, archive_size, extraction_root)
    return digest, destination
