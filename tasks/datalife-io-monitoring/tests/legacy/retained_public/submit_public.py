#!/usr/bin/env python3
"""Archive-only public evaluator for the active DataLife Histogram task.

The evaluator is deliberately host-owned: the participant supplies one
header, while the host chooses the public cases, reference outputs, timing
phase, and all score fields. Public execution is diagnostic only; it never
loads the private D2 fixture or a baseline denominator.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import json
import math
import os
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load_local_archive_contract() -> Any:
    """Load this task's archive contract without consulting ``sys.path``."""

    spec = importlib.util.spec_from_file_location('accelbench_datalife_archive_contract', HERE / 'archive_contract.py')
    if spec is None or spec.loader is None:
        raise RuntimeError('archive_contract_unavailable')
    module = importlib.util.module_from_spec(spec)
    module_name = 'accelbench_datalife_archive_contract'
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous
        raise
    return module


_ARCHIVE_CONTRACT = _load_local_archive_contract()
ArchiveContractError = _ARCHIVE_CONTRACT.ArchiveContractError
freeze_and_validate_archive = _ARCHIVE_CONTRACT.freeze_and_validate_archive


TASK_SLUG = "datalife_cpu"
VERIFIER_SCHEMA_VERSION = "accelbench.verifier.v1"
ENGINE = HERE / "native" / "native_engine.cpp"
ADAPTER = HERE / "native" / "histogram_adapter.cpp"
SUPPORT = HERE / "native" / "support"
CASE_MANIFEST = HERE / "public_cases.json"
REFERENCE = HERE / "public_reference.json"
ROOT = HERE.parents[4]
OUTPUT_ROOT = ROOT / "workspace" / "pilots" / TASK_SLUG / "native-public-oj"
MAX_CASE_BYTES = 4096
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
BUILD_TIMEOUT_SECONDS = 120
CASE_TIMEOUT_SECONDS = 60
REPLAY_COUNT = 2
PUBLIC_NOTE = (
    "Public DataLife correctness is diagnostic only; formal baseline and "
    "hidden evidence are unavailable."
)
ALLOWED_FAMILIES = frozenset({"steady_latency", "bursty_io"})
REQUIRED_CASE_FIELDS = frozenset(
    {"case_id", "family", "case_file", "case_sha256"}
)


class PublicEvaluationError(RuntimeError):
    """Finite public error category; participant details never escape."""


def _result(**fields: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": "accelbench.public-result.v2",
        "schema_version": VERIFIER_SCHEMA_VERSION,
        "task": TASK_SLUG,
        "metric_source": "public_oj",
        "profile": "public",
        "formal_status": "certification_pending",
        "status": "failed",
        "admissible": False,
        "correct": False,
        "correctness_reward": 0.0,
        "case_count": 0,
        "unique_case_count": 0,
        "case_family_count": 0,
        "correct_case_count": 0,
        "deterministic_replay_passed": False,
        "runtime_seconds": None,
        "submitted_runtime_seconds": None,
        "baseline_seconds": None,
        "baseline_runtime_seconds": None,
        "speedup": None,
        "reward": 0.0,
        "failure_reason": "",
        "error_category": None,
        "error_code": None,
        "hint": None,
        "submission_digest": None,
        "submission_sha256": None,
        "public_note": PUBLIC_NOTE,
        "metric_integrity_note": "correctness_failed",
        "diagnostics": None,
    }
    payload.update(fields)
    correct = payload.get("correct") is True
    payload["schema_version"] = VERIFIER_SCHEMA_VERSION
    payload["task"] = TASK_SLUG
    payload["metric_source"] = "public_oj"
    payload["formal_status"] = "certification_pending"
    payload["status"] = "completed" if correct else "failed"
    payload["correctness_reward"] = 1.0 if correct else 0.0
    # Public runtime is not a score denominator. These fields can only be
    # populated by a separately authorized formal host run.
    payload["baseline_seconds"] = None
    payload["baseline_runtime_seconds"] = None
    payload["speedup"] = None
    payload["reward"] = 0.0
    payload["metric_integrity_note"] = (
        "public_runtime_diagnostic" if correct else "correctness_failed"
    )
    payload["failure_reason"] = (
        "" if correct else str(payload.get("error_category") or "correctness_failed")
    )
    payload["error_code"] = None if correct else payload["failure_reason"]
    payload["submission_sha256"] = payload.get("submission_digest")
    return payload


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _read_json(path: Path, *, max_bytes: int) -> dict[str, Any]:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    if path.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size > max_bytes:
        raise PublicEvaluationError("judge_contract_rejected")
    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_strict_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    if not isinstance(payload, dict):
        raise PublicEvaluationError("judge_contract_rejected")
    return payload


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _limits() -> None:
    resource.setrlimit(
        resource.RLIMIT_CPU, (CASE_TIMEOUT_SECONDS + 1, CASE_TIMEOUT_SECONDS + 1)
    )
    resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))


