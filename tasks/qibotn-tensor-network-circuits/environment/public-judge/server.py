#!/usr/bin/env python3
"""Compose public-judge sidecar; only public evaluator output is exposed."""
from __future__ import annotations

import json
import math
import os
import selectors
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if os.environ.get("ACCELBENCH_SHA256_CONSTRUCTOR_TRAP") == "1":
    import hashlib as _hashlib
    def _blocked_sha256(*_args, **_kwargs):
        raise RuntimeError("sha256_constructor_forbidden")
    _hashlib.sha256 = _blocked_sha256

MAX_REQUEST_BYTES = 128 * 1024 * 1024
MAX_OUTPUT_BYTES = 1 * 1024 * 1024
# Admission is bounded twice: a finite connection pool prevents a slowloris
# from creating an unbounded number of handler threads, while the evaluator
# semaphore keeps CPU/memory-heavy judges from running concurrently without
# an operator deliberately increasing the sidecar limits.
MAX_CONNECTIONS = 32
MAX_CONCURRENT_EVALUATIONS = 1
REQUEST_HEADER_TIMEOUT_SECONDS = 15.0
REQUEST_BODY_TIMEOUT_SECONDS = 30.0
EVALUATION_TIMEOUT_SECONDS = min(
    1800.0,
    max(60.0, float(os.environ.get("ACCELBENCH_PUBLIC_EVALUATION_TIMEOUT_SECONDS", "1800"))),
)
RESPONSE_WRITE_TIMEOUT_SECONDS = 15.0
RUNNER = Path(os.environ.get("ACCELBENCH_PUBLIC_RUNNER", "/opt/judge/runner.py"))
CONFIG = Path(os.environ.get("ACCELBENCH_PUBLIC_CONFIG", "/opt/judge/config.json"))
PUBLIC_KEYS = frozenset({
    "schema", "profile", "formal_status", "correct", "case_count",
    "case_family_count", "correct_case_count", "unique_case_count",
    "deterministic_replay_passed",
    "runtime_seconds", "baseline_runtime_seconds", "speedup",
    "public_correctness_reward", "reward", "error_category",
    "failure_reason", "hint",
})
SAFE_ERRORS = frozenset({
    "archive_too_large", "archive_format_rejected", "archive_changed_during_read",
    "request_invalid", "request_timeout", "public_judge_busy",
    "public_evaluation_failed", "public_evaluation_timeout",
    "public_fixture_unavailable", "archive_missing", "archive_member_rejected",
    "archive_unpacked_size_rejected", "archive_file_count_rejected",
    "solver_missing", "solver_import_failed", "solver_api_missing",
    "correctness_mismatch", "public_fixture_schema_rejected",
    "public_evaluation_unavailable", "native_build_failed", "native_run_failed",
    "judge_contract_rejected", "tuning_contract_rejected", "source_identity_mismatch",
    "archive_invalid", "build_failed", "correctness_failed", "judge_failed",
    "native_source_unavailable", "native_dependency_missing", "preflight_only",
    "admissibility_only", "numerical_evaluator_unavailable", "hidden_material_unavailable",
    "candidate_missing_artifact", "participant_output_rejected", "sandbox_unavailable",
    "verifier_internal_error", "public_result_schema_rejected",
    "legacy_source_receipt_unavailable", "legacy_source_receipt_invalid",
    "legacy_source_replay_mismatch", "legacy_source_adapter_unavailable",
})

PUBLIC_RECEIPT_SCHEMA = "accelbench.public-coverage-receipt.v1"
PUBLIC_RECEIPT_KEYS = frozenset({
    "schema", "case_count", "unique_case_count", "case_family_count",
    "correct_case_count", "deterministic_replay_passed",
})


SUBMISSION_DIR = Path("/tmp/public-submissions")
SUBMISSION_DIR.mkdir(exist_ok=True)


def save_submission(archive: Path) -> Path:
    saved = SUBMISSION_DIR / f"{time.time_ns()}.tar.gz"
    shutil.copyfile(archive, saved)
    return saved


