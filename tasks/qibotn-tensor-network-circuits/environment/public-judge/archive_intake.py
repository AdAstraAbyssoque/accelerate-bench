#!/usr/bin/env python3
"""Immutable, bounded tar intake shared by public and hidden adapters."""
from __future__ import annotations

import contextlib
import json
import os
import stat
import tarfile
import unicodedata
from pathlib import Path

MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_MEMBER_BYTES = 128 * 1024 * 1024
MAX_UNPACKED_BYTES = 256 * 1024 * 1024
MAX_MEMBERS = 256
MAX_COMPRESSION_RATIO = 100.0
_CONFIG_PATH = Path(os.environ.get("ACCELBENCH_PUBLIC_CONFIG", "/opt/judge/config.json"))
try:
    _CONFIG = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    REQUIRED = frozenset(_CONFIG["members"])
    OPTIONAL = frozenset(_CONFIG.get("optional_members", []))
    ALLOWED = REQUIRED | OPTIONAL
except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
    raise RuntimeError("public judge member contract unavailable") from error
if not REQUIRED or REQUIRED & OPTIONAL or any(not isinstance(item, str) or not item for item in ALLOWED):
    raise RuntimeError("public judge member contract invalid")


class ArchiveRejected(ValueError):
    pass


def _open_output_parent(root_fd: int, parts: tuple[str, ...]) -> tuple[int, str]:
    """Open a member's parent without following an intermediate symlink.

    A pathname check followed by ``mkdir``/``open`` is vulnerable to a
    rename-and-symlink race.  Keep a descriptor for every directory and make
    the final file relative to that pinned descriptor.  The caller owns the
    returned descriptor.
    """
    if not parts:
        raise ArchiveRejected("archive_member_rejected")
    # ``O_NOFOLLOW`` and ``O_DIRECTORY`` are the confinement primitive here;
    # silently treating a platform without either flag as safe would turn the
    # descriptor-relative code back into a pathname race.  Harbor's supported
    # Linux images provide both, and unsupported hosts should fail closed.
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise ArchiveRejected("archive_member_rejected")
    directory_flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | getattr(os, "O_CLOEXEC", 0)
    )
    parent = os.dup(root_fd)
    try:
        for component in parts[:-1]:
            try:
                child = os.open(component, directory_flags, dir_fd=parent)
            except FileNotFoundError:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=parent)
                except FileExistsError:
                    # A concurrent creator may have won the race.  Re-open
                    # with O_DIRECTORY|O_NOFOLLOW and fail if it is unsafe.
                    pass
                child = os.open(component, directory_flags, dir_fd=parent)
            except OSError as error:
                raise ArchiveRejected("archive_member_rejected") from error
            os.close(parent)
            parent = child
        return parent, parts[-1]
    except ArchiveRejected:
        with contextlib.suppress(OSError):
            os.close(parent)
        raise
    except OSError as error:
        with contextlib.suppress(OSError):
            os.close(parent)
        raise ArchiveRejected("archive_member_rejected") from error


def _freeze(source: Path, destination: Path) -> int:
    try:
        fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise ArchiveRejected("archive_missing") from error
    copied = 0
    output_fd = -1
    try:
        output_fd = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
        with os.fdopen(fd, "rb", closefd=True) as stream, os.fdopen(output_fd, "wb", closefd=True) as frozen:
            # The context manager now owns the source descriptor.  Mark it so
            # the exceptional path below cannot close/reuse it a second time.
            fd = -1
            output_fd = -1
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ArchiveRejected("archive_missing")
            while chunk := stream.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_ARCHIVE_BYTES:
                    raise ArchiveRejected("archive_too_large")
                frozen.write(chunk)
            frozen.flush()
            os.fsync(frozen.fileno())
            after = os.fstat(stream.fileno())
            identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
            if identity(before) != identity(after) or copied != before.st_size:
                raise ArchiveRejected("archive_changed_during_read")
    except ArchiveRejected:
        raise
    except OSError as error:
        raise ArchiveRejected("archive_format_rejected") from error
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        if output_fd >= 0:
            with contextlib.suppress(OSError):
                os.close(output_fd)
    if copied == 0:
        raise ArchiveRejected("archive_missing")
    return copied


