#!/usr/bin/env python3
from __future__ import annotations

import gzip
import contextlib
import hashlib
import io
import json
import math
import os
import re
import selectors
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path


MAX_MEMBER_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
SAFE_FAILURES = frozenset({
    "judge_contract_rejected", "submission_member_rejected", "submission_member_changed",
    "submission_archive_invalid", "submission_archive_too_large", "public_evaluation_failed",
    "public_evaluation_timeout", "public_fixture_unavailable", "public_judge_unreachable",
    "archive_missing", "archive_too_large", "archive_changed_during_read", "archive_format_rejected",
    "archive_member_rejected", "archive_unpacked_size_rejected", "solver_missing", "solver_import_failed",
    "solver_api_missing", "correctness_mismatch", "public_fixture_schema_rejected", "public_evaluation_unavailable",
    "native_build_failed", "native_run_failed", "native_source_unavailable", "native_dependency_missing",
    "participant_output_rejected", "correctness_failed", "judge_failed", "tuning_contract_rejected",
    "numerical_evaluator_unavailable", "candidate_missing_artifact", "hidden_material_unavailable",
    "public_result_schema_rejected",
})


def _config(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise RuntimeError("judge_contract_rejected") from error
    if not isinstance(value, dict) or not isinstance(value.get("members"), list):
        raise RuntimeError("judge_contract_rejected")
    return value


def _close_descriptors(descriptors: list[int]) -> None:
    """Close directory descriptors without hiding the original rejection."""
    while descriptors:
        descriptor = descriptors.pop()
        try:
            os.close(descriptor)
        except OSError:
            pass


def _member_parts(relative: str) -> tuple[str, ...]:
    """Validate a canonical relative member before an ``openat`` lookup."""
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
    """Open a regular app member with every parent pinned by descriptor.

    Resolving a path and then opening it leaves a parent-directory symlink
    race.  ``openat`` with ``O_DIRECTORY|O_NOFOLLOW`` keeps the lookup beneath
    the app root even if an untrusted participant renames a directory while
    the archive is being frozen.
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
    """Immutable in-memory archive; avoids a participant-visible temp path."""

    def read_bytes(self) -> bytes:
        return bytes(self)


def _archive_from_app(app: Path, members: list[object]) -> _ArchiveBytes:
    """Freeze exactly the declared app members for the Harbor bridge ABI."""
    if not app.is_dir() or app.is_symlink():
        raise RuntimeError("submission_member_rejected")
    destination = io.BytesIO()
    seen: set[str] = set()
    with gzip.GzipFile(fileobj=destination, mode="wb", filename="", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as bundle:
            for raw in members:
                if not isinstance(raw, str) or not raw or raw in seen:
                    raise RuntimeError("submission_member_rejected")
                descriptor, metadata = _open_member_beneath(app, raw)
                try:
                    if not stat.S_ISREG(metadata.st_mode) or not 1 <= metadata.st_size <= MAX_MEMBER_BYTES:
                        raise RuntimeError("submission_member_rejected")
                    item = tarfile.TarInfo(raw)
                    item.size = metadata.st_size
                    item.mode = 0o600
                    item.mtime = 0
                    with os.fdopen(descriptor, "rb", closefd=True) as stream:
                        descriptor = -1
                        bundle.addfile(item, stream)
                        after = os.fstat(stream.fileno())
                finally:
                    if descriptor >= 0:
                        os.close(descriptor)
                if (
                    (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                    != (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns)
                ):
                    raise RuntimeError("submission_member_changed")
                seen.add(raw)
    payload = destination.getvalue()
    if not 1 <= len(payload) <= MAX_ARCHIVE_BYTES:
        raise RuntimeError("submission_archive_too_large")
    return _ArchiveBytes(payload)


def _read_archive_snapshot(source: Path) -> tuple[bytes, str]:
    """Read an explicit archive once, before copying it into sidecar scratch."""
    fd = -1
    try:
        fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or not 1 <= before.st_size <= MAX_ARCHIVE_BYTES:
            raise RuntimeError("submission_archive_invalid")
        with os.fdopen(fd, "rb", closefd=True) as stream:
            fd = -1
            payload = stream.read(MAX_ARCHIVE_BYTES + 1)
            after = os.fstat(stream.fileno())
        if len(payload) != before.st_size or len(payload) > MAX_ARCHIVE_BYTES:
            raise RuntimeError("submission_archive_invalid")
        if (
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        ):
            raise RuntimeError("archive_changed_during_read")
        return payload, ""
    except OSError as error:
        raise RuntimeError("submission_archive_invalid") from error
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)


def _write_private_archive(payload: bytes, directory: Path) -> Path:
    """Materialize a frozen archive only inside sidecar-owned scratch."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="submission-", suffix=".tar.gz", dir=directory)
    try:
        with os.fdopen(fd, "wb", closefd=True) as stream:
            fd = -1
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        return Path(name)
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)