def _build_limits() -> None:
    resource.setrlimit(
        resource.RLIMIT_CPU, (BUILD_TIMEOUT_SECONDS + 1, BUILD_TIMEOUT_SECONDS + 1)
    )
    resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))


def _group_has_members(group_id: int) -> bool:
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return True
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "stat").read_text(encoding="ascii")
            closing = raw.rfind(")")
            fields = raw[closing + 2 :].split() if closing >= 0 else []
            if len(fields) >= 3 and int(fields[2]) == group_id and fields[0] != "Z":
                return True
        except (OSError, UnicodeDecodeError, ValueError):
            continue
    return False


def _terminate(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=2)


def _sha256(path: Path) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    digest = hashlib.sha256()
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise PublicEvaluationError("judge_contract_rejected")
        with os.fdopen(descriptor, "rb") as stream:
            for chunk in iter(lambda: stream.read(64 * 1024), b""):
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        if (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
            before.st_ctime_ns,
        ) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise PublicEvaluationError("judge_contract_rejected")
    except PublicEvaluationError:
        raise
    except OSError as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    return f"sha256:{digest.hexdigest()}"


def _load_public_contract() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    cases_payload = _read_json(CASE_MANIFEST, max_bytes=MAX_MANIFEST_BYTES)
    reference_payload = _read_json(REFERENCE, max_bytes=MAX_MANIFEST_BYTES)
    if (
        cases_payload.get("schema_version")
        != "accelbench.datalife-native-public-cases.v1"
        or cases_payload.get("slug") != TASK_SLUG
        or cases_payload.get("profile") != "public"
        or reference_payload.get("schema_version")
        != "accelbench.datalife-native-public-reference.v1"
        or reference_payload.get("slug") != TASK_SLUG
        or reference_payload.get("profile") != "public"
    ):
        raise PublicEvaluationError("judge_contract_rejected")
    rows = cases_payload.get("cases")
    outputs = reference_payload.get("outputs")
    if not isinstance(rows, list) or len(rows) != 8 or not isinstance(outputs, dict):
        raise PublicEvaluationError("judge_contract_rejected")
    case_ids: set[str] = set()
    families: set[str] = set()
    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != REQUIRED_CASE_FIELDS:
            raise PublicEvaluationError("judge_contract_rejected")
        case_id = row.get("case_id")
        family = row.get("family")
        case_file = row.get("case_file")
        case_digest = row.get("case_sha256")
        if (
            not isinstance(case_id, str)
            or not case_id.startswith("pub-")
            or case_id in case_ids
            or family not in ALLOWED_FAMILIES
            or not isinstance(case_file, str)
            or not isinstance(case_digest, str)
            or not case_digest.startswith("sha256:")
        ):
            raise PublicEvaluationError("judge_contract_rejected")
        relative = Path(case_file)
        if (
            relative.is_absolute()
            or relative.parts[:1] != ("cases",)
            or len(relative.parts) != 2
            or relative.name != f"{case_id}.case"
        ):
            raise PublicEvaluationError("judge_contract_rejected")
        case_path = HERE / relative
        if (
            _sha256(case_path) != case_digest
            or case_path.lstat().st_size > MAX_CASE_BYTES
        ):
            raise PublicEvaluationError("judge_contract_rejected")
        case_ids.add(case_id)
        families.add(str(family))
        normalized_rows.append(dict(row))
    if families != ALLOWED_FAMILIES or set(outputs) != case_ids:
        raise PublicEvaluationError("judge_contract_rejected")
    normalized_outputs: dict[str, dict[str, Any]] = {}
    required_output = {
        "schema",
        "family",
        "event_count",
        "max_buckets",
        "query_count",
        "query_sum",
        "query_absolute_sum",
        "query_minimum",
        "query_maximum",
        "checksum",
    }
    for case_id, output in outputs.items():
        if (
            not isinstance(case_id, str)
            or not isinstance(output, dict)
            or set(output) != required_output
            or output.get("schema") != "accelbench.datalife-histogram-output.v1"
            or output.get("family") not in ALLOWED_FAMILIES
            or type(output.get("event_count")) is not int
            or type(output.get("max_buckets")) is not int
            or type(output.get("query_count")) is not int
            or not all(
                _finite_number(output.get(field))
                for field in (
                    "query_sum",
                    "query_absolute_sum",
                    "query_minimum",
                    "query_maximum",
                )
            )
            or not isinstance(output.get("checksum"), str)
            or len(output["checksum"]) != 22
            or not output["checksum"].startswith("fnv64:")
        ):
            raise PublicEvaluationError("judge_contract_rejected")
        normalized_outputs[case_id] = dict(output)
    return normalized_rows, normalized_outputs


