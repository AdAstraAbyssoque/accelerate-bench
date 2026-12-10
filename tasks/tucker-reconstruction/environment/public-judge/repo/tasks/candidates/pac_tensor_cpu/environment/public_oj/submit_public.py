#!/usr/bin/env python3
"""Bounded public OJ for the staged PAC tensor CPU candidate."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import stat
import subprocess
import tarfile
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent; FIXTURE = SCRIPT_DIR.parent / "workspace" / "public_fixture.json"; MAX_ARCHIVE_BYTES = 8 * 1024 * 1024; MAX_UNPACKED_BYTES = 32 * 1024 * 1024; MAX_FILES = 32; MAX_COMPRESSION_RATIO = 100.0; ALLOWED_NAMES = {"solver.py", "build.sh"}
ERRORS = frozenset({"archive_missing", "archive_too_large", "archive_file_count_rejected", "archive_member_rejected", "archive_unpacked_size_rejected", "archive_compression_ratio_rejected", "archive_format_rejected", "archive_changed_during_read", "solver_missing", "solver_import_failed", "solver_api_missing", "public_fixture_unavailable", "public_fixture_schema_rejected", "public_fixture_cases_rejected", "public_reference_unavailable", "public_evaluation_failed", "correctness_mismatch"})
RUNNER_SOURCE = r'''import importlib.util, json, sys
path = sys.argv[1]
spec = importlib.util.spec_from_file_location("candidate_solver", path)
if spec is None or spec.loader is None: raise SystemExit(20)
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
solve_case = getattr(module, "solve_case", None)
if not callable(solve_case): raise SystemExit(21)
request = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
result = solve_case(request["case"])
print(json.dumps({"ok": True, "result": result}, allow_nan=False, separators=(",", ":")))
'''


def _result(**fields: Any) -> dict[str, Any]:
    result = {"schema": "accelbench.public-result.v2", "profile": "public", "formal_status": "not_formal", "correct": False, "case_count": 0, "runtime_seconds": None, "baseline_runtime_seconds": None, "speedup": None, "error_category": None, "hint": None}; result.update(fields); return result


def _freeze(path: Path, destination: Path) -> tuple[int, str]:
    try: fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error: raise ValueError("archive_missing") from error
    size = 0
    try:
        with os.fdopen(fd, "rb") as source, destination.open('xb') as frozen:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode): raise ValueError("archive_missing")
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES: raise ValueError("archive_too_large")
                frozen.write(chunk)
            frozen.flush(); os.fsync(frozen.fileno()); after = os.fstat(source.fileno())
            if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns): raise ValueError("archive_changed_during_read")
    except OSError as error: raise ValueError("archive_format_rejected") from error
    if size == 0: raise ValueError("archive_missing")
    return size, ""


def _extract(path: Path, destination: Path) -> Path:
    frozen = destination.parent / ".frozen-archive.bin"
    try:
        size, _ = _freeze(path, frozen)
        with tarfile.open(frozen, "r:*") as archive:
            members = archive.getmembers()
            if not members or len(members) > MAX_FILES: raise ValueError("archive_file_count_rejected")
            names, canonical_names, total = set(), set(), 0
            for member in members:
                raw, normalized = member.name, Path(member.name).as_posix(); canonical = unicodedata.normalize("NFKC", normalized).casefold()
                if (not raw or "\x00" in raw or "\\" in raw or Path(raw).is_absolute() or ".." in Path(raw).parts or normalized in names or canonical in canonical_names or raw not in ALLOWED_NAMES or not member.isfile() or member.mode & 0o7000): raise ValueError("archive_member_rejected")
                names.add(normalized); canonical_names.add(canonical); total += member.size
                if total > MAX_UNPACKED_BYTES: raise ValueError("archive_unpacked_size_rejected")
                if total > max(1, size) * MAX_COMPRESSION_RATIO: raise ValueError("archive_compression_ratio_rejected")
            if "solver.py" not in names: raise ValueError("solver_missing")
            for member in members:
                source = archive.extractfile(member)
                if source is None: raise ValueError("archive_member_rejected")
                with source, (destination / member.name).open('xb') as target:
                    os.chmod(destination / member.name, 0o600); written = 0
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if written > MAX_UNPACKED_BYTES: raise ValueError("archive_unpacked_size_rejected")
                        target.write(chunk)
                    if written != member.size: raise ValueError("archive_member_rejected")
    except ValueError: raise
    except (OSError, tarfile.TarError) as error: raise ValueError("archive_format_rejected") from error
    finally: frozen.unlink(missing_ok=True)
    return destination / "solver.py"


def _cases() -> list[dict[str, Any]]:
    try: payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error: raise ValueError("public_fixture_unavailable") from error
    if payload.get("schema_version") != "accelbench.pac-tensor-cpu-public-fixture.v1": raise ValueError("public_fixture_schema_rejected")
    cases = payload.get("cases")
    if payload.get("profile") != "public" or not isinstance(cases, list) or not 1 <= len(cases) <= 8 or any(not isinstance(case, dict) for case in cases): raise ValueError("public_fixture_cases_rejected")
    return cases


def _reference(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    spec = importlib.util.spec_from_file_location("pac_tensor_public_reference", SCRIPT_DIR / "reference.py")
    if spec is None or spec.loader is None: raise ValueError("public_reference_unavailable")
    module = importlib.util.module_from_spec(spec); module_spec = getattr(spec, "loader"); module_spec.exec_module(module); return [module.expected_output(case) for case in cases]


def _run(case: dict[str, Any], solver: Path, runner: Path, work: Path) -> tuple[Any, float]:
    work.mkdir(parents=True); (work / "home").mkdir(); (work / "tmp").mkdir(); env = {"PATH": "/usr/bin:/bin", "HOME": str(work / "home"), "TMPDIR": str(work / "tmp"), "LC_ALL": "C", "LANG": "C", "PYTHONNOUSERSITE": "1"}; started = time.monotonic()
    try: process = subprocess.run([os.environ.get("PYTHON", "python3"), '-I', str(runner), str(solver)], cwd=work, env=env, input=json.dumps({"case": case}, separators=(",", ":")) + "\n", capture_output=True, text=True, timeout=300, check=False)
    except (OSError, subprocess.TimeoutExpired) as error: raise ValueError("public_evaluation_failed") from error
    if process.returncode != 0 or len(process.stdout.splitlines()) != 1: raise ValueError("public_evaluation_failed")
    try: payload = json.loads(process.stdout)
    except (json.JSONDecodeError, RecursionError) as error: raise ValueError("public_evaluation_failed") from error
    if not isinstance(payload, dict) or payload.get("ok") is not True or "result" not in payload: raise ValueError("public_evaluation_failed")
    return payload["result"], time.monotonic() - started


def evaluate(archive: Path) -> dict[str, Any]:
    try:
        cases = _cases(); expected = _reference(cases)
        with tempfile.TemporaryDirectory(prefix="pac-tensor-public-") as temporary:
            root = Path(temporary); solver = _extract(archive, root); runner = root / "runner.py"; runner.write_text(RUNNER_SOURCE, encoding="utf-8"); actual, runtime = [], 0.0
            for index, case in enumerate(cases): value, elapsed = _run(case, solver, runner, root / f"case-{index:02d}"); actual.append(value); runtime += elapsed
        spec = importlib.util.spec_from_file_location("pac_tensor_public_reference_compare", SCRIPT_DIR / "reference.py")
        if spec is None or spec.loader is None: raise ValueError("public_reference_unavailable")
        reference = importlib.util.module_from_spec(spec); spec.loader.exec_module(reference); correct = all(reference.close_output(value, target) for value, target in zip(actual, expected, strict=True)); start = time.monotonic(); _reference(cases); baseline = time.monotonic() - start
        return _result(correct=correct, case_count=len(cases), runtime_seconds=runtime, baseline_runtime_seconds=baseline, speedup=(baseline / runtime if correct and runtime > 0 else None), error_category=None if correct else "correctness_mismatch", hint="public cases passed; PAC draft, exact judge, and baseline are unavailable in this candidate" if correct else None)
    except ValueError as error: return _result(error_category=str(error) if str(error) in ERRORS else "public_evaluation_failed")
    except Exception: return _result(error_category="public_evaluation_failed")


def main() -> int:
    parser = argparse.ArgumentParser(); parser.add_argument("solution_archive", type=Path); parser.add_argument("--json", dest="json_path", type=Path); args = parser.parse_args(); result = evaluate(args.solution_archive); encoded = json.dumps(result, sort_keys=True); print(encoded)
    if args.json_path: args.json_path.write_text(encoded + "\n", encoding="utf-8")
    return 0 if result["correct"] else 1


if __name__ == "__main__": raise SystemExit(main())
