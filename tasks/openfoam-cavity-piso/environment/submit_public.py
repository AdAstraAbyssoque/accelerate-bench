#!/usr/bin/env python3
"""Selector-free client for the isolated public judge sidecar."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINT = "http://public-judge:8080/submit"
MAX_ARCHIVE = 128 * 1024**2


def read_archive(path: Path) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_ARCHIVE:
            raise ValueError("submission_archive_invalid")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            data = stream.read(MAX_ARCHIVE + 1)
        if len(data) != info.st_size:
            raise ValueError("submission_archive_changed")
        return data
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def make_archive(root: Path) -> bytes:
    members = [item for item in os.environ.get("PUBLIC_SUBMISSION_MEMBERS", "").split(":") if item]
    if not members:
        raise ValueError("submission_members_missing")
    with tempfile.TemporaryDirectory(prefix="public-submit-") as temporary:
        archive = Path(temporary) / "submission.tar.gz"
        with tarfile.open(archive, "w:gz", format=tarfile.PAX_FORMAT, dereference=False) as bundle:
            for relative in members:
                path = root / relative
                info = path.lstat()
                if path.is_symlink() or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                    raise ValueError("submission_member_invalid")
                bundle.add(path, arcname=relative, recursive=True)
        return read_archive(archive)


def submit_public(archive: str | os.PathLike[str] | None = None) -> dict:
    data = read_archive(Path(archive)) if archive else make_archive(Path("/app"))
    request = urllib.request.Request(
        ENDPOINT,
        data=data,
        method="POST",
        headers={"Content-Type": "application/gzip", "Content-Length": str(len(data))},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=float(os.environ.get("PUBLIC_JUDGE_TIMEOUT", "7200"))) as response:
            result = json.loads(response.read(64 * 1024).decode())
    except (OSError, urllib.error.URLError, TimeoutError, UnicodeError, json.JSONDecodeError):
        result = {"correct": False, "failure_reason": "public_judge_unreachable", "reward": 0.0}
    if isinstance(result, dict):
        result.setdefault("submission_digest", "sha256:" + hashlib.sha256(data).hexdigest())
        return result
    return {"correct": False, "failure_reason": "public_result_invalid", "reward": 0.0}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("archive", nargs="?", type=Path)
    args = parser.parse_args()
    value = submit_public(args.archive)
    print(json.dumps(value, sort_keys=True, allow_nan=False))
    raise SystemExit(0 if value.get("correct") is True else 1)
