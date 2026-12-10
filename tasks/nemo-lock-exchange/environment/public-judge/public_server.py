"""Serialized bounded public evaluator for the NEMO application."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
from pathlib import Path
import tempfile
import time
import threading

from application_judge import evaluate

ACTIVE = threading.Lock()
CONNECTIONS = threading.BoundedSemaphore(16)
MAX_ARCHIVE = 256 * 1024**2


SUBMISSION_DIR = Path("/tmp/public-submissions")
SUBMISSION_DIR.mkdir(exist_ok=True)


def save_submission(data: bytes) -> Path:
    archive = SUBMISSION_DIR / f"{time.time_ns()}.tar.gz"
    archive.write_bytes(data)
    return archive


def log_public_failure(result, submission):
    """Keep bounded diagnostics with the archived submission and in stderr."""
    if result.get("correct") is True:
        return
    record = {
        "event": "public_evaluation_failure",
        "submission_archive": submission.name,
        "failure_reason": str(result.get("failure_reason", "public_evaluation_failed"))[:256],
        "diagnostic": str(result.get("public_diagnostic", ""))[-8192:],
        "stages": [
            {key: stage[key] for key in ("stage", "exit_code", "wall_seconds") if key in stage}
            for stage in result.get("stages", [])[-64:]
        ],
    }
    print(json.dumps(record, ensure_ascii=True), file=sys.stderr, flush=True)
    # Harbor already exports SUBMISSION_DIR from the judge before cleanup.
    # Exclusive root-only files cannot be replaced through candidate symlinks.
    try:
        target = submission.with_name(submission.name + ".failure.json")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, ensure_ascii=True)
            stream.write("\n")
    except OSError as error:
        # An optional operator-log failure must not change the public verdict.
        print(json.dumps({"event": "operator_diagnostic_write_failed", "errno": error.errno}),
              file=sys.stderr, flush=True)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def process_request(self, request, address):
        if not CONNECTIONS.acquire(blocking=False):
            request.close()
            return
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            CONNECTIONS.release()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(60)

    def log_message(self, *args):
        pass

    def respond(self, status, value):
        body = json.dumps(value, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.respond(200 if self.path == "/health" else 404, {"ready": self.path == "/health"})

    def do_POST(self):
        if self.path != "/submit":
            self.respond(404, {"correct": False})
            return
        if not ACTIVE.acquire(blocking=False):
            self.respond(429, {"correct": False, "failure_reason": "public_judge_busy"})
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 < length <= MAX_ARCHIVE or self.headers.get("Transfer-Encoding"):
                raise ValueError("archive_size_rejected")
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError("request_truncated")
            with tempfile.TemporaryDirectory(prefix="nemo-public-upload-") as temporary:
                archive = Path(temporary) / "submission.tar.gz"
                archive.write_bytes(data); saved_submission = save_submission(data)
                result = evaluate(Path("/opt/judge"), archive, Path("/opt/nemo-build"), private=False, archive=True)
            log_public_failure(result, saved_submission)
            response = {
                key: result[key]
                for key in ("correct", "runtime_seconds", "baseline_seconds", "speedup", "deterministic_replay_passed", "application_cases", "legacy_regressions")
                if key in result
            }
            response["public_correctness_reward"] = float(result.get("correct") is True)
            if result.get("correct") is not True:
                response["failure_reason"] = result.get("failure_reason", "public_evaluation_failed")[:256]
            self.respond(200, response)
        except Exception:
            self.respond(400, {"correct": False, "failure_reason": "request_or_archive_rejected"})
        finally:
            ACTIVE.release()


if __name__ == "__main__":
    Server(("0.0.0.0", 8080), Handler).serve_forever()