def extract_archive(source: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=False)
    frozen = destination.parent / ".frozen-submission.tar"
    try:
        archive_size = _freeze(source, frozen)
        with tarfile.open(frozen, "r:*") as bundle:
            members = bundle.getmembers()
            if not 1 <= len(members) <= MAX_MEMBERS:
                raise ArchiveRejected("archive_member_rejected")
            names: set[str] = set()
            canonical: set[str] = set()
            unpacked = 0
            for member in members:
                raw = member.name
                normalized = Path(raw).as_posix()
                folded = unicodedata.normalize("NFKC", normalized).casefold()
                relative = Path(raw)
                if (
                    raw not in ALLOWED
                    or normalized != raw
                    or not raw
                    or "\\" in raw
                    or "\x00" in raw
                    or relative.is_absolute()
                    or ".." in relative.parts
                    or raw in names
                    or folded in canonical
                    or not member.isfile()
                    or member.mode & 0o7000
                    or not 1 <= member.size <= MAX_MEMBER_BYTES
                ):
                    raise ArchiveRejected("archive_member_rejected")
                names.add(raw)
                canonical.add(folded)
                unpacked += member.size
                if unpacked > MAX_UNPACKED_BYTES or unpacked > max(1, archive_size) * MAX_COMPRESSION_RATIO:
                    raise ArchiveRejected("archive_unpacked_size_rejected")
            if not REQUIRED <= names or not names <= ALLOWED:
                raise ArchiveRejected("archive_member_rejected")
            # Keep extraction descriptor-relative.  The destination is fresh,
            # but the evaluator may run beside an untrusted participant; a
            # path-based ``target.parent.mkdir``/``target.open`` pair leaves a
            # directory-swap window.  O_NOFOLLOW on every component closes it.
            if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
                raise ArchiveRejected("archive_member_rejected")
            root_flags = (
                os.O_RDONLY
                | os.O_DIRECTORY
                | os.O_NOFOLLOW
                | getattr(os, "O_CLOEXEC", 0)
            )
            try:
                root_fd = os.open(destination, root_flags)
            except OSError as error:
                raise ArchiveRejected("archive_member_rejected") from error
            try:
                for member in members:
                    source_stream = bundle.extractfile(member)
                    if source_stream is None:
                        raise ArchiveRejected("archive_member_rejected")
                    parts = tuple(member.name.split("/"))
                    parent_fd, leaf = _open_output_parent(root_fd, parts)
                    output_fd = -1
                    try:
                        with source_stream:
                            try:
                                output_fd = os.open(
                                    leaf,
                                    os.O_WRONLY
                                    | os.O_CREAT
                                    | os.O_EXCL
                                    | getattr(os, "O_NOFOLLOW", 0)
                                    | getattr(os, "O_CLOEXEC", 0),
                                    0o600,
                                    dir_fd=parent_fd,
                                )
                                written = 0
                                with os.fdopen(output_fd, "wb", closefd=True) as output:
                                    output_fd = -1
                                    while chunk := source_stream.read(1024 * 1024):
                                        written += len(chunk)
                                        if written > member.size:
                                            raise ArchiveRejected("archive_member_rejected")
                                        output.write(chunk)
                                    output.flush()
                                    os.fsync(output.fileno())
                                    final_size = os.fstat(output.fileno()).st_size
                                if written != member.size or final_size != member.size:
                                    raise ArchiveRejected("archive_member_rejected")
                                # The descriptor was opened with mode 0600;
                                # no pathname lookup is needed after extraction.
                            except OSError as error:
                                raise ArchiveRejected("archive_member_rejected") from error
                    finally:
                        if output_fd >= 0:
                            with contextlib.suppress(OSError):
                                os.close(output_fd)
                        with contextlib.suppress(OSError):
                            os.close(parent_fd)
            finally:
                with contextlib.suppress(OSError):
                    os.close(root_fd)
        return destination
    except ArchiveRejected:
        raise
    except (OSError, tarfile.TarError, EOFError) as error:
        raise ArchiveRejected("archive_format_rejected") from error
    finally:
        try:
            frozen.unlink()
        except OSError:
            pass
