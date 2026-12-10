"""Bounded immutable intake for the one-file native ShengBTE submission.

The participant can provide only the exact editable Fortran member. Intake is
streamed through a bounded decompressor, freezes the archive before parsing,
rejects links/special files/path collisions, and extracts into a fresh private
directory before the host judge compiles anything.
"""

from __future__ import annotations

import bz2
import contextlib
import gzip
import hashlib
import lzma
import os
import stat
import tarfile
import unicodedata
import zlib
from pathlib import Path
from typing import BinaryIO

ALLOWED_MEMBERS = frozenset({'Src/conductivity.f90'})
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024
MAX_UNPACKED_BYTES = 2 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100.0
_EXPANDED_METADATA_BYTES = 1024 * 1024
_READ_CHUNK = 64 * 1024


class ArchiveContractError(RuntimeError):
    """Finite archive-intake category; participant details never escape."""


class _ExpandedLimitExceeded(ValueError):
    pass


class _BoundedExpandedReader:
    """Expose a decompressor while bounding bytes consumed by tar parsing."""

    def __init__(self, stream: BinaryIO, limit: int) -> None:
        self._stream = stream
        self._limit = limit
        self._read_bytes = 0

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = _READ_CHUNK
        if size == 0:
            return b''
        remaining = self._limit - self._read_bytes
        if remaining < 0:
            raise _ExpandedLimitExceeded('archive_unpacked_size_rejected')
        try:
            chunk = self._stream.read(min(size, remaining + 1))
        except (OSError, EOFError, zlib.error, lzma.LZMAError) as error:
            raise ValueError('archive_format_rejected') from error
        if not isinstance(chunk, bytes):
            raise ValueError('archive_format_rejected')
        self._read_bytes += len(chunk)
        if self._read_bytes > self._limit:
            raise _ExpandedLimitExceeded('archive_unpacked_size_rejected')
        return chunk

    def readinto(self, buffer: bytearray | memoryview) -> int:
        chunk = self.read(len(buffer))
        buffer[:len(chunk)] = chunk
        return len(chunk)

    def tell(self) -> int:
        return self._read_bytes

    def readable(self) -> bool:
        return True

    def close(self) -> None:
        return None

    def __enter__(self) -> '_BoundedExpandedReader':
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


@contextlib.contextmanager
def _bounded_expanded_stream(path: Path, limit: int):
    with contextlib.ExitStack() as stack:
        raw = stack.enter_context(path.open('rb'))
        expanded: BinaryIO = raw
        try:
            magic = raw.read(6)
            raw.seek(0)
            if magic.startswith(b'\x1f\x8b'):
                expanded = stack.enter_context(gzip.GzipFile(fileobj=raw, mode='rb'))
            elif magic.startswith(b'BZh'):
                expanded = stack.enter_context(bz2.BZ2File(raw, mode='rb'))
            elif magic.startswith(b'\xfd7zXZ\x00'):
                expanded = stack.enter_context(lzma.LZMAFile(raw, mode='rb'))
            yield _BoundedExpandedReader(expanded, limit)
        except _ExpandedLimitExceeded:
            raise
        except (OSError, EOFError, zlib.error, lzma.LZMAError) as error:
            raise ValueError('archive_format_rejected') from error


def _identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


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
            while chunk := source.read(_READ_CHUNK):
                copied += len(chunk)
                if copied > MAX_ARCHIVE_BYTES:
                    raise ArchiveContractError('archive_too_large')
                digest.update(chunk)
                frozen.write(chunk)
            frozen.flush()
            os.fsync(frozen.fileno())
            after = os.fstat(source.fileno())
            if _identity(before) != _identity(after):
                raise ArchiveContractError('archive_changed_during_read')
    except ArchiveContractError:
        raise
    except OSError as error:
        raise ArchiveContractError('archive_format_rejected') from error
    if copied == 0:
        raise ArchiveContractError('archive_missing')
    return copied, f'sha256:{digest.hexdigest()}'


def _validate_and_extract(frozen: Path, archive_size: int, extraction_root: Path) -> None:
    expanded_limit = MAX_UNPACKED_BYTES + _EXPANDED_METADATA_BYTES
    member_count = 0
    names: set[str] = set()
    canonical_names: set[str] = set()
    unpacked = 0
    try:
        with (
            _bounded_expanded_stream(frozen, expanded_limit) as stream,
            tarfile.open(fileobj=stream, mode='r|') as archive,
        ):
            for member in archive:
                member_count += 1
                if member_count > len(ALLOWED_MEMBERS):
                    raise ArchiveContractError('archive_file_count_rejected')
                raw_name = member.name
                relative = Path(raw_name)
                normalized = relative.as_posix()
                canonical = unicodedata.normalize('NFKC', normalized).casefold()
                if (
                    not isinstance(raw_name, str)
                    or raw_name not in ALLOWED_MEMBERS
                    or normalized != raw_name
                    or '\\' in raw_name
                    or relative.is_absolute()
                    or '..' in relative.parts
                    or normalized in names
                    or canonical in canonical_names
                    or not member.isfile()
                    or member.mode & 0o7000
                    or member.size <= 0
                    or member.size > MAX_FILE_BYTES
                ):
                    raise ArchiveContractError('archive_member_rejected')
                names.add(normalized)
                canonical_names.add(canonical)
                unpacked += member.size
                if unpacked > MAX_UNPACKED_BYTES:
                    raise ArchiveContractError('archive_unpacked_size_rejected')
                if unpacked > max(1, archive_size) * MAX_COMPRESSION_RATIO:
                    raise ArchiveContractError('archive_compression_ratio_rejected')
                source = archive.extractfile(member)
                if source is None:
                    raise ArchiveContractError('archive_member_rejected')
                target = extraction_root / normalized
                if target.exists() or target.is_symlink():
                    raise ArchiveContractError('archive_member_rejected')
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with source, target.open('xb') as output:
                    os.chmod(target, 0o600)
                    written = 0
                    while chunk := source.read(_READ_CHUNK):
                        written += len(chunk)
                        if written > member.size or written > MAX_UNPACKED_BYTES:
                            raise ArchiveContractError('archive_unpacked_size_rejected')
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                if written != member.size:
                    raise ArchiveContractError('archive_member_rejected')
        if names != ALLOWED_MEMBERS:
            raise ArchiveContractError('submission_contract_rejected')
    except ArchiveContractError:
        raise
    except _ExpandedLimitExceeded as error:
        raise ArchiveContractError(str(error)) from error
    except (OSError, tarfile.TarError, ValueError) as error:
        category = str(error)
        if category not in {
            'archive_unpacked_size_rejected',
            'archive_compression_ratio_rejected',
            'archive_format_rejected',
        }:
            category = 'archive_format_rejected'
        raise ArchiveContractError(category) from error


def freeze_and_validate_archive(source_path: Path, destination: Path) -> tuple[str, Path]:
    """Freeze, validate, and extract one immutable participant source file."""
    archive_size, digest = _freeze(source_path, destination)
    extraction_root = destination.parent / 'validated-members'
    extraction_root.mkdir(mode=0o700)
    try:
        _validate_and_extract(destination, archive_size, extraction_root)
    except Exception:
        for path in extraction_root.rglob('*'):
            if path.is_file() or path.is_symlink():
                path.unlink(missing_ok=True)
        raise
    return digest, extraction_root / 'Src/conductivity.f90'