def _configured_coverage() -> tuple[int, int]:
    """Read immutable sidecar coverage metadata, failing closed on tamper."""
    try:
        metadata = CONFIG.lstat()
        if CONFIG.is_symlink() or not CONFIG.is_file() or metadata.st_size <= 0 or metadata.st_size > 2 * 1024 * 1024:
            return 0, 0
        payload = json.loads(CONFIG.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return 0, 0
        cases = payload.get("public_case_count")
        families = payload.get("public_family_count")
        if type(cases) is not int or type(families) is not int or not 0 < cases <= 100_000 or not 0 < families <= cases:
            return 0, 0
        return cases, families
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        return 0, 0


def _configured_minimums() -> tuple[int, int]:
    """Read immutable minimum workload requirements from the sidecar config."""
    try:
        metadata = CONFIG.lstat()
        if CONFIG.is_symlink() or not CONFIG.is_file() or metadata.st_size <= 0 or metadata.st_size > 2 * 1024 * 1024:
            return 0, 0
        payload = json.loads(CONFIG.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return 0, 0
        cases = payload.get("minimum_public_case_count", 0)
        families = payload.get("minimum_public_family_count", 0)
        if type(cases) is not int or type(families) is not int or cases < 0 or families < 0:
            return 0, 0
        return cases, families
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        return 0, 0


def _semantic_receipt_ok(value: object, expected_cases: int, expected_families: int) -> bool:
    """Return true only for a complete host-checkable public receipt."""
    if not isinstance(value, dict) or value.get("correct") is not True:
        return False
    receipt = value.get("semantic_receipt")
    if receipt is None:
        receipt = value
    elif not isinstance(receipt, dict) or set(receipt) != PUBLIC_RECEIPT_KEYS or receipt.get("schema") != PUBLIC_RECEIPT_SCHEMA:
        return False
    def count(name: str) -> int | None:
        item = receipt.get(name)
        return item if type(item) is int and 0 <= item <= 100_000 else None
    minimum_cases, minimum_families = _configured_minimums()
    return (
        expected_cases > 0
        and expected_families > 0
        and expected_cases >= minimum_cases
        and expected_families >= minimum_families
        and count("case_count") == expected_cases
        and count("unique_case_count") == expected_cases
        and count("case_family_count") == expected_families
        and count("correct_case_count") == expected_cases
        and receipt.get("deterministic_replay_passed") is True
    )


def _safe_reason(reason: object) -> str:
    return reason if isinstance(reason, str) and reason in SAFE_ERRORS else "public_evaluation_failed"


def _error(reason: str) -> bytes:
    reason = _safe_reason(reason)
    return (json.dumps({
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
    }, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n")


def _project_result(value: object) -> bytes:
    """Return only the stable, public-safe response fields.

    This second projection is deliberate defence in depth: a legacy source
    evaluator or a future runner change must not be able to expose hidden case
    names, paths, seeds, raw tracebacks, or participant-supplied metrics via
    the HTTP sidecar.  Timing/baseline fields are host-owned and are reset to
    null here unless the runner supplied its measured wall clock value.
    """
    result = value if isinstance(value, dict) else {}
    expected_cases, expected_families = _configured_coverage()
    receipt_ok = _semantic_receipt_ok(result, expected_cases, expected_families)
    output = {key: result[key] for key in PUBLIC_KEYS if key in result}
    # The schema identifier is protocol metadata, not evaluator output.  Do
    # not let a legacy judge echo an arbitrary string (which could carry a
    # path, seed, or other hidden diagnostic) through this final projection.
    output["schema"] = "accelbench.public-result.v2"
    output["profile"] = "public"
    output["formal_status"] = "not_formal"
    output["reward"] = 0.0
    output["baseline_runtime_seconds"] = None
    output["speedup"] = None
    if not isinstance(output.get("correct"), bool):
        output["correct"] = False
    # Coverage belongs to the immutable sidecar config, not to the runner's
    # JSON.  Overwrite any echoed counts and reject a result that claims a
    # pass without the complete semantic receipt checked above.
    output["case_count"] = expected_cases
    output["case_family_count"] = expected_families
    if receipt_ok:
        # Normalize nested receipts into the flat public diagnostic envelope;
        # the receipt itself is deliberately not exposed.
        output["unique_case_count"] = expected_cases
        output["correct_case_count"] = expected_cases
        output["deterministic_replay_passed"] = True
    if not receipt_ok and output.get("correct") is True:
        output["correct"] = False
        output["failure_reason"] = "public_result_schema_rejected"
        output["error_category"] = "public_result_schema_rejected"
        output["correct_case_count"] = 0
        output["unique_case_count"] = 0
        output["deterministic_replay_passed"] = False
    if not isinstance(output.get("correct_case_count"), int) or isinstance(output.get("correct_case_count"), bool):
        output["correct_case_count"] = 0
    else:
        output["correct_case_count"] = max(0, min(output["correct_case_count"], expected_cases))
    if not isinstance(output.get("unique_case_count"), int) or isinstance(output.get("unique_case_count"), bool):
        output["unique_case_count"] = 0
    else:
        output["unique_case_count"] = max(0, min(output["unique_case_count"], expected_cases))
    if not isinstance(output.get("deterministic_replay_passed"), bool):
        output["deterministic_replay_passed"] = False
    if isinstance(output.get("correct_case_count"), int) and not isinstance(output.get("correct_case_count"), bool):
        output["correct_case_count"] = max(0, min(output["correct_case_count"], output["case_count"]))
    elif "correct_case_count" in output:
        output.pop("correct_case_count", None)
    runtime = output.get("runtime_seconds")
    if (
        not isinstance(runtime, (int, float))
        or isinstance(runtime, bool)
        or not math.isfinite(float(runtime))
        or runtime < 0
        or runtime > 1.0e12
    ):
        output["runtime_seconds"] = None
    for key in ("failure_reason", "error_category"):
        value = output.get(key)
        if value is None:
            continue
        value = _safe_reason(value)
        output[key] = value
    hint = output.get("hint")
    if isinstance(hint, str):
        normalized_hint = " ".join(hint.split())[:240]
        if normalized_hint and all(character.isalnum() or character in " _.,;()-" for character in normalized_hint):
            output["hint"] = normalized_hint
        else:
            output.pop("hint", None)
    if output["correct"] and output["case_count"] <= 0:
        output["correct"] = False
        output["failure_reason"] = "public_fixture_unavailable"
        output["error_category"] = "public_fixture_unavailable"
    elif output["correct"]:
        output["failure_reason"] = None
        output["error_category"] = None
    elif not output.get("failure_reason"):
        output["failure_reason"] = "public_evaluation_failed"
        output["error_category"] = "public_evaluation_failed"
    output["public_correctness_reward"] = 1.0 if output["correct"] else 0.0
    if not output["correct"]:
        output["reward"] = 0.0
    return json.dumps(output, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n"


def _kill_process_group(process: subprocess.Popen[bytes]) -> None:
    """Terminate the runner and descendants, then fall back to the parent."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            process.kill()
        except ProcessLookupError:
            pass


def _run_runner(archive: Path, temporary: str) -> tuple[str, bytes]:
    """Run the trusted adapter with bounded output and a hard wall timeout.

    ``TemporaryFile`` redirection alone is not a resource limit: a malicious
    evaluator can fill the sidecar's writable layer while the parent waits.
    Pipes are drained incrementally, capped, and discarded after the cap.  A
    process-group kill covers children/background work before the next request
    is admitted.
    """
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": temporary,
        "TMPDIR": temporary,
        "LANG": "C",
        "LC_ALL": "C",
        "PYTHONNOUSERSITE": "1",
        "ACCELBENCH_PUBLIC_CONFIG": str(CONFIG),
        "ACCELBENCH_INNER_PROCESS_GROUP": "1",
    }
    try:
        process = subprocess.Popen(
            ["python3", str(RUNNER), str(archive), "--config", str(CONFIG)],
            cwd=temporary,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return "failed", b""
    assert process.stdout is not None and process.stderr is not None
    selector = selectors.DefaultSelector()
    stdout_fd = process.stdout.fileno()
    stderr_fd = process.stderr.fileno()
    for fd, is_stdout in ((stdout_fd, True), (stderr_fd, False)):
        try:
            os.set_blocking(fd, False)
            selector.register(fd, selectors.EVENT_READ, is_stdout)
        except (OSError, ValueError):
            pass
    if not selector.get_map():
        _kill_process_group(process)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        return "failed", b""
    captured = bytearray()
    output_bytes = 0
    state = "ok"
    deadline = time.monotonic() + EVALUATION_TIMEOUT_SECONDS
    terminate_deadline: float | None = None
    try:
        while selector.get_map():
            now = time.monotonic()
            if state == "ok" and process.poll() is None and now >= deadline:
                state = "timeout"
                _kill_process_group(process)
                terminate_deadline = now + 5.0
            if terminate_deadline is not None and now >= terminate_deadline:
                break
            wait_for = 0.2
            if state == "ok":
                wait_for = min(wait_for, max(0.0, deadline - now))
            elif terminate_deadline is not None:
                wait_for = min(wait_for, max(0.0, terminate_deadline - now))
            for key, _ in selector.select(wait_for):
                fd = int(key.fd)
                try:
                    chunk = os.read(fd, 64 * 1024)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    try:
                        selector.unregister(fd)
                    except (KeyError, ValueError):
                        pass
                    continue
                output_bytes += len(chunk)
                if output_bytes > MAX_OUTPUT_BYTES and state == "ok":
                    state = "output_limit"
                    _kill_process_group(process)
                    terminate_deadline = time.monotonic() + 5.0
                if key.data and len(captured) < MAX_OUTPUT_BYTES:
                    captured.extend(chunk[: MAX_OUTPUT_BYTES - len(captured)])
            # A normal parent exit is not enough: a submission/evaluator may
            # have forked a background child.  Kill the private process group
            # while its identity is still tied to this request, then drain the
            # pipes so no descriptor survives into the next request.
            if process.poll() is not None and state == "ok" and terminate_deadline is None:
                _kill_process_group(process)
                terminate_deadline = time.monotonic() + 5.0
    finally:
        if process.poll() is None:
            _kill_process_group(process)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _kill_process_group(process)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        try:
            selector.close()
        finally:
            process.stdout.close()
            process.stderr.close()
    if state == "ok" and process.returncode != 0:
        state = "failed"
    return state, bytes(captured)


def _busy_response(request: socket.socket) -> None:
    body = _error("public_judge_busy")
    response = (
        b"HTTP/1.1 503 Service Unavailable\r\n"
        b"Content-Type: application/json\r\n"
        + f"Content-Length: {len(body)}\r\n".encode("ascii")
        + b"Connection: close\r\n\r\n"
        + body
    )
    try:
        request.settimeout(1.0)
        request.sendall(response)
    except OSError:
        pass
    finally:
        request.close()


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Bound accepted sockets so slow clients cannot exhaust the sidecar."""

    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self._connection_slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request: socket.socket, client_address: object) -> None:
        if not self._connection_slots.acquire(blocking=False):
            _busy_response(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._connection_slots.release()
            raise

    def process_request_thread(self, request: socket.socket, client_address: object) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._connection_slots.release()


EVALUATION_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_EVALUATIONS)


class Handler(BaseHTTPRequestHandler):
    server_version = "AccelBenchPublicJudge/2"
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        super().setup()
        # This timeout covers request-line/header and each body read.  The
        # body helper below also enforces an absolute deadline, preventing a
        # client from keeping a thread alive by sending one byte per timeout.
        self.connection.settimeout(REQUEST_HEADER_TIMEOUT_SECONDS)

    def _receive_archive(self, temporary: str, length: int) -> Path:
        archive = Path(temporary) / "submission.tar.gz"
        remaining = length
        deadline = time.monotonic() + REQUEST_BODY_TIMEOUT_SECONDS
        with archive.open("xb") as output:
            while remaining:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("request body timeout")
                self.connection.settimeout(min(5.0, left))
                try:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                except (socket.timeout, TimeoutError) as error:
                    raise TimeoutError("request body timeout") from error
                except OSError as error:
                    raise EOFError("request body closed") from error
                if not chunk:
                    raise EOFError("request body closed")
                output.write(chunk)
                remaining -= len(chunk)
            output.flush()
            os.fsync(output.fileno())
        if archive.stat().st_size != length:
            raise EOFError("request body size changed")
        return archive

    def do_GET(self) -> None:
        if self.path == "/health":
            body = b"ok\n"
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass
            return
        self.send_error(404)

    def do_POST(self) -> None:
        self.close_connection = True
        if self.path != "/v1/submit":
            self.send_error(404)
            return
        if not EVALUATION_SLOTS.acquire(blocking=False):
            self._reply(_error("public_judge_busy"), status=503)
            return
        try:
            self._do_post()
        finally:
            EVALUATION_SLOTS.release()

    def _do_post(self) -> None:
        values = self.headers.get_all("Content-Length", [])
        transfer_encoding = self.headers.get("Transfer-Encoding", "")
        if transfer_encoding.strip():
            self._reply(_error("request_invalid"), status=400)
            return
        if len(values) != 1:
            self._reply(_error("request_invalid"), status=400)
            return
        raw_length = values[0].strip()
        if not raw_length or any(character < "0" or character > "9" for character in raw_length):
            self._reply(_error("request_invalid"), status=400)
            return
        try:
            length = int(raw_length, 10)
        except (TypeError, ValueError, OverflowError):
            length = -1
        if length < 1 or length > MAX_REQUEST_BYTES:
            self._reply(_error("archive_too_large"), status=413)
            return
        try:
            with tempfile.TemporaryDirectory(prefix="accelbench-sidecar-") as temporary:
                archive = self._receive_archive(temporary, length)
                save_submission(archive)
                # No further request bytes are read while the evaluator runs;
                # leave the socket without a read timeout and cap response I/O
                # separately so a dead client cannot retain a worker forever.
                self.connection.settimeout(None)
                state, stdout_bytes = _run_runner(archive, temporary)
                if state == "timeout":
                    self._reply(_error("public_evaluation_timeout"), status=504)
                    return
                result: dict | None = None
                for line in reversed(stdout_bytes.decode("utf-8", "replace").splitlines()):
                    try:
                        candidate = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(candidate, dict):
                        result = candidate
                        break
                if result is None:
                    self._reply(_error("public_evaluation_failed"), status=500)
                    return
                # The trusted runner intentionally exits with status 1 for a
                # valid, incorrect submission.  Do not discard that semantic
                # result and replace it with a generic transport error: the
                # public OJ must provide real correctness feedback.  Other
                # non-OK states (output limit, timeout) remain fail-closed,
                # and a failed runner may only expose an explicit ``correct:
                # false`` result.
                if state == "failed" and result.get("correct") is not False:
                    self._reply(_error("public_evaluation_failed"), status=500)
                    return
                if state != "ok" and state != "failed":
                    self._reply(_error("public_evaluation_failed"), status=500)
                    return
                self._reply(_project_result(result))
        except TimeoutError:
            self._reply(_error("request_timeout"), status=408)
        except EOFError:
            self._reply(_error("archive_changed_during_read"), status=400)
        except (OSError, ValueError):
            self._reply(_error("public_evaluation_failed"), status=500)

    def _reply(self, body: bytes, *, status: int = 200) -> None:
        try:
            self.connection.settimeout(RESPONSE_WRITE_TIMEOUT_SECONDS)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            # A disconnected participant must not produce a traceback or hold
            # an admission slot beyond the bounded runner cleanup above.
            return

    def log_message(self, *_: object) -> None:
        return


def main() -> None:
    BoundedThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()


if __name__ == "__main__":
    main()