def _json_result(stream: bytes) -> dict | None:
    text = stream.decode("utf-8", "replace")
    try:
        candidate = json.loads(text)
        if isinstance(candidate, dict):
            return candidate
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict):
            return candidate
    return None


def _safe_failure(reason: str) -> dict:
    reason = reason if reason in SAFE_FAILURES else "public_evaluation_failed"
    return {
        "schema": "accelbench.public-result.v2",
        "profile": "public",
        "formal_status": "not_formal",
        "correct": False,
        "case_count": 0,
        "case_family_count": 0,
        "runtime_seconds": None,
        "baseline_runtime_seconds": None,
        "speedup": None,
        "public_correctness_reward": 0.0,
        "reward": 0.0,
        "error_category": reason,
        "failure_reason": reason,
    }


MAX_RUN_OUTPUT_BYTES = 8 * 1024 * 1024


def _kill_runner(process: subprocess.Popen[bytes]) -> None:
    """Kill the runner's process group, including detached descendants."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            process.kill()
        except ProcessLookupError:
            pass


def _run_runner(command: list[str], environment: dict[str, str], timeout: float) -> tuple[int, bytes, bytes, str]:
    """Run the trusted public evaluator with bounded pipes and cleanup.

    ``subprocess.run(capture_output=True)`` accumulates arbitrary runner output
    and only kills the direct child on timeout.  A malicious or buggy trusted
    adapter can therefore exhaust the sidecar or leave a worker alive after a
    request.  This selector loop caps combined output and tears down a fresh
    process group before returning.
    """
    try:
        process = subprocess.Popen(
            command,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return -1, b"", b"", "spawn_failed"
    assert process.stdout is not None and process.stderr is not None
    selector = selectors.DefaultSelector()
    stdout_descriptor = process.stdout.fileno()
    stderr_descriptor = process.stderr.fileno()
    streams = {stdout_descriptor: process.stdout, stderr_descriptor: process.stderr}
    buffers = {descriptor: bytearray() for descriptor in streams}
    for descriptor in streams:
        os.set_blocking(descriptor, False)
        selector.register(descriptor, selectors.EVENT_READ)
    started = time.monotonic()
    deadline = started + timeout
    state = "ok"
    total = 0
    cleanup_deadline: float | None = None
    try:
        while selector.get_map():
            now = time.monotonic()
            if state == "ok" and now >= deadline:
                state = "timeout"
                _kill_runner(process)
                cleanup_deadline = now + 5.0
            if cleanup_deadline is not None and now >= cleanup_deadline:
                break
            wait_for = 0.2 if state == "ok" else 0.05
            for key, _ in selector.select(wait_for):
                descriptor = int(key.fd)
                try:
                    chunk = os.read(descriptor, 64 * 1024)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    with contextlib.suppress(Exception):
                        selector.unregister(descriptor)
                    continue
                total += len(chunk)
                if total > MAX_RUN_OUTPUT_BYTES and state == "ok":
                    state = "output_limit"
                    _kill_runner(process)
                    cleanup_deadline = time.monotonic() + 5.0
                buffer = buffers[descriptor]
                if len(buffer) < MAX_RUN_OUTPUT_BYTES:
                    buffer.extend(chunk[: MAX_RUN_OUTPUT_BYTES - len(buffer)])
            if process.poll() is not None and selector.get_map() and state == "ok":
                # A runner that exits while a descendant still owns stdout or
                # stderr must not keep this request alive.  Tear down the
                # private process group, then drain EOF for at most five
                # seconds.
                _kill_runner(process)
                cleanup_deadline = time.monotonic() + 5.0
    finally:
        if process.poll() is None:
            _kill_runner(process)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _kill_runner(process)
            with contextlib.suppress(Exception):
                process.wait(timeout=1)
        selector.close()
        process.stdout.close()
        process.stderr.close()
    if process.returncode is None:
        state = "cleanup_failed"
    return process.returncode if process.returncode is not None else -1, bytes(buffers[stdout_descriptor]), bytes(buffers[stderr_descriptor]), state


def _project(value: dict | None) -> dict:
    """Keep the receipt bounded and host-owned even if the runner changes."""
    if not isinstance(value, dict):
        return _safe_failure("public_evaluation_failed")
    allowed = {
        "schema", "profile", "formal_status", "correct", "case_count",
        "case_family_count", "correct_case_count", "unique_case_count",
        "deterministic_replay_passed", "runtime_seconds",
        "error_category", "failure_reason", "hint",
        "public_correctness_reward", "reward", "baseline_runtime_seconds",
        "speedup",
    }
    result = {key: value[key] for key in allowed if key in value}
    result["schema"] = "accelbench.public-result.v2"
    result["profile"] = "public"
    result["formal_status"] = "not_formal"
    result["reward"] = 0.0
    result["baseline_runtime_seconds"] = None
    result["speedup"] = None
    result["correct"] = value.get("correct") is True
    if result["correct"]:
        # The Harbor bridge is another public boundary.  Require a complete
        # semantic coverage receipt before exposing a pass, even if a legacy
        # runner happens to print only ``correct=true``.
        receipt = value.get("semantic_receipt")
        if receipt is None:
            receipt = value
        # For the nested form the counters live inside the receipt; for the
        # legacy flat form they are already top-level.  Resolve the expected
        # values from that selected object before validating equality.
        expected_cases = receipt.get("case_count") if isinstance(receipt, dict) else None
        expected_families = receipt.get("case_family_count") if isinstance(receipt, dict) else None
        def _count(name: str) -> int | None:
            item = receipt.get(name) if isinstance(receipt, dict) else None
            return item if type(item) is int and item >= 0 and item <= 100000 else None
        nested_ok = (
            value.get("semantic_receipt") is None
            or (
                isinstance(receipt, dict)
                and set(receipt) == {
                    "schema", "case_count", "unique_case_count", "case_family_count",
                    "correct_case_count", "deterministic_replay_passed",
                }
                and receipt.get("schema") == "accelbench.public-coverage-receipt.v1"
            )
        )
        if (
            not nested_ok
            or type(expected_cases) is not int
            or type(expected_families) is not int
            or expected_cases <= 0
            or expected_families <= 0
            or _count("case_count") != expected_cases
            or _count("unique_case_count") != expected_cases
            or _count("case_family_count") != expected_families
            or _count("correct_case_count") != expected_cases
            or not isinstance(receipt, dict)
            or receipt.get("deterministic_replay_passed") is not True
        ):
            result["correct"] = False
            result["correct_case_count"] = 0
            result["unique_case_count"] = 0
            result["deterministic_replay_passed"] = False
            result["failure_reason"] = "public_result_schema_rejected"
            result["error_category"] = "public_result_schema_rejected"
        else:
            # Flatten a valid nested receipt into the stable bridge response;
            # ``semantic_receipt`` itself is intentionally omitted from the
            # participant-visible schema.
            receipt = value.get("semantic_receipt")
            receipt = receipt if isinstance(receipt, dict) else value
            for key in ("case_count", "unique_case_count", "case_family_count", "correct_case_count", "deterministic_replay_passed"):
                if key in receipt:
                    result[key] = receipt[key]
    if not isinstance(result.get("case_count"), int) or isinstance(result.get("case_count"), bool):
        result["case_count"] = 0
    if not isinstance(result.get("case_family_count"), int) or isinstance(result.get("case_family_count"), bool):
        result["case_family_count"] = 0
    else:
        result["case_family_count"] = max(0, min(result["case_family_count"], 100000))
    if isinstance(result.get("case_count"), int) and not isinstance(result.get("case_count"), bool):
        result["case_count"] = max(0, min(result["case_count"], 100000))
    if isinstance(result.get("correct_case_count"), int) and not isinstance(result.get("correct_case_count"), bool):
        result["correct_case_count"] = max(0, min(result["correct_case_count"], result["case_count"]))
    runtime = result.get("runtime_seconds")
    if not isinstance(runtime, (int, float)) or isinstance(runtime, bool) or not math.isfinite(float(runtime)) or runtime < 0:
        result["runtime_seconds"] = None
    for key in ("failure_reason", "error_category"):
        value = result.get(key)
        if isinstance(value, str):
            value = value.split(":", 1)[0]
            result[key] = value if value in SAFE_FAILURES else None
        elif value is not None:
            result[key] = None
    hint = result.get("hint")
    if isinstance(hint, str):
        normalized_hint = " ".join(hint.split())[:240]
        if normalized_hint and all(character.isalnum() or character in " _.,;()-" for character in normalized_hint):
            result["hint"] = normalized_hint
        else:
            result.pop("hint", None)
    result["public_correctness_reward"] = 1.0 if result["correct"] else 0.0
    if result["correct"] and result["case_count"] <= 0:
        result["correct"] = False
        result["public_correctness_reward"] = 0.0
        result["failure_reason"] = "public_fixture_unavailable"
        result["error_category"] = "public_fixture_unavailable"
    elif result["correct"]:
        # A successful source evaluator cannot smuggle an invalid diagnostic
        # string (or a hidden path) alongside a public pass.
        result["failure_reason"] = None
        result["error_category"] = None
    elif result.get("failure_reason") is None:
        result["failure_reason"] = "public_evaluation_failed"
        result["error_category"] = "public_evaluation_failed"
    if not result["correct"]:
        result["reward"] = 0.0
    return result


def _write_receipts(result: dict) -> bool:
    # LOG_DIR is supplied by Harbor's host bridge.  Do not create arbitrary
    # participant paths when running the helper outside Harbor.
    text = json.dumps(result, sort_keys=True, allow_nan=False) + "\n"
    log_text = os.environ.get("LOG_DIR", "")
    if not log_text:
        return True
    log_dir = Path(log_text)
    directory_fd = -1
    temporary_names: list[str] = []
    try:
        if log_dir.exists() and log_dir.is_symlink():
            return False
        log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
            return False
        directory_fd = os.open(
            log_dir,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        )
        payloads = {
            "metrics.json": text.encode("utf-8"),
            "reward.json": (json.dumps({"reward": 0.0}, sort_keys=True) + "\n").encode("utf-8"),
        }
        for filename, payload in payloads.items():
            temporary = f".{filename}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
            temporary_names.append(temporary)
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                0o600,
                dir_fd=directory_fd,
            )
            try:
                offset = 0
                while offset < len(payload):
                    written = os.write(descriptor, payload[offset:])
                    if written <= 0:
                        return False
                    offset += written
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.replace(temporary, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            temporary_names.remove(temporary)
        return True
    except OSError:
        return False
    finally:
        if directory_fd >= 0:
            for temporary in temporary_names:
                with contextlib.suppress(OSError):
                    os.unlink(temporary, dir_fd=directory_fd)
            with contextlib.suppress(OSError):
                os.close(directory_fd)


def main() -> int:
    here = Path(__file__).resolve().parent
    config_path = here / "config.json"
    try:
        arguments = sys.argv[1:]
        if len(arguments) > 1:
            raise RuntimeError("public_evaluation_failed")
        config = _config(config_path)
        with tempfile.TemporaryDirectory(prefix="accelbench-public-env-") as runtime_root:
            runtime_home = Path(runtime_root) / "home"
            runtime_tmp = Path(runtime_root) / "tmp"
            runtime_home.mkdir(mode=0o700)
            runtime_tmp.mkdir(mode=0o700)
            if arguments:
                payload, _digest = _read_archive_snapshot(Path(arguments[0]))
            else:
                app = Path(os.environ.get("APP_DIR", "/app"))
                payload = bytes(_archive_from_app(app, config["members"]))
            archive = _write_private_archive(payload, runtime_tmp)
            environment = {
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "HOME": str(runtime_home),
                "TMPDIR": str(runtime_tmp),
                "LANG": "C",
                "LC_ALL": "C",
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "ACCELBENCH_PUBLIC_CONFIG": str(config_path),
                "ACCELBENCH_INNER_PROCESS_GROUP": "1",
            }
            # Keep only the explicit Harbor ABI variables; participant-
            # provided selectors and preload paths cannot reach the trusted
            # runner.  LOG_DIR is a host-owned receipt location, not a
            # participant selector.
            if os.environ.get("LOG_DIR"):
                environment["LOG_DIR"] = os.environ["LOG_DIR"]
            returncode, stdout, _stderr, process_state = _run_runner(
                [sys.executable, str(here / "runner.py"), str(archive), "--config", str(config_path)],
                environment,
                timeout=2400,
            )
        if process_state == "timeout":
            raise RuntimeError("public_evaluation_timeout")
        if process_state != "ok":
            raise RuntimeError("public_evaluation_failed")
        result = _project(_json_result(stdout))
        if returncode != 0 and result.get("correct") is True:
            result = _safe_failure("public_evaluation_failed")
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
        result = _safe_failure(str(error) if str(error) else "public_evaluation_failed")
    if not _write_receipts(result):
        # A host-visible receipt is part of the Harbor bridge ABI.  Returning
        # a positive public result while the host cannot persist that receipt
        # would make the run unverifiable, so fail closed and keep the stdout
        # result consistent with the missing evidence.
        result = _safe_failure("public_evaluation_failed")
        _write_receipts(result)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get("correct") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
