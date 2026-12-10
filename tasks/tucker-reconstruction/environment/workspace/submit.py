#!/usr/bin/env python3
"""Archive-only public judge client for IPC and Compose sidecar hosts."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import math
import os
import stat
import tarfile
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

MEMBERS = ['solver.py', 'build.sh', 'tensor_app.py', 'run_workflow.py', 'application/tucker_bridge.c', 'tapp/.github/workflows/cmake.yml', 'tapp/.gitignore', 'tapp/AUTHORS.md', 'tapp/CMakeLists.txt', 'tapp/LICENSE.md', 'tapp/README.md', 'tapp/api/CMakeLists.txt', 'tapp/api/include/tapp.h', 'tapp/api/include/tapp/attributes.h', 'tapp/api/include/tapp/datatype.h', 'tapp/api/include/tapp/error.h', 'tapp/api/include/tapp/executor.h', 'tapp/api/include/tapp/handle.h', 'tapp/api/include/tapp/product.h', 'tapp/api/include/tapp/status.h', 'tapp/api/include/tapp/tensor.h', 'tapp/api/include/tapp/util.h', 'tapp/cmake/tapp-config.cmake.in', 'tapp/examples/README.md', 'tapp/examples/driver/driver.c', 'tapp/examples/exercise_contraction/answers/exercise_contraction_answers.c', 'tapp/examples/exercise_contraction/exercise_contraction.c', 'tapp/examples/exercise_tucker/numpy_tucker/example_img.png', 'tapp/examples/exercise_tucker/numpy_tucker/exercise_tucker_numpy.py', 'tapp/examples/exercise_tucker/tapp_tucker/answers/example_img.png', 'tapp/examples/exercise_tucker/tapp_tucker/answers/exercise_tucker_answers.c', 'tapp/examples/exercise_tucker/tapp_tucker/answers/exercise_tucker_answers.h', 'tapp/examples/exercise_tucker/tapp_tucker/answers/exercise_tucker_tapp_answers.py', 'tapp/examples/exercise_tucker/tapp_tucker/example_img.png', 'tapp/examples/exercise_tucker/tapp_tucker/exercise_tucker.c', 'tapp/examples/exercise_tucker/tapp_tucker/exercise_tucker.h', 'tapp/examples/exercise_tucker/tapp_tucker/exercise_tucker_tapp.py', 'tapp/reference_implementation/CMakeLists.txt', 'tapp/reference_implementation/include/ref_impl.h', 'tapp/reference_implementation/src/error.c', 'tapp/reference_implementation/src/executor.c', 'tapp/reference_implementation/src/handle.c', 'tapp/reference_implementation/src/product.c', 'tapp/reference_implementation/src/tensor.c', 'tapp/reference_implementation/tblis_bindings/tblis_bind.cpp', 'tapp/reference_implementation/tblis_bindings/tblis_bind.h', 'tapp/test/consume/CMakeLists.txt', 'tapp/test/consume/smoke.c', 'tapp/test/demo.c', 'tapp/test/exercise.c', 'tapp/test/helpers.c', 'tapp/test/helpers.h', 'tapp/test/test.c', 'tapp/test/test.cpp', 'tapp/test/test.h', 'tapp/test/test.py']
ENDPOINT = "http://public-judge:8080/v1/submit"
REQUEST_SCHEMA = "accelbench.public_submission.v2"
REQUEST_DIR = Path("/public_judge/requests")
RESPONSE_DIR = Path("/public_judge/responses")
MAX_MEMBER_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
IPC_WAIT_SECONDS = 1800.0
HTTP_WAIT_SECONDS = 300.0
FAILURE_CODES = frozenset({
    "", "request_invalid", "request_queue_full", "archive_invalid",
    "archive_too_large", "build_failed", "correctness_failed",
    "result_invalid", "resource_violation", "judge_timeout", "judge_failed",
    "internal_error", "public_judge_unreachable", "public_evaluation_failed",
    "public_fixture_unavailable", "public_evaluation_unavailable",
    "submission_member_rejected", "submission_member_changed", "client_error",
    "client_timeout", "archive_missing", "archive_changed_during_read",
    "public_result_schema_rejected", "native_build_failed",
    "candidate_output_rejected", "candidate_process_failed",
    "correctness_mismatch", "deterministic_replay_mismatch",
})
RESPONSE_FIELDS = frozenset({
    "schema", "schema_version", "profile", "status", "formal_status", "correct",
    "case_count", "case_family_count", "correct_case_count", "unique_case_count",
    "deterministic_replay_passed",
    "reward", "correctness_reward", "public_correctness_reward", "runtime_seconds",
    "baseline_runtime_seconds", "speedup", "diagnostic_baseline_seconds",
    "diagnostic_baseline_speedup", "submitted_runtime_seconds",
    "submitted_batch_runtime_seconds", "submitted_individual_runtime_seconds",
    "max_abs_error", "batch_api_checked", "batch_api_correct", "gpu_violation_count",
    "build_runtime_seconds", "total_wall_clock_seconds",
    "request_id", "failure_reason", "error_category",
    "error_code", "public_note", "hint", "verifier_exit_code",
})
FLOAT_FIELDS = frozenset({
    "reward", "correctness_reward", "public_correctness_reward", "runtime_seconds",
    "baseline_runtime_seconds", "speedup", "diagnostic_baseline_seconds",
    "diagnostic_baseline_speedup", "submitted_runtime_seconds",
    "submitted_batch_runtime_seconds", "submitted_individual_runtime_seconds",
    "max_abs_error", "build_runtime_seconds", "total_wall_clock_seconds",
})
INT_FIELDS = frozenset({
    "case_count", "case_family_count", "correct_case_count", "unique_case_count",
    "gpu_violation_count", "verifier_exit_code",
})
BOOL_FIELDS = frozenset({"correct", "batch_api_checked", "batch_api_correct", "deterministic_replay_passed"})
REQUEST_ID_RE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


class _NotReady(RuntimeError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RuntimeError("result_invalid")
        result[key] = value
    return result


def _has_public_receipt(value: dict[str, Any]) -> bool:
    """Reject a host response that claims a pass without semantic coverage."""
    if value.get("correct") is not True:
        return False
    receipt = value.get("semantic_receipt")
    if receipt is None:
        receipt = value
    elif not isinstance(receipt, dict):
        return False
    if value.get("semantic_receipt") is not None:
        expected = {"schema", "case_count", "unique_case_count", "case_family_count", "correct_case_count", "deterministic_replay_passed"}
        if set(receipt) != expected or receipt.get("schema") != "accelbench.public-coverage-receipt.v1":
            return False
    def count(name: str) -> int | None:
        item = receipt.get(name)
        return item if type(item) is int and 0 <= item <= 100000 else None
    cases = count("case_count")
    return (
        cases is not None
        and cases > 0
        and count("unique_case_count") == cases
        and count("correct_case_count") == cases
        and count("case_family_count") is not None
        and count("case_family_count") > 0
        and count("case_family_count") <= cases
        and receipt.get("deterministic_replay_passed") is True
    )


def _finite_json(raw: bytes) -> Any:
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
    )


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _open_regular(path: Path, flags: int = os.O_RDONLY) -> tuple[int, os.stat_result]:
    fd = -1
    try:
        fd = os.open(path, flags | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0))
        info = os.fstat(fd)
    except OSError as error:
        if fd >= 0:
            os.close(fd)
        raise RuntimeError("submission_member_rejected") from error
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise RuntimeError("submission_member_rejected")
    return fd, info


def _close_descriptors(descriptors: list[int]) -> None:
    """Close a list of directory descriptors without masking the real error."""
    while descriptors:
        descriptor = descriptors.pop()
        try:
            os.close(descriptor)
        except OSError:
            pass


def _member_parts(relative: str) -> tuple[str, ...]:
    """Return canonical POSIX components for an app member.

    ``Path.resolve`` followed by a normal path open is not a confinement
    primitive: an attacker can swap an intermediate directory between those
    operations.  Reject ambiguous spellings here and resolve each component
    with ``openat(2)`` below instead.
    """
    if not isinstance(relative, str) or not relative or "\x00" in relative or "\\" in relative:
        raise RuntimeError("submission_member_rejected")
    path = Path(relative)
    if (
        path.is_absolute()
        or path.as_posix() != relative
        or any(part in {"", ".", ".."} for part in relative.split("/"))
        or any(ord(char) < 0x20 for char in relative)
    ):
        raise RuntimeError("submission_member_rejected")
    return tuple(relative.split("/"))


def _open_member_beneath(root: Path, relative: str) -> tuple[int, os.stat_result]:
    """Open a regular member without following an intermediate symlink.

    The returned file descriptor pins the inode.  Every parent component is
    opened with ``O_DIRECTORY|O_NOFOLLOW`` and subsequent lookups are made
    relative to that descriptor, so a rename/symlink race cannot escape the
    participant root after validation.
    """
    parts = _member_parts(relative)
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise RuntimeError("submission_member_rejected")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    file_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    directories: list[int] = []
    descriptor = -1
    try:
        parent = os.open(root, directory_flags)
        directories.append(parent)
        for component in parts[:-1]:
            child = os.open(component, directory_flags, dir_fd=parent)
            directories.append(child)
            parent = child
        descriptor = os.open(parts[-1], file_flags, dir_fd=parent)
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise RuntimeError("submission_member_rejected")
        _close_descriptors(directories)
        return descriptor, metadata
    except RuntimeError:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                pass
        _close_descriptors(directories)
        raise
    except OSError as error:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                pass
        _close_descriptors(directories)
        raise RuntimeError("submission_member_rejected") from error


class _ArchiveBytes(bytes):
    """Immutable in-memory archive with a tiny legacy ``read_bytes`` shim."""

    def read_bytes(self) -> bytes:
        return bytes(self)


def _archive_app(root: Path) -> _ArchiveBytes:
    """Create a deterministic archive of exactly the editable members."""
    if not root.is_dir() or root.is_symlink():
        raise RuntimeError("submission_member_rejected")
    destination = io.BytesIO()
    total = 0
    seen: set[str] = set()
    with gzip.GzipFile(fileobj=destination, mode="wb", filename="", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as bundle:
            for member in MEMBERS:
                if not isinstance(member, str) or not member or member in seen:
                    raise RuntimeError("submission_member_rejected")
                fd, before = _open_member_beneath(root, member)
                try:
                    if not 1 <= before.st_size <= MAX_MEMBER_BYTES:
                        raise RuntimeError("submission_member_rejected")
                    total += before.st_size
                    if total > MAX_ARCHIVE_BYTES:
                        raise RuntimeError("submission_archive_too_large")
                    item = tarfile.TarInfo(member)
                    item.size = before.st_size
                    item.mode = 0o600
                    item.mtime = 0
                    with os.fdopen(fd, "rb", closefd=True) as stream:
                        fd = -1
                        bundle.addfile(item, stream)
                        after = os.fstat(stream.fileno())
                finally:
                    if fd >= 0:
                        os.close(fd)
                if _identity(before) != _identity(after):
                    raise RuntimeError("submission_member_changed")
                seen.add(member)
    payload = destination.getvalue()
    if not 1 <= len(payload) <= MAX_ARCHIVE_BYTES:
        raise RuntimeError("submission_archive_too_large")
    return _ArchiveBytes(payload)


def _archive_bytes_snapshot(source: bytes | bytearray | memoryview) -> tuple[bytes, str]:
    payload = bytes(source)
    if not 1 <= len(payload) <= MAX_ARCHIVE_BYTES:
        raise RuntimeError("submission_archive_too_large")
    return payload, ""


def _copy_archive(source: Path | bytes, destination: Path) -> tuple[int, str]:
    if isinstance(source, (bytes, bytearray, memoryview)):
        payload, digest = _archive_bytes_snapshot(source)
        output_fd = -1
        try:
            output_fd = os.open(
                destination,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
                0o600,
            )
            with os.fdopen(output_fd, "wb", closefd=True) as output:
                output_fd = -1
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            return len(payload), digest
        finally:
            if output_fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(output_fd)
    fd, before = _open_regular(source)
    if not 1 <= before.st_size <= MAX_ARCHIVE_BYTES:
        os.close(fd)
        raise RuntimeError("submission_archive_too_large")
    copied = 0
    output_fd = -1
    try:
        output_fd = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
        with os.fdopen(fd, "rb", closefd=True) as stream, os.fdopen(output_fd, "wb", closefd=True) as output:
            fd = -1
            output_fd = -1
            while chunk := stream.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_ARCHIVE_BYTES:
                    raise RuntimeError("submission_archive_too_large")
                output.write(chunk)
            after = os.fstat(stream.fileno())
            if copied != before.st_size or _identity(before) != _identity(after):
                raise RuntimeError("submission_member_changed")
            output.flush()
            os.fsync(output.fileno())
    finally:
        if fd >= 0:
            os.close(fd)
        if output_fd >= 0:
            with contextlib.suppress(OSError):
                os.close(output_fd)
    return copied, ""


def _read_archive_snapshot(source: Path | bytes) -> tuple[bytes, str]:
    """Read a caller-supplied archive from one pinned inode.

    ``Path.read_bytes`` follows a final symlink and has no size/identity
    check.  The HTTP transport used to rely on it, allowing a replacement or
    an oversized file to race the request body.  Keep the source descriptor
    open for the complete bounded read and verify both size and inode
    metadata before returning bytes to the transport.
    """
    if isinstance(source, (bytes, bytearray, memoryview)):
        return _archive_bytes_snapshot(source)
    try:
        fd, before = _open_regular(source)
    except RuntimeError as error:
        raise RuntimeError("archive_missing") from error
    if not 1 <= before.st_size <= MAX_ARCHIVE_BYTES:
        os.close(fd)
        raise RuntimeError("submission_archive_too_large")
    chunks: list[bytes] = []
    copied = 0
    try:
        with os.fdopen(fd, "rb", closefd=True) as stream:
            fd = -1
            while chunk := stream.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_ARCHIVE_BYTES:
                    raise RuntimeError("submission_archive_too_large")
                chunks.append(chunk)
            after = os.fstat(stream.fileno())
        if copied != before.st_size or _identity(before) != _identity(after):
            raise RuntimeError("archive_changed_during_read")
    finally:
        if fd >= 0:
            os.close(fd)
    payload = b"".join(chunks)
    if not payload:
        raise RuntimeError("submission_archive_invalid")
    return payload, ""


def _publish_exclusive(staged: Path, destination: Path) -> None:
    try:
        os.link(staged, destination, follow_symlinks=False)
        staged.unlink()
    except OSError as error:
        raise RuntimeError("request_invalid") from error


def _write_request(path: Path, request: dict[str, Any]) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o400)
        with os.fdopen(fd, "wb", closefd=True) as stream:
            fd = -1
            stream.write((json.dumps(request, sort_keys=True, separators=(",", ":")) + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as error:
        raise RuntimeError("request_invalid") from error
    finally:
        if "fd" in locals() and fd >= 0:
            os.close(fd)


def _real_dir(path: Path) -> bool:
    try:
        parent = path.parent.lstat()
        current = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(parent.st_mode) and not stat.S_ISLNK(parent.st_mode) and stat.S_ISDIR(current.st_mode) and not stat.S_ISLNK(current.st_mode)


def _ipc_available() -> bool:
    # The presence of both provider-owned directories is the explicit host
    # capability signal.  Do not probe DNS/network and do not switch transport
    # after an IPC request has been published.
    return _real_dir(REQUEST_DIR) and _real_dir(RESPONSE_DIR)


def _validate_result(value: Any, *, request_id: str | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RuntimeError("result_invalid")
    if any(key not in RESPONSE_FIELDS for key in value):
        raise RuntimeError("result_invalid")
    for key in FLOAT_FIELDS:
        item = value.get(key)
        if item is not None and (isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(float(item)) or float(item) < 0):
            raise RuntimeError("result_invalid")
    for key in INT_FIELDS:
        item = value.get(key)
        if item is not None and (isinstance(item, bool) or not isinstance(item, int) or item < 0 or item > 1000000):
            raise RuntimeError("result_invalid")
    if "correct" in value and type(value["correct"]) is not bool:
        raise RuntimeError("result_invalid")
    for key in BOOL_FIELDS - {"correct"}:
        if key in value and type(value[key]) is not bool:
            raise RuntimeError("result_invalid")
    if request_id is not None and value.get("request_id") != request_id:
        raise RuntimeError("result_invalid")
    failure = value.get("failure_reason", value.get("error_category", ""))
    if failure is None:
        failure = ""
    if not isinstance(failure, str) or failure not in FAILURE_CODES:
        raise RuntimeError("result_invalid")
    if value.get("correct") is True:
        if not _has_public_receipt(value):
            raise RuntimeError("public_result_schema_rejected")
        if value.get("reward", value.get("correctness_reward", 1.0)) is not None and float(value.get("reward", 0.0)) < 0:
            raise RuntimeError("result_invalid")
    elif "reward" in value and value["reward"] not in (None, 0, 0.0):
        raise RuntimeError("result_invalid")
    return dict(value)


def _read_response(path: Path, request_id: str) -> dict[str, Any]:
    fd, before = _open_regular(path)
    try:
        if before.st_size <= 0 or before.st_size > MAX_RESPONSE_BYTES or before.st_mode & 0o022:
            raise _NotReady()
        with os.fdopen(fd, "rb", closefd=True) as stream:
            fd = -1
            raw = stream.read(MAX_RESPONSE_BYTES + 1)
            after = os.fstat(stream.fileno())
        if len(raw) != before.st_size or len(raw) > MAX_RESPONSE_BYTES or _identity(before) != _identity(after):
            raise _NotReady()
        try:
            value = _finite_json(raw)
        except (UnicodeError, ValueError, json.JSONDecodeError) as error:
            raise _NotReady() from error
        return _validate_result(value, request_id=request_id)
    finally:
        if fd >= 0:
            os.close(fd)


def _submit_ipc(source: Path | bytes) -> dict[str, Any]:
    # Both directories are provider-owned capability mounts.  Never proceed
    # when either path is absent or a symlink: otherwise a participant could
    # redirect the archive/request into an arbitrary writable directory.
    if not _real_dir(REQUEST_DIR) or not _real_dir(RESPONSE_DIR):
        raise RuntimeError("request_invalid")
    request_id = uuid.uuid4().hex
    archive = REQUEST_DIR / f"{request_id}.tar.gz"
    request = REQUEST_DIR / f"{request_id}.json"
    response = RESPONSE_DIR / f"{request_id}.json"
    archive_tmp = REQUEST_DIR / f".{request_id}.archive.part"
    request_tmp = REQUEST_DIR / f".{request_id}.request.part"
    if any(path.exists() or path.is_symlink() for path in (archive, request, response, archive_tmp, request_tmp)):
        raise RuntimeError("request_invalid")
    try:
        _, digest = _copy_archive(source, archive_tmp)
        _publish_exclusive(archive_tmp, archive)
        _write_request(request_tmp, {"schema": REQUEST_SCHEMA, "request_id": request_id, "archive_path": f"/public_judge/requests/{request_id}.tar.gz"})
        _publish_exclusive(request_tmp, request)
        deadline = time.monotonic() + IPC_WAIT_SECONDS
        while time.monotonic() < deadline:
            if response.is_file() and not response.is_symlink():
                try:
                    # The provider-owned IPC response is still an untrusted
                    # transport boundary from the participant's point of
                    # view.  Apply the same public projection as the HTTP
                    # sidecar: evaluator/bridge reward, baseline and
                    # speedup fields are diagnostic inputs only and can
                    # never cross back as a score.
                    result = _http_projection(_read_response(response, request_id), digest)
                    result["request_id"] = request_id
                    return _validate_result(result, request_id=request_id)
                except _NotReady:
                    time.sleep(0.05)
                    continue
            time.sleep(0.25)
        raise TimeoutError("client_timeout")
    finally:
        archive_tmp.unlink(missing_ok=True)
        request_tmp.unlink(missing_ok=True)


def _http_projection(value: Any, digest: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RuntimeError("result_invalid")
    result = {key: value[key] for key in RESPONSE_FIELDS if key in value}
    result["schema"] = "accelbench.public-result.v2"
    result["profile"] = "public"
    result["formal_status"] = "not_formal"
    result["reward"] = 0.0
    result["baseline_runtime_seconds"] = None
    result["speedup"] = None
    # IPC responses are provider-owned but still cross an untrusted transport
    # boundary.  Do not let a buggy/forged bridge response turn a bare
    # ``correct=true`` into participant feedback; require the same semantic
    # coverage tuple used by the HTTP sidecar.
    if value.get("correct") is True and not _has_public_receipt(value):
        result["correct"] = False
        result["correct_case_count"] = 0
        result["unique_case_count"] = 0
        result["deterministic_replay_passed"] = False
        result["failure_reason"] = "public_result_schema_rejected"
        result["error_category"] = "public_result_schema_rejected"
    elif value.get("correct") is True:
        # A nested receipt is intentionally not exposed as an opaque object,
        # but its host-checkable counters still belong in the flat response
        # ABI.  Copy only the exact fields accepted by ``_has_public_receipt``
        # so a source-controlled diagnostic cannot cross this boundary.
        receipt = value.get("semantic_receipt")
        receipt = receipt if isinstance(receipt, dict) else value
        for key in ("case_count", "unique_case_count", "case_family_count", "correct_case_count", "deterministic_replay_passed"):
            if key in receipt:
                result[key] = receipt[key]
    result["public_correctness_reward"] = 1.0 if result.get("correct") is True else 0.0
    failure = result.get("failure_reason", result.get("error_category", ""))
    if not isinstance(failure, str) or failure not in FAILURE_CODES:
        failure = "" if value.get("correct") is True else "public_evaluation_failed"
    if result.get("correct") is True:
        result["failure_reason"] = ""
        result["error_category"] = None
    else:
        result["failure_reason"] = failure or "public_evaluation_failed"
        result["error_category"] = result["failure_reason"]
    hint = result.get("hint")
    if isinstance(hint, str):
        hint = " ".join(hint.split())[:240]
        if hint and all(character.isalnum() or character in " _.,;()-" for character in hint):
            result["hint"] = hint
        else:
            result.pop("hint", None)
    else:
        result.pop("hint", None)
    if not isinstance(result.get("case_count"), int) or isinstance(result.get("case_count"), bool):
        result["case_count"] = 0
    result["case_count"] = max(0, min(result["case_count"], 100000))
    if not isinstance(result.get("case_family_count"), int) or isinstance(result.get("case_family_count"), bool):
        result["case_family_count"] = 0
    result["case_family_count"] = max(0, min(result["case_family_count"], 100000))
    if result.get("correct") is True and result["case_count"] == 0:
        result["correct"] = False
        result["public_correctness_reward"] = 0.0
        result["failure_reason"] = "public_fixture_unavailable"
        result["error_category"] = "public_fixture_unavailable"
    return _validate_result(result)


def _submit_http(source: Path | bytes) -> dict[str, Any]:
    import urllib.error
    import urllib.request

    payload, digest = _read_archive_snapshot(source)
    request = urllib.request.Request(ENDPOINT, data=payload, method="POST", headers={"Content-Type": "application/gzip", "Content-Length": str(len(payload))})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        # Compose guarantees that the sidecar container has started, while its
        # Python listener may still be entering accept(). Retry only transport
        # refusal during that bounded readiness window; an accepted request is
        # never replayed.
        readiness_deadline = time.monotonic() + 30.0
        while True:
            try:
                response = opener.open(request, timeout=HTTP_WAIT_SECONDS)
                break
            except urllib.error.HTTPError:
                # The server accepted and answered this request. Never replay
                # an evaluation merely because its HTTP status is non-2xx.
                raise
            except (OSError, urllib.error.URLError, TimeoutError):
                if time.monotonic() >= readiness_deadline:
                    raise
                time.sleep(0.2)
        with response:
            length = response.headers.get("Content-Length")
            if length is not None and (not length.isdigit() or int(length) > MAX_RESPONSE_BYTES):
                raise RuntimeError("result_invalid")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("result_invalid")
        return _http_projection(_finite_json(raw), digest)
    except (OSError, urllib.error.URLError, TimeoutError, UnicodeError, ValueError, json.JSONDecodeError) as error:
        raise RuntimeError("public_judge_unreachable") from error


def submit_public(solution_archive: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    if solution_archive is None:
        # Keep the generated submission in memory.  Returning a pathname
        # from a world-writable temp directory creates a replacement
        # window in which a surviving participant process can swap the
        # archive before the HTTP/IPC transport reads it.
        source: Path | bytes = _archive_app(Path(os.environ.get("APP_DIR", "/app")))
    elif isinstance(solution_archive, (bytes, bytearray, memoryview)):
        source = bytes(solution_archive)
    else:
        source = Path(solution_archive)
    if _ipc_available():
        return _submit_ipc(source)
    return _submit_http(source)


def _failure(reason: str) -> dict[str, Any]:
    if reason not in FAILURE_CODES:
        reason = "client_error"
    return {"schema": "accelbench.public-result.v2", "profile": "public", "formal_status": "not_formal", "correct": False, "case_count": 0, "case_family_count": 0, "reward": 0.0, "public_correctness_reward": 0.0, "failure_reason": reason, "error_category": reason}


def main() -> int:
    parser = argparse.ArgumentParser(description="Submit one archive to the host-owned public judge.")
    parser.add_argument("archive", nargs="?", type=Path)
    parser.add_argument("--json", dest="json_path", type=Path)
    args = parser.parse_args()
    try:
        result = submit_public(args.archive)
    except TimeoutError:
        result = _failure("client_timeout")
    except Exception as error:
        result = _failure(str(error))
    output = json.dumps(result, sort_keys=True, allow_nan=False)
    print(output)
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.json_path.with_name("." + args.json_path.name + ".tmp")
        temporary.write_text(output + "\n", encoding="utf-8")
        os.replace(temporary, args.json_path)
    return 0 if result.get("correct") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
