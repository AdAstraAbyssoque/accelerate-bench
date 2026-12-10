#!/usr/bin/env python3
"""Freeze and safely extract the one-file miniVite native submission."""

from __future__ import annotations

import hashlib
import os
import stat
import tarfile
import unicodedata
from pathlib import Path

MAX_ARCHIVE_BYTES = 4 * 1024 * 1024
MAX_MEMBER_BYTES = 512 * 1024
MAX_COMPRESSION_RATIO = 100.0
ALLOWED_NAME = 'dspl.hpp'


class ArchiveError(ValueError):
    def __init__(self, category: str):
        super().__init__(category)
        self.category = category


def _freeze(path: Path, destination: Path) -> tuple[int, str]:
    try:
        source_fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    except OSError as error:
        raise ArchiveError('archive_missing') from error
    digest = hashlib.sha256()
    size = 0
    try:
        output_fd = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0),
            0o600,
        )
    except OSError as error:
        os.close(source_fd)
        raise ArchiveError('archive_format_rejected') from error
    try:
        with os.fdopen(source_fd, 'rb') as source, os.fdopen(output_fd, 'wb') as output:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size <= 0:
                raise ArchiveError('archive_missing')
            while chunk := source.read(64 * 1024):
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES:
                    raise ArchiveError('archive_too_large')
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
            after = os.fstat(source.fileno())
            identity = lambda value: (
                value.st_dev,
                value.st_ino,
                value.st_size,
                value.st_mtime_ns,
                value.st_ctime_ns,
            )
            if identity(before) != identity(after):
                raise ArchiveError('archive_changed_during_read')
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return size, f'sha256:{digest.hexdigest()}'


def extract_submission(archive_path: Path, destination: Path) -> tuple[Path, str]:
    frozen = destination.parent / '.frozen-submission.tar'
    try:
        archive_size, archive_digest = _freeze(archive_path, frozen)
        with tarfile.open(frozen, 'r:*') as archive:
            members = archive.getmembers()
            if len(members) != 1:
                raise ArchiveError('archive_file_count_rejected')
            member = members[0]
            raw_name = member.name
            normalized = Path(raw_name).as_posix()
            canonical = unicodedata.normalize('NFKC', normalized).casefold()
            if (
                not raw_name
                or '\x00' in raw_name
                or '\\' in raw_name
                or Path(raw_name).is_absolute()
                or '..' in Path(raw_name).parts
                or normalized != ALLOWED_NAME
                or canonical != ALLOWED_NAME.casefold()
                or not member.isfile()
                or member.mode & 0o7000
                or not 0 < member.size <= MAX_MEMBER_BYTES
                or member.size > archive_size * MAX_COMPRESSION_RATIO
            ):
                raise ArchiveError('archive_member_rejected')
            source = archive.extractfile(member)
            if source is None:
                raise ArchiveError('archive_member_rejected')
            destination.mkdir(parents=True, mode=0o700, exist_ok=False)
            target = destination / ALLOWED_NAME
            descriptor = os.open(
                target,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0),
                0o600,
            )
            written = 0
            with source, os.fdopen(descriptor, 'wb') as output:
                while chunk := source.read(64 * 1024):
                    written += len(chunk)
                    if written > MAX_MEMBER_BYTES:
                        raise ArchiveError('archive_member_rejected')
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if written != member.size:
                raise ArchiveError('archive_member_rejected')
            return target, archive_digest
    except ArchiveError:
        raise
    except (OSError, tarfile.TarError) as error:
        raise ArchiveError('archive_format_rejected') from error
    finally:
        frozen.unlink(missing_ok=True)