def _close(actual: float, expected: float) -> bool:
    return abs(actual - expected) <= 1e-10 * max(1.0, abs(expected))


def _compare_output(actual: Any, expected: Any) -> bool:
    required = {
        "schema",
        "family",
        "event_count",
        "max_buckets",
        "query_count",
        "query_sum",
        "query_absolute_sum",
        "query_minimum",
        "query_maximum",
        "checksum",
    }
    if not isinstance(actual, dict) or set(actual) != required or not isinstance(expected, dict):
        return False
    if (
        actual.get("schema") != "accelbench.datalife-histogram-output.v1"
        or actual.get("family") != expected.get("family")
        or type(actual.get("event_count")) is not int
        or actual.get("event_count") != expected.get("event_count")
        or type(actual.get("max_buckets")) is not int
        or actual.get("max_buckets") != expected.get("max_buckets")
        or type(actual.get("query_count")) is not int
        or actual.get("query_count") != expected.get("query_count")
    ):
        return False
    for field in (
        "query_sum",
        "query_absolute_sum",
        "query_minimum",
        "query_maximum",
    ):
        if (
            not _finite_number(actual.get(field))
            or not _finite_number(expected.get(field))
            or not _close(float(actual[field]), float(expected[field]))
        ):
            return False
    checksum = actual.get("checksum")
    return (
        isinstance(checksum, str)
        and len(checksum) == 22
        and checksum.startswith("fnv64:")
        and checksum == expected.get("checksum")
    )


