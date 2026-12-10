"""Frozen, bounded archive intake used by both public and final judges."""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import stat
import tarfile
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path


class ArchiveRejected(ValueError):
    """Raised before an unsafe or malformed submission can be staged."""


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    max_archive_bytes: int = 64 * 1024 * 1024
    max_unpacked_bytes: int = 256 * 1024 * 1024
    max_file_bytes: int = 64 * 1024 * 1024
    max_members: int = 4096
    max_compression_ratio: float = 100.0
    max_staged_submissions: int = 128

    def __post_init__(self) -> None:
        integer_limits = (
            self.max_archive_bytes,
            self.max_unpacked_bytes,
            self.max_file_bytes,
            self.max_members,
            self.max_staged_submissions,
        )
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in integer_limits):
            raise ValueError('archive limits must be positive')
        if isinstance(self.max_compression_ratio, bool) or not isinstance(self.max_compression_ratio, (int, float)):
            raise ValueError('max_compression_ratio must be numeric')
        if not math.isfinite(self.max_compression_ratio) or self.max_compression_ratio < 1.0:
            raise ValueError('max_compression_ratio must be at least 1')


@dataclass(frozen=True, slots=True)
class SubmissionLayoutPolicy:
    """Paths controlled by the host and optional participant-editable roots."""

    protected_paths: tuple[str, ...] = ('tests', 'judge', 'private', 'baseline', 'task.toml', '.git')
    editable_roots: tuple[str, ...] = ()

    def validate(self, canonical_name: str) -> None:
        folded_name = unicodedata.normalize('NFKC', canonical_name).casefold()
        if any(
            _is_within(folded_name, unicodedata.normalize('NFKC', path).casefold()) for path in self.protected_paths
        ):
            raise ArchiveRejected(f'submission attempts to write protected path: {canonical_name}')
        if self.editable_roots and not any(
            _is_within(folded_name, unicodedata.normalize('NFKC', root).casefold()) for root in self.editable_roots
        ):
            raise ArchiveRejected(f'submission path is outside editable roots: {canonical_name}')


@dataclass(frozen=True, slots=True)
class StoredSubmission:
    submission_id: str
    archive_digest: str
    storage_root: Path
    frozen_archive: Path
    extracted_root: Path
    file_count: int
    unpacked_bytes: int


