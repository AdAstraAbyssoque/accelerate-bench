#!/usr/bin/env python3
"""Small serialized HTTP boundary for the task-owned public evaluator."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from application_judge import evaluate

ACTIVE = threading.Lock()
CONNECTIONS = threading.BoundedSemaphore(16)
MAX_ARCHIVE = 128 * 1024**2
SUBMISSION_DIR = Path("/tmp/public-submissions")
SUBMISSION_DIR.mkdir(mode=0o700, exist_ok=True)


def save_submission(data: bytes) -> Path:
    archive = SUBMISSION_DIR / f"{time.time_ns()}.tar.gz"
    archive.write_bytes(data)
    archive.chmod(0o600)
    return archive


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
    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *_args) -> None:
        return

    def respond(self, value: dict, status: int = 200) -> None:
        body = json.dumps(value, sort_keys=True, allow_nan=False).encode() + b"\n"
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.respond({"ready": self.path == "/health"}, 200 if self.path == "/health" else 404)

    def do_POST(self) -> None:
        if self.path != "/submit":
            self.respond({"correct": False, "failure_reason": "not_found"}, 404)
            return
        if not ACTIVE.acquire(blocking=False):
            self.respond({"correct": False, "failure_reason": "public_judge_busy"}, 429)
            return
        try:
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if not 0 < length <= MAX_ARCHIVE or self.headers.get("Transfer-Encoding"):
                raise ValueError("archive_size_rejected")
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError("request_truncated")
            result = evaluate(save_submission(data))
            result["profile"] = "public"
            result["formal_status"] = "not_formal"
            result["reward"] = 0.0
            result["public_correctness_reward"] = 1.0 if result.get("correct") is True else 0.0
            if result.get("correct") is not True:
                reason = str(result.get("failure_reason", "public_evaluation_failed"))
                result["failure_reason"] = reason[:256]
            self.respond(result)
        except Exception:
            self.respond(
                {"correct": False, "failure_reason": "request_or_archive_rejected"},
                400,
            )
        finally:
            ACTIVE.release()


if __name__ == "__main__":
    Server(("0.0.0.0", 8080), Handler).serve_forever()
