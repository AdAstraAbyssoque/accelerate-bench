#!/usr/bin/env python3
"""Task-local native miniVite build and deterministic public replay."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import selectors
import signal
import stat
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any


HERE = Path(__file__).resolve().parent
RUNNER = HERE / "minivite_kernel_runner.cpp"
PUBLIC_FIXTURE_SCHEMA = "accelbench.minivite-native-fixture.v1"
MAX_SOURCE_BYTES = 512 * 1024
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 4096
MAX_BUILD_OUTPUT_BYTES = 64 * 1024


class NativeRuntimeError(ValueError):
    """Safe, finite category returned to the public wrapper."""

    def __init__(self, category: str):
        super().__init__(category)
        self.category = category


def _module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise NativeRuntimeError("trusted_runner_unavailable")
    module = importlib.util.module_from_spec(spec)
    previous = __import__("sys").modules.get(name)
    __import__("sys").modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            __import__("sys").modules.pop(name, None)
        else:
            __import__("sys").modules[name] = previous
        raise
    return module


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        metadata = path.lstat()
        if path.is_symlink() or not stat.S_ISREG(metadata.st_mode):
            raise NativeRuntimeError("participant_source_rejected")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except NativeRuntimeError:
        raise
    except OSError as error:
        raise NativeRuntimeError("participant_source_rejected") from error
    return f"sha256:{digest.hexdigest()}"


def _load_modules() -> tuple[Any, Any]:
    generator = _module(HERE / "generate_fixture.py", "accelbench_minivite_public_fixture")
    reference = _module(HERE / "native_reference.py", "accelbench_minivite_public_reference")
    return generator, reference


def _sandbox_environment(cwd: Path) -> dict[str, str]:
    """Return a deliberately small environment for compiler and worker."""

    home = cwd / "home"
    temporary = cwd / "tmp"
    home.mkdir(mode=0o700, exist_ok=True)
    temporary.mkdir(mode=0o700, exist_ok=True)
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "LC_ALL": "C",
        "LANG": "C",
        "OMP_NUM_THREADS": "1",
    }


def _terminate_process_group(process: subprocess.Popen[bytes]) -> None:
    """Terminate a process and all descendants, tolerating an exited group."""

    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=1.0)


def _process_group_alive(process: subprocess.Popen[bytes]) -> bool:
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _bounded_process(
    command: list[str],
    *,
    timeout: float,
    cwd: Path,
    stdin: Any = subprocess.DEVNULL,
    stdout_limit: int = MAX_OUTPUT_BYTES,
    stderr_limit: int = MAX_OUTPUT_BYTES,
) -> subprocess.CompletedProcess[str]:
    """Run a helper with incremental output bounds and process-group draining.

    ``communicate()`` buffers an untrusted participant's complete output before
    a size check can run.  The selector loop caps both streams as they arrive,
    kills the whole process group on overflow/timeout, and briefly drains pipe
    readers so orphaned descendants cannot keep the caller blocked.
    """

    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=_sandbox_environment(cwd),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as error:
        raise NativeRuntimeError("native_process_failed") from error

    assert process.stdout is not None and process.stderr is not None
    selector = selectors.DefaultSelector()
    streams: dict[int, Any] = {}
    buffers: dict[int, bytearray] = {}
    limits: dict[int, int] = {}
    for stream, limit in ((process.stdout, stdout_limit), (process.stderr, stderr_limit)):
        descriptor = stream.fileno()
        selector.register(stream, selectors.EVENT_READ)
        streams[descriptor] = stream
        buffers[descriptor] = bytearray()
        limits[descriptor] = limit
    stdout_descriptor = process.stdout.fileno()
    stderr_descriptor = process.stderr.fileno()
    deadline = time.monotonic() + timeout
    failure: str | None = None
    drain_deadline: float | None = None

    while streams:
        now = time.monotonic()
        if failure is None and now >= deadline:
            failure = "native_process_failed"
            _terminate_process_group(process)
            drain_deadline = now + 1.0
        elif failure is not None and drain_deadline is not None and now >= drain_deadline:
            for stream in tuple(streams.values()):
                with suppress(Exception):
                    selector.unregister(stream)
                with suppress(Exception):
                    stream.close()
            streams.clear()
            break
        boundary = deadline if failure is None else (drain_deadline or now)
        for key, _ in selector.select(max(0.0, min(boundary - now, 0.1))):
            stream = key.fileobj
            descriptor = stream.fileno()
            try:
                chunk = stream.read1(64 * 1024)
            except (OSError, ValueError):
                chunk = b""
            if not chunk:
                with suppress(Exception):
                    selector.unregister(stream)
                with suppress(Exception):
                    stream.close()
                streams.pop(descriptor, None)
                continue
            buffers[descriptor].extend(chunk)
            if len(buffers[descriptor]) > limits[descriptor]:
                failure = "native_output_limit_exceeded"
                _terminate_process_group(process)
                drain_deadline = time.monotonic() + 1.0

    selector.close()
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=1.0)
    if process.returncode is None:
        _terminate_process_group(process)
        failure = failure or "native_process_failed"
    elif _process_group_alive(process):
        _terminate_process_group(process)
        failure = failure or "native_process_failed"
    if failure is not None:
        raise NativeRuntimeError(failure)
    return subprocess.CompletedProcess(
        command,
        process.returncode,
        stdout=buffers[stdout_descriptor].decode("utf-8", errors="replace"),
        stderr=buffers[stderr_descriptor].decode("utf-8", errors="replace"),
    )


def _request_for_case(reference: Any, case: dict[str, Any]) -> str:
    request = reference.request_text(case)
    if not isinstance(request, str) or len(request.encode("utf-8")) > MAX_REQUEST_BYTES:
        raise NativeRuntimeError("case_schema_rejected")
    return request


def _run_once(binary: Path, request: str, case_root: Path, *, timeout: float) -> tuple[dict[str, Any], float]:
    case_root.mkdir(parents=True, exist_ok=False)
    request_path = case_root / "request.txt"
    request_bytes = request.encode("utf-8")
    if len(request_bytes) > MAX_REQUEST_BYTES:
        raise NativeRuntimeError("case_schema_rejected")
    request_path.write_bytes(request_bytes)
    request_path.chmod(0o400)
    started = time.monotonic()
    with request_path.open("rb") as request_stream:
        process = _bounded_process(
            [str(binary)],
            timeout=timeout,
            cwd=case_root,
            stdin=request_stream,
            stdout_limit=MAX_OUTPUT_BYTES,
            stderr_limit=MAX_OUTPUT_BYTES,
        )
    elapsed = time.monotonic() - started
    stdout_text = process.stdout
    stderr_text = process.stderr
    if process.returncode != 0 or stderr_text or len(stdout_text.encode("utf-8")) > MAX_OUTPUT_BYTES:
        raise NativeRuntimeError("native_process_failed")
    lines = stdout_text.splitlines()
    if len(lines) != 1:
        raise NativeRuntimeError("native_output_rejected")
    try:
        payload = json.loads(
            lines[0], object_pairs_hook=_strict_object,
            parse_constant=lambda token: (_ for _ in ()).throw(ValueError(token)),
        )
    except (ValueError, json.JSONDecodeError, RecursionError) as error:
        raise NativeRuntimeError("native_output_rejected") from error
    if (
        not isinstance(payload, dict)
        or set(payload) != {"digest", "repetitions"}
        or not isinstance(payload.get("digest"), str)
        or len(payload["digest"]) != 16
        or any(character not in "0123456789abcdef" for character in payload["digest"])
        or type(payload.get("repetitions")) is not int
        or payload["repetitions"] <= 0
    ):
        raise NativeRuntimeError("native_output_rejected")
    return payload, elapsed


def _build(source: Path, build_root: Path, *, timeout: float) -> Path:
    try:
        metadata = source.lstat()
    except OSError as error:
        raise NativeRuntimeError("participant_source_rejected") from error
    if source.is_symlink() or not stat.S_ISREG(metadata.st_mode) or not 1 <= metadata.st_size <= MAX_SOURCE_BYTES:
        raise NativeRuntimeError("participant_source_rejected")
    build_root.mkdir(parents=True, exist_ok=False)
    overlay = build_root / "overlay"
    overlay.mkdir(mode=0o700)
    source_copy = overlay / "dspl.hpp"
    source_copy.write_bytes(source.read_bytes())
    source_copy.chmod(0o400)
    binary = build_root / "minivite_kernel_runner"
    command = [
        "g++", "-O3", "-std=c++17", "-fopenmp",
        "-I", str(HERE), "-I", str(overlay), str(RUNNER), "-o", str(binary),
    ]
    try:
        process = _bounded_process(
            command,
            cwd=build_root,
            timeout=timeout,
            stdout_limit=MAX_BUILD_OUTPUT_BYTES,
            stderr_limit=MAX_BUILD_OUTPUT_BYTES,
        )
    except NativeRuntimeError:
        raise
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NativeRuntimeError("participant_build_failed") from error
    if process.returncode != 0 or process.stderr or not binary.is_file() or binary.is_symlink():
        raise NativeRuntimeError("participant_build_failed")
    binary.chmod(0o500)
    return binary


def evaluate(source: Path, cases: list[dict[str, Any]], work_root: Path, *, timeout_per_case: float = 30.0) -> dict[str, Any]:
    """Compile one submitted header and replay every public case twice."""

    if not RUNNER.is_file() or RUNNER.is_symlink():
        raise NativeRuntimeError("trusted_runner_unavailable")
    if len(cases) != 8:
        raise NativeRuntimeError("case_schema_rejected")
    generator, reference = _load_modules()
    build_root = work_root / "build"
    binary = _build(source, build_root, timeout=timeout_per_case)
    rows: list[dict[str, Any]] = []
    families: set[str] = set()
    aggregate = 0.0
    replay_passed = True
    for index, metadata in enumerate(cases):
        if not isinstance(metadata, dict):
            raise NativeRuntimeError("case_schema_rejected")
        required = {"case_id", "family", "seed", "local_count", "remote_count", "candidate_count", "repetitions", "scenario"}
        spec = {key: metadata.get(key) for key in required}
        if set(spec) != required or any(value is None for value in spec.values()):
            raise NativeRuntimeError("case_schema_rejected")
        try:
            case = generator.generate_case(spec)
        except Exception as error:
            raise NativeRuntimeError("case_schema_rejected") from error
        if case.get("case_digest") != metadata.get("case_digest"):
            raise NativeRuntimeError("case_schema_rejected")
        expected = reference.expected(case)
        request = _request_for_case(reference, case)
        first, first_elapsed = _run_once(binary, request, work_root / f"case-{index + 1:02d}-a", timeout=timeout_per_case)
        second, second_elapsed = _run_once(binary, request, work_root / f"case-{index + 1:02d}-b", timeout=timeout_per_case)
        stable_expected = {"digest": expected["digest"], "repetitions": expected["repetitions"]}
        correct = first == stable_expected and second == stable_expected and first == second
        replay_passed = replay_passed and first == second
        rows.append({
            "case_digest": case["case_digest"], "family": case["family"],
            "correct": correct, "replay_equal": first == second,
            "wall_seconds": first_elapsed, "replay_wall_seconds": second_elapsed,
        })
        families.add(case["family"])
        aggregate += first_elapsed
    passed = sum(row["correct"] for row in rows)
    return {
        "case_count": len(rows), "case_family_count": len(families),
        "correct_case_count": passed, "deterministic_replay_passed": replay_passed,
        "all_cases_passed": passed == len(rows) and replay_passed,
        "aggregate_kernel_seconds": aggregate, "rows": rows,
        "local_boundary": {"fresh_case_directories": True, "scrubbed_environment": True, "network_namespace": False, "non_root": False, "cgroup_accounting": False},
    }