class SecureArchiveIntake:
    """Freeze one archive, then manually extract regular files into a new root."""

    def __init__(
        self,
        staging_root: Path,
        *,
        limits: ArchiveLimits,
        layout_policy: SubmissionLayoutPolicy | None = None,
    ) -> None:
        self._staging_root = Path(staging_root)
        self._limits = limits
        self._layout_policy = layout_policy or SubmissionLayoutPolicy()

    def accept(self, archive: Path) -> StoredSubmission:
        source = Path(archive)
        try:
            source_metadata = source.lstat()
        except OSError as error:
            raise ArchiveRejected('archive must be a regular file') from error
        if not stat.S_ISREG(source_metadata.st_mode):
            raise ArchiveRejected('archive must be a regular file')

        # The staging root is host-owned.  Never follow a pre-existing link or
        # silently place evidence in a caller-controlled directory.
        try:
            _assert_real_ancestor_chain(self._staging_root)
            if self._staging_root.exists() or self._staging_root.is_symlink():
                staging_metadata = self._staging_root.lstat()
                if self._staging_root.is_symlink() or not stat.S_ISDIR(staging_metadata.st_mode):
                    raise ArchiveRejected('staging root must be a real directory')
            else:
                self._staging_root.mkdir(parents=True, mode=0o700)
            os.chmod(self._staging_root, 0o700)
            _assert_real_ancestor_chain(self._staging_root)
            staging_metadata = self._staging_root.lstat()
            if self._staging_root.is_symlink() or not stat.S_ISDIR(staging_metadata.st_mode):
                raise ArchiveRejected('staging root must be a real directory')
            staged_count = sum(1 for entry in self._staging_root.iterdir() if entry.is_dir() or entry.is_symlink())
            if staged_count >= self._limits.max_staged_submissions:
                raise ArchiveRejected('submission staging quota is exhausted')
        except ArchiveRejected:
            raise
        except OSError as error:
            raise ArchiveRejected('cannot prepare staging root') from error

        submission_id = uuid.uuid4().hex
        submission_root = self._staging_root / submission_id
        try:
            submission_root.mkdir(mode=0o700, exist_ok=False)
        except FileExistsError:
            # UUID collisions are not expected, but never reuse an existing
            # directory if one is supplied by an attacker or stale process.
            submission_id = uuid.uuid4().hex
            submission_root = self._staging_root / submission_id
            submission_root.mkdir(mode=0o700, exist_ok=False)
        try:
            frozen_archive = submission_root / 'archive.bin'
            digest = self._freeze(source, frozen_archive)
            extracted_root = submission_root / 'root'
            extracted_root.mkdir(mode=0o700)
            file_count, unpacked_bytes = self._extract_tar(frozen_archive, extracted_root)
            return StoredSubmission(
                submission_id=submission_id,
                archive_digest=f'sha256:{digest}',
                storage_root=submission_root,
                frozen_archive=frozen_archive,
                extracted_root=extracted_root,
                file_count=file_count,
                unpacked_bytes=unpacked_bytes,
            )
        except Exception:
            shutil.rmtree(submission_root)
            raise

    def discard(self, stored: StoredSubmission) -> None:
        """Remove an intake produced by this instance after a later host gate fails."""
        if (
            stored.storage_root.parent != self._staging_root
            or stored.storage_root.name != stored.submission_id
            or stored.storage_root.is_symlink()
        ):
            raise ValueError('stored submission does not belong to this intake')
        shutil.rmtree(stored.storage_root)

    def _freeze(self, source: Path, destination: Path) -> str:
        digest = hashlib.sha256()
        copied = 0
        try:
            source_fd = os.open(source, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
            with os.fdopen(source_fd, 'rb') as source_handle, destination.open('xb') as destination_handle:
                before = os.fstat(source_handle.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ArchiveRejected('archive must be a regular file')
                os.chmod(destination, 0o600)
                while chunk := source_handle.read(1024 * 1024):
                    copied += len(chunk)
                    if copied > self._limits.max_archive_bytes:
                        raise ArchiveRejected('archive exceeds compressed size limit')
                    digest.update(chunk)
                    destination_handle.write(chunk)
                destination_handle.flush()
                os.fsync(destination_handle.fileno())
                after = os.fstat(source_handle.fileno())
                if (
                    before.st_dev != after.st_dev
                    or before.st_ino != after.st_ino
                    or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_ctime_ns != after.st_ctime_ns
                ):
                    raise ArchiveRejected('archive changed while it was being frozen')
        except OSError as error:
            raise ArchiveRejected(f'cannot freeze archive: {error}') from error
        if copied == 0:
            raise ArchiveRejected('archive is empty')
        return digest.hexdigest()

    def _extract_tar(self, frozen_archive: Path, destination: Path) -> tuple[int, int]:
        file_count = 0
        unpacked_bytes = 0
        member_count = 0
        compressed_bytes = frozen_archive.stat().st_size
        seen_paths: dict[str, str] = {}
        try:
            with tarfile.open(frozen_archive, mode='r:*') as archive:
                for member in archive:
                    member_count += 1
                    if member_count > self._limits.max_members:
                        raise ArchiveRejected('archive exceeds member count limit')
                    canonical_name = _canonical_member_name(member.name)
                    self._layout_policy.validate(canonical_name)
                    collision_key = unicodedata.normalize('NFKC', canonical_name).casefold()
                    if collision_key in seen_paths:
                        raise ArchiveRejected(
                            f'archive contains duplicate or case-colliding paths: '
                            f'{seen_paths[collision_key]!r} and {canonical_name!r}'
                        )
                    seen_paths[collision_key] = canonical_name
                    if member.mode & 0o7000:
                        raise ArchiveRejected('archive member has privileged file permissions')
                    if len(member.name) > 4096 or len(member.linkname or '') > 4096:
                        raise ArchiveRejected('archive member metadata is too large')
                    pax_headers = member.pax_headers or {}
                    if len(pax_headers) > 128:
                        raise ArchiveRejected('archive member extended metadata is too large')
                    if sum(len(str(key)) + len(str(value)) for key, value in pax_headers.items()) > 65_536:
                        raise ArchiveRejected('archive member extended metadata is too large')
                    if member.isdir():
                        (destination / canonical_name).mkdir(parents=True, exist_ok=True, mode=0o700)
                        continue
                    if not member.isfile():
                        raise ArchiveRejected('only regular files and directories are allowed')
                    if member.size < 0 or member.size > self._limits.max_file_bytes:
                        raise ArchiveRejected('archive member exceeds per-file size limit')
                    file_count += 1
                    unpacked_bytes += member.size
                    if unpacked_bytes > self._limits.max_unpacked_bytes:
                        raise ArchiveRejected('archive exceeds unpacked size limit')
                    if unpacked_bytes / compressed_bytes > self._limits.max_compression_ratio:
                        raise ArchiveRejected('archive exceeds compression ratio limit')
                    output = destination / canonical_name
                    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    source = archive.extractfile(member)
                    if source is None:
                        raise ArchiveRejected('archive member has no data')
                    written = 0
                    with source, output.open('xb') as target:
                        os.chmod(output, 0o600)
                        while chunk := source.read(1024 * 1024):
                            written += len(chunk)
                            if written > self._limits.max_file_bytes:
                                raise ArchiveRejected('archive member exceeds per-file size limit')
                            if written > self._limits.max_unpacked_bytes:
                                raise ArchiveRejected('archive exceeds unpacked size limit')
                            if written / compressed_bytes > self._limits.max_compression_ratio:
                                raise ArchiveRejected('archive exceeds compression ratio limit')
                            target.write(chunk)
                    if written != member.size:
                        raise ArchiveRejected('archive member size does not match its tar header')
        except (OSError, tarfile.TarError) as error:
            raise ArchiveRejected(f'invalid tar archive: {error}') from error
        if file_count == 0:
            raise ArchiveRejected('archive contains no regular files')
        return file_count, unpacked_bytes


def _canonical_member_name(raw_name: str) -> str:
    if not isinstance(raw_name, str):
        raise ArchiveRejected('archive member has an unsafe path')
    normalized = unicodedata.normalize('NFC', raw_name)
    if not normalized or '\x00' in normalized or '\\' in normalized or normalized.startswith('/'):
        raise ArchiveRejected('archive member has an unsafe path')
    parts: list[str] = []
    for part in normalized.split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            raise ArchiveRejected('archive member path traverses outside the submission root')
        parts.append(part)
    if not parts:
        raise ArchiveRejected('archive member has an empty path')
    if ':' in parts[0]:
        raise ArchiveRejected('archive member has an unsafe path')
    return '/'.join(parts)


def _is_within(candidate: str, root: str) -> bool:
    return candidate == root or candidate.startswith(f'{root}/')


def _assert_real_ancestor_chain(path: Path) -> None:
    """Reject symlinked or non-directory ancestors before staging creation."""
    cursor = path
    while True:
        try:
            metadata = cursor.lstat()
        except FileNotFoundError:
            cursor = cursor.parent
            if cursor == path:
                raise ArchiveRejected('cannot inspect staging root ancestors') from None
            continue
        except OSError as error:
            raise ArchiveRejected('cannot inspect staging root ancestors') from error
        if stat.S_ISLNK(metadata.st_mode):
            raise ArchiveRejected('staging root ancestors must not contain symlinks')
        if not stat.S_ISDIR(metadata.st_mode):
            raise ArchiveRejected('staging root ancestors must be directories')
        if cursor == cursor.parent:
            return
        cursor = cursor.parent