def _run_build(command: list[str], build_root: Path, label: str) -> None:
    stdout_path = build_root / f"{label}.stdout"
    stderr_path = build_root / f"{label}.stderr"
    process: subprocess.Popen[bytes] | None = None
    try:
        with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
            process = subprocess.Popen(
                command,
                cwd=build_root,
                env={
                    "PATH": "/usr/bin:/bin",
                    "HOME": str(build_root),
                    "TMPDIR": str(build_root),
                    "LC_ALL": "C",
                    "LANG": "C",
                },
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                preexec_fn=_build_limits,
            )
            try:
                process.wait(timeout=BUILD_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as error:
                _terminate(process)
                raise PublicEvaluationError("native_build_timeout") from error
    except PublicEvaluationError:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        if process is not None:
            _terminate(process)
        raise PublicEvaluationError("native_build_failed") from error
    if process is None or process.returncode != 0:
        raise PublicEvaluationError("native_build_failed")
    if _group_has_members(process.pid):
        _terminate(process)
        raise PublicEvaluationError("participant_process_group_not_drained")


def _build(header: Path, build_root: Path) -> Path:
    trusted_files = (
        ENGINE,
        ADAPTER,
        SUPPORT / "ReaderWriterLock.h",
        SUPPORT / "UnixIO.h",
    )
    if (
        shutil.which("g++") != "/usr/bin/g++"
        or any(path.is_symlink() or not path.is_file() for path in trusted_files)
    ):
        raise PublicEvaluationError("native_build_tool_unavailable")
    _run_build(
        [
            "/usr/bin/g++",
            "-O3",
            "-std=gnu++17",
            "-march=x86-64-v3",
            "-pthread",
            f"-I{header.parent}",
            f"-I{SUPPORT}",
            "-c",
            str(ADAPTER),
            "-o",
            str(build_root / "adapter.o"),
        ],
        build_root,
        "adapter",
    )
    _run_build(
        [
            "/usr/bin/g++",
            "-O3",
            "-std=gnu++17",
            "-march=x86-64-v3",
            "-pthread",
            "-c",
            str(ENGINE),
            "-o",
            str(build_root / "engine.o"),
        ],
        build_root,
        "engine",
    )
    binary = build_root / "native_engine"
    _run_build(
        [
            "/usr/bin/g++",
            "-pthread",
            str(build_root / "engine.o"),
            str(build_root / "adapter.o"),
            "-o",
            str(binary),
        ],
        build_root,
        "link",
    )
    if binary.is_symlink() or not binary.is_file():
        raise PublicEvaluationError("native_build_failed")
    os.chmod(binary, 0o500)
    return binary


def _run_case(binary: Path, case_path: Path, run_root: Path) -> tuple[dict[str, Any], float]:
    try:
        metadata = case_path.lstat()
    except OSError as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    if case_path.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_CASE_BYTES:
        raise PublicEvaluationError("judge_contract_rejected")
    run_root.mkdir(mode=0o700)
    stdout_path = run_root / "stdout.json"
    stderr_path = run_root / "stderr"
    started = time.monotonic()
    process: subprocess.Popen[bytes] | None = None
    try:
        case_descriptor = os.open(case_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with (
            os.fdopen(case_descriptor, "rb") as stdin,
            stdout_path.open("xb") as stdout,
            stderr_path.open("xb") as stderr,
        ):
            process = subprocess.Popen(
                [str(binary)],
                cwd=run_root,
                env={
                    "PATH": "/usr/bin:/bin",
                    "HOME": str(run_root),
                    "TMPDIR": str(run_root),
                    "LC_ALL": "C",
                    "LANG": "C",
                },
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                preexec_fn=_limits,
            )
            try:
                process.wait(timeout=CASE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as error:
                _terminate(process)
                raise PublicEvaluationError("native_run_timeout") from error
    except PublicEvaluationError:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        if process is not None:
            _terminate(process)
        raise PublicEvaluationError("native_run_failed") from error
    elapsed = time.monotonic() - started
    if process is None:
        raise PublicEvaluationError("native_run_failed")
    if _group_has_members(process.pid):
        _terminate(process)
        raise PublicEvaluationError("participant_process_group_not_drained")
    if (
        process.returncode != 0
        or stdout_path.stat().st_size > MAX_OUTPUT_BYTES
        or stderr_path.stat().st_size != 0
    ):
        raise PublicEvaluationError("native_run_failed")
    raw = stdout_path.read_bytes()
    lines = raw.splitlines()
    if len(lines) != 1 or len(raw) > MAX_OUTPUT_BYTES:
        raise PublicEvaluationError("native_output_invalid")
    try:
        payload = json.loads(
            lines[0].decode("utf-8"),
            object_pairs_hook=_strict_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise PublicEvaluationError("native_output_invalid") from error
    if not isinstance(payload, dict):
        raise PublicEvaluationError("native_output_invalid")
    return payload, elapsed


def evaluate(solution_archive: Path) -> dict[str, Any]:
    submission_digest: str | None = None
    try:
        rows, outputs = _load_public_contract()
        OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="accelbench-datalife-public-", dir=OUTPUT_ROOT
        ) as temporary:
            run_root = Path(temporary)
            submission_digest, header = freeze_and_validate_archive(
                solution_archive, run_root / "submission.tar"
            )
            binary = _build(header, run_root)
            passed = 0
            aggregate_seconds = 0.0
            deterministic_replay = True
            for index, row in enumerate(rows, start=1):
                case_id = str(row["case_id"])
                case_path = HERE / str(row["case_file"])
                replay_outputs: list[dict[str, Any]] = []
                for replay in range(REPLAY_COUNT):
                    actual, elapsed = _run_case(
                        binary,
                        case_path,
                        run_root / f"case-{index:02d}-replay-{replay + 1}",
                    )
                    aggregate_seconds += elapsed
                    replay_outputs.append(actual)
                case_deterministic = replay_outputs[0] == replay_outputs[1]
                deterministic_replay = deterministic_replay and case_deterministic
                if case_deterministic and all(
                    _compare_output(actual, outputs[case_id])
                    for actual in replay_outputs
                ):
                    passed += 1
            correct = passed == len(rows) and deterministic_replay
            return _result(
                admissible=True,
                correct=correct,
                case_count=len(rows),
                unique_case_count=len(rows),
                case_family_count=len({str(row["family"]) for row in rows}),
                correct_case_count=passed,
                deterministic_replay_passed=deterministic_replay,
                runtime_seconds=aggregate_seconds,
                error_category=None if correct else "correctness_mismatch",
                hint=(
                    "native public DataLife Histogram cases passed; formal hidden evidence remains unavailable"
                    if correct
                    else None
                ),
                submission_digest=submission_digest,
                diagnostics={
                    "case_replay_count": len(rows) * REPLAY_COUNT,
                    "build_phase_included_in_runtime": False,
                    "public_runtime_diagnostic_only": True,
                },
            )
    except ArchiveContractError as error:
        return _result(
            failure_reason=str(error),
            error_category=str(error),
            submission_digest=submission_digest,
        )
    except (OSError, subprocess.SubprocessError, PublicEvaluationError) as error:
        category = (
            str(error)
            if isinstance(error, PublicEvaluationError)
            else "public_evaluation_failed"
        )
        return _result(
            failure_reason=category,
            error_category=category,
            submission_digest=submission_digest,
        )
    except Exception:
        return _result(
            failure_reason="public_evaluation_failed",
            error_category="public_evaluation_failed",
            submission_digest=submission_digest,
        )


def submit_public(solution_archive: str | Path) -> dict[str, Any]:
    """Submit one immutable archive; workload and metric choices stay host-owned."""
    return evaluate(Path(solution_archive))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solution_archive", type=Path)
    args = parser.parse_args()
    result = submit_public(args.solution_archive)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["admissible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
