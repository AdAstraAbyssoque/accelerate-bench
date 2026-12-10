#!/usr/bin/env python3
"""Host-owned public judge for the active native HPL task.

The public entry point accepts only a frozen archive (or the one-file Harbor
workspace equivalent).  It reports correctness and diagnostic runtime while
keeping the baseline, hidden workload, and performance reward host-owned.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import stat
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

PUBLIC_ROOT = Path(__file__).resolve().parent


def _load_local_module(name: str, filename: str) -> Any:
    """Load a sibling public helper without consulting process-global names."""

    spec = importlib.util.spec_from_file_location(name, PUBLIC_ROOT / filename)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'public_module_unavailable:{filename}')
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous
        raise
    return module


native_runtime = _load_local_module('accelbench_hpl_public_native_runtime', 'native_runtime.py')
_ARCHIVE_CONTRACT = _load_local_module('accelbench_hpl_public_archive_contract', 'archive_contract.py')
ArchiveContractError = _ARCHIVE_CONTRACT.ArchiveContractError
freeze_and_validate_archive = _ARCHIVE_CONTRACT.freeze_and_validate_archive
EDITABLE_PATH = native_runtime.EDITABLE_PATH
VERIFIER_SCHEMA_VERSION = "accelbench.verifier.v1"
VERIFIER_TASK_SLUG = "hpl_cpu"
PUBLIC_NOTE = (
    "Public-safe judge response: hidden case details, reference outputs, and verifier logs are not returned."
)


def _with_verifier_schema(payload: dict[str, Any], metric_source: str = "public_oj") -> dict[str, Any]:
    """Canonicalize host metrics and discard participant-controlled detail."""

    working = dict(payload)
    for field in (
        "cases",
        "case_results",
        "case_details",
        "case_outputs",
        "reference_cases",
        "reference_outputs",
        "hidden_cases",
        "private_cases",
        "rows",
    ):
        working.pop(field, None)

    def to_float(value: Any) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            parsed = float(str(value).strip())
        except (TypeError, ValueError, OverflowError):
            return None
        return parsed if math.isfinite(parsed) else None

    def append_note(note: str) -> None:
        current = str(working.get("metric_integrity_note") or "")
        notes = [item for item in current.split(",") if item]
        if note not in notes:
            notes.append(note)
        working["metric_integrity_note"] = ",".join(notes) or "ok"

    baseline = to_float(working.get("baseline_seconds", working.get("baseline_runtime_seconds")))
    runtime = to_float(working.get("runtime_seconds"))
    claimed_speedup = to_float(working.get("speedup"))
    correct = working.get("correct") is True
    working.update(
        {
            "schema_version": VERIFIER_SCHEMA_VERSION,
            "task": VERIFIER_TASK_SLUG,
            "metric_source": metric_source,
            "baseline_seconds": baseline,
            "baseline_runtime_seconds": baseline,
            "runtime_seconds": runtime,
            "correctness_reward": 1.0 if correct else 0.0,
            "metric_integrity_note": "ok" if correct else "correctness_failed",
        }
    )
    if correct and baseline is not None and baseline > 0.0 and runtime is not None and runtime > 0.0:
        expected_speedup = baseline / runtime
        if claimed_speedup is not None and abs(claimed_speedup - expected_speedup) > max(
            1.0e-9, abs(expected_speedup) * 1.0e-6
        ):
            append_note("raw_speedup_mismatch_recomputed")
        working["speedup"] = expected_speedup
    else:
        working["speedup"] = None
        working["reward"] = 0.0
        if correct:
            append_note("missing_performance_metrics")
    if not correct:
        working["reward"] = 0.0
    reward = to_float(working.get("reward"))
    if reward is None or not 0.0 <= reward <= 1.0:
        append_note("invalid_reward_suppressed")
        reward = 0.0
    working["reward"] = reward
    return working


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def _canonical_result(
    *,
    correct: bool,
    case_count: int,
    family_count: int,
    runtime_seconds: float | None,
    failure: str,
    submission_digest: str | None,
) -> dict[str, Any]:
    # Baseline and speedup are deliberately absent from the public scoring
    # path.  They are generated only by a separate host-side certification
    # runner after the submission snapshot is frozen.
    return _with_verifier_schema({
        "task": "hpl_cpu",
        "metric_source": "public_oj",
        "formal_status": "certification_pending",
        "correct": bool(correct),
        "case_count": int(case_count),
        "unique_case_count": int(case_count),
        "case_family_count": int(family_count),
        "correct_case_count": int(case_count) if correct else 0,
        "deterministic_replay_passed": bool(correct),
        "runtime_seconds": runtime_seconds,
        "submitted_runtime_seconds": runtime_seconds,
        "baseline_seconds": None,
        "baseline_runtime_seconds": None,
        "speedup": None,
        "correctness_reward": 1.0 if correct else 0.0,
        "reward": 0.0,
        "failure_reason": "" if correct else failure,
        "error_code": None if correct else failure,
        "submission_digest": submission_digest,
        "metric_integrity_note": "public_runtime_only" if correct else "correctness_failed",
        "public_note": PUBLIC_NOTE,
    })


def _copy_regular(source: Path, destination: Path, maximum: int = 512 * 1024) -> str:
    """Copy one regular file through an O_NOFOLLOW descriptor and hash it."""
    try:
        descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise RuntimeError("submission_invalid") from error
    digest = hashlib.sha256()
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= maximum:
            raise RuntimeError("submission_invalid")
        with os.fdopen(descriptor, "rb") as source_stream, destination.open("xb") as target:
            descriptor = -1
            copied = 0
            while chunk := source_stream.read(1024 * 1024):
                copied += len(chunk)
                if copied > maximum:
                    raise RuntimeError("submission_invalid")
                digest.update(chunk)
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        destination.chmod(0o600)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    return f"sha256:{digest.hexdigest()}"


def _archive_from_directory(directory: Path, destination: Path) -> str:
    """Freeze a Harbor-mounted editable workspace as a one-member tar archive."""
    submitted = native_runtime._submission_files(directory.absolute())
    with tempfile.TemporaryDirectory(prefix="hpl-submission-freeze-") as temporary:
        staged = Path(temporary) / "HPL_dlaswp00N.c"
        _copy_regular(submitted, staged)
        with tarfile.open(destination, "w:gz", format=tarfile.PAX_FORMAT) as archive:
            info = tarfile.TarInfo(EDITABLE_PATH)
            info.size = staged.stat().st_size
            info.mode = 0o600
            info.mtime = 0
            with staged.open("rb") as stream:
                archive.addfile(info, stream)
        destination.chmod(0o600)
    return native_runtime.sha256(destination)


def _freeze_input(submission: Path, destination: Path) -> tuple[str, Path]:
    if submission.is_dir():
        digest = _archive_from_directory(submission, destination)
        # Re-run the bounded member policy on the frozen bytes.  This also
        # rejects a malformed archive produced by a surprising filesystem.
        checked_digest, checked = freeze_and_validate_archive(destination, destination.with_name("checked.tar"))
        if checked_digest != digest:
            raise RuntimeError("submission_digest_mismatch")
        return checked_digest, checked
    try:
        digest, checked = freeze_and_validate_archive(submission, destination)
    except (ArchiveContractError, OSError, ValueError) as error:
        raise RuntimeError("submission_archive_rejected") from error
    return digest, checked


def evaluate(submission: Path, log_dir: Path) -> dict[str, Any]:
    build_seconds: float | None = None
    submission_digest: str | None = None
    try:
        validation = native_runtime.validate_fixture(PUBLIC_ROOT / "public_fixture.json")
        if validation.get("status") != "pass" or validation.get("profile") != "public":
            raise RuntimeError("fixture_validation_failed")
        log_dir = log_dir.absolute()
        log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Runtime artifacts never live beside source files or in the
        # participant workspace.  The caller receives only metrics.json.
        output_root = native_runtime.ROOT / "workspace/hpl_cpu/public-oj"
        output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix="hpl-public-intake-", dir=output_root) as temporary:
            frozen_path = Path(temporary) / "submission.tar"
            submission_digest, frozen_archive = _freeze_input(submission, frozen_path)
            _, build = native_runtime.prepare_overlay(
                output_root=output_root / "builds",
                submission_archive=frozen_archive,
                pristine=False,
            )
            build_report = native_runtime.ROOT / build["artifacts"]["run_root"] / "build-report.json"
            _, run = native_runtime.run_overlay(
                build_report=build_report,
                profile="public",
                output_root=output_root / "runs",
                deterministic_replay=True,
            )
        correctness = run.get("correctness")
        runtime = run.get("runtime")
        if not isinstance(correctness, dict) or not isinstance(runtime, dict):
            raise RuntimeError("native_run_failed")
        correct = correctness.get("all_cases_passed") is True
        runtime_seconds = _finite(runtime.get("aggregate_seconds"))
        case_count = run.get("case_count")
        family_count = run.get("family_count")
        if type(case_count) is not int or type(family_count) is not int or runtime_seconds is None:
            raise RuntimeError("native_run_failed")
        return _canonical_result(
            correct=correct,
            case_count=case_count,
            family_count=family_count,
            runtime_seconds=runtime_seconds,
            failure="correctness_failed" if not correct else "",
            submission_digest=submission_digest,
        )
    except native_runtime.NativeHplError as error:
        category = {
            "archive_missing": "archive_invalid",
            "archive_member_rejected": "archive_invalid",
            "submission_archive_rejected": "archive_invalid",
            "submission_editable_surface_mismatch": "archive_invalid",
            "source_identity_mismatch": "build_failed",
            "native_overlay_command_failed": "build_failed",
            "native_build_artifact_invalid": "build_failed",
            "native_build_tool_unavailable": "build_failed",
            "native_case_execution_failed": "correctness_failed",
            "native_output_schema_invalid": "result_invalid",
            "fixture_validation_failed": "judge_failed",
        }.get(str(error), "judge_failed")
        return _canonical_result(
            correct=False,
            case_count=0,
            family_count=0,
            runtime_seconds=None,
            failure=category,
            submission_digest=submission_digest,
        )
    except Exception:
        return _canonical_result(
            correct=False,
            case_count=0,
            family_count=0,
            runtime_seconds=None,
            failure="judge_failed",
            submission_digest=submission_digest,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solution_archive", nargs="?", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--submission-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--log-dir", type=Path, default=Path(os.environ.get("LOG_DIR", "/logs/verifier")), help=argparse.SUPPRESS)
    args = parser.parse_args()
    submission = args.submission_dir or args.solution_archive
    if submission is None:
        parser.error("a frozen submission workspace or archive is required")
    result = evaluate(submission, args.log_dir)
    args.log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    (args.log_dir / "metrics.json").write_text(
        json.dumps(result, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )
    (args.log_dir / "reward.json").write_text('{"reward": 0.0}\n', encoding="utf-8")
    (args.log_dir / "reward.txt").write_text("0.0\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["correct"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
