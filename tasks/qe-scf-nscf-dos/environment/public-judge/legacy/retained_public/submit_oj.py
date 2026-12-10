#!/usr/bin/env python3
"""Archive-only public entry point for the native Quantum ESPRESSO ylmr2 candidate."""

from __future__ import annotations

import argparse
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

SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE = Path(
    os.environ.get("ACCELBENCH_QE_PACKAGE", str(SCRIPT_DIR.parent.parent))
).resolve()
RUNTIME_DIR = PACKAGE / "environment/vendor/runtime"


def _load_local_module(name: str, path: Path) -> Any:
    """Load a task-local runtime helper without consulting ``sys.path``."""

    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'public_module_unavailable:{path.name}')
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


_ARCHIVE_CONTRACT = _load_local_module(
    'accelbench_qe_public_archive_contract', SCRIPT_DIR / 'archive_contract.py'
)
prepare = _load_local_module('accelbench_qe_public_prepare', RUNTIME_DIR / 'prepare_native_overlay.py')
runner = _load_local_module('accelbench_qe_public_runner', RUNTIME_DIR / 'run_native_overlay.py')
surface = _load_local_module('accelbench_qe_public_surface', RUNTIME_DIR / 'verify_native_surface.py')
freeze_and_validate_archive = _ARCHIVE_CONTRACT.freeze_and_validate_archive

ROOT = Path(os.environ.get("ACCELBENCH_ROOT", str(PACKAGE.parents[2]))).resolve()
SOURCE_ROOT = PACKAGE / "environment/vendor/upstream"
OUTPUT_ROOT = ROOT / "workspace/qe_cpu/public-oj"
ARCHIVE_ERRORS = {"archive_missing", "submission_archive_required"}
MEMBER_ERRORS = {
    "archive_member_rejected",
    "submission_archive_rejected",
    "submission_editable_surface_mismatch",
    "submission_member_invalid",
}
SOURCE_ERRORS = {"source_identity_mismatch", "native_surface_validation_failed"}
BUILD_ERRORS = {
    "native_build_artifact_invalid",
    "native_build_support_unavailable",
    "native_build_tool_unavailable",
    "native_overlay_command_failed",
    "source_include_tree_invalid",
}
JUDGE_ERRORS = {
    "bound_json_invalid",
    "bound_json_unavailable",
    "native_overlay_artifact_digest_mismatch",
    "native_overlay_artifact_invalid",
    "native_overlay_pointer_invalid",
    "native_overlay_report_invalid",
    "fixture_invalid",
}


TASK_SLUG = "qe_cpu"
VERIFIER_SCHEMA_VERSION = "accelbench.verifier.v1"
VERIFIER_TASK_SLUG = TASK_SLUG


def _with_verifier_schema(payload: dict[str, Any], metric_source: str = "public_oj") -> dict[str, Any]:
    """Normalize host metrics and suppress participant-controlled scoring fields."""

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
        if claimed_speedup is not None and not math.isclose(claimed_speedup, expected_speedup, rel_tol=1.0e-6, abs_tol=1.0e-9):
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

def _result(**fields: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": "accelbench.public-result.v2",
        "schema_version": "accelbench.verifier.v1",
        "task": TASK_SLUG,
        "metric_source": "public_oj",
        "profile": "public",
        "formal_status": "certification_pending",
        "status": "failed",
        "correct": False,
        "case_count": 0,
        "case_family_count": 0,
        "runtime_seconds": None,
        "submitted_runtime_seconds": None,
        "baseline_seconds": None,
        "baseline_runtime_seconds": None,
        "speedup": None,
        "correctness_reward": 0.0,
        "reward": 0.0,
        "failure_reason": None,
        "error_category": None,
        "hint": None,
        "submission_digest": None,
        "submission_sha256": None,
        "public_note": "Public-safe judge response: restricted details, reference outputs, and verifier logs are not returned.",
    }
    payload.update(fields)
    return _with_verifier_schema(payload)


def _public_category(error: Exception) -> str:
    raw = str(error)
    if raw in ARCHIVE_ERRORS:
        return "archive_missing"
    if raw in MEMBER_ERRORS:
        return "archive_member_rejected"
    if raw in SOURCE_ERRORS:
        return "source_identity_mismatch"
    if raw in BUILD_ERRORS:
        return "native_build_failed"
    if raw in {"native_workload_execution_failed", "native_output_invalid"}:
        return "native_run_failed"
    if raw in JUDGE_ERRORS:
        return "judge_contract_rejected"
    return "public_evaluation_failed"


def _archive_from_directory(directory: Path, destination: Path) -> None:
    """Freeze the one editable Harbor workspace into the archive API."""
    if directory.is_symlink() or not directory.is_dir():
        raise RuntimeError("submission_archive_rejected")
    expected = Path(prepare.EDITABLE_PATH)
    observed: list[Path] = []
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise RuntimeError("submission_archive_rejected")
        if path.is_file():
            relative = path.relative_to(directory)
            if relative.as_posix() != expected.as_posix():
                raise RuntimeError("submission_archive_rejected")
            observed.append(path)
        elif not path.is_dir():
            raise RuntimeError("submission_archive_rejected")
    if len(observed) != 1:
        raise RuntimeError("submission_archive_rejected")
    metadata = observed[0].stat()
    if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= 512 * 1024:
        raise RuntimeError("submission_archive_rejected")
    with tarfile.open(destination, "w:gz") as archive:
        info = tarfile.TarInfo(prepare.EDITABLE_PATH)
        info.size = metadata.st_size
        info.mode = 0o600
        info.mtime = 0
        with observed[0].open("rb") as stream:
            archive.addfile(info, stream)


def _freeze_input(solution: Path, destination: Path) -> tuple[str, Path]:
    if solution.is_dir():
        _archive_from_directory(solution, destination)
        source = destination
    else:
        source = solution
    try:
        return freeze_and_validate_archive(source, destination.with_name("checked.tar"))
    except Exception as error:
        raise RuntimeError("submission_archive_rejected") from error


def evaluate(solution_archive: Path) -> dict[str, Any]:
    try:
        with tempfile.TemporaryDirectory(prefix="accelbench-qe-public-intake-") as temporary:
            frozen_digest, frozen_archive = _freeze_input(solution_archive, Path(temporary) / "submission.tar")
            if surface.validate_source(ROOT, SOURCE_ROOT).get("errors"):
                raise RuntimeError("native_surface_validation_failed")
            _, build = prepare.prepare(
                ROOT,
                source_root=SOURCE_ROOT,
                output_root=OUTPUT_ROOT / "builds",
                submission_archive=frozen_archive,
                pristine_submission=False,
            )
        if build.get("submission_archive_sha256") != frozen_digest:
            raise RuntimeError("archive_member_rejected")
        run_root = build.get("artifacts", {}).get("run_root")
        if not isinstance(run_root, str):
            raise RuntimeError("native_build_artifact_invalid")
        _, report = runner.run(
            ROOT,
            build_report_path=ROOT / run_root / "build-report.json",
            profile="public",
            fixture_path=None,
            output_root=OUTPUT_ROOT / "runs",
        )
        correctness = report.get("correctness")
        runtime = report.get("runtime")
        if not isinstance(correctness, dict) or not isinstance(runtime, dict):
            raise RuntimeError("native_workload_execution_failed")
        correct = correctness.get("all_cases_passed") is True
        case_count = report.get("case_count")
        family_count = report.get("case_family_count")
        seconds = runtime.get("aggregate_seconds")
        if (
            type(case_count) is not int
            or type(family_count) is not int
            or family_count < 1
            or not isinstance(seconds, (int, float))
            or isinstance(seconds, bool)
            or not math.isfinite(float(seconds))
            or seconds < 0
        ):
            raise RuntimeError("native_workload_execution_failed")
        digest = build.get("submission_archive_sha256")
        return _result(
            status="completed" if correct else "failed",
            correct=correct,
            case_count=case_count,
            case_family_count=family_count,
            runtime_seconds=float(seconds),
            submitted_runtime_seconds=float(seconds),
            correctness_reward=1.0 if correct else 0.0,
            failure_reason=None if correct else "correctness_mismatch",
            error_category=None if correct else "correctness_mismatch",
            hint=(
                "native Quantum ESPRESSO ylmr2 cases passed; reward stays zero until formal certification"
                if correct
                else None
            ),
            submission_digest=digest,
            submission_sha256=(digest.removeprefix("sha256:") if isinstance(digest, str) else None),
        )
    except Exception as error:
        category = _public_category(error)
        return _result(status="failed", failure_reason=category, error_category=category)


def _write_result(path: Path, payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solution_archive", nargs="?", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("result_json", nargs="?", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--submission-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--log-dir", type=Path, default=Path(os.environ.get("LOG_DIR", "/logs/verifier")), help=argparse.SUPPRESS)
    parser.add_argument("--json", dest="json_path", type=Path)
    args = parser.parse_args()
    submission = args.submission_dir or args.solution_archive
    if submission is None:
        parser.error("a frozen submission workspace or archive is required")
    result = evaluate(submission)
    args.log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_result(args.log_dir / "metrics.json", result)
    _write_result(args.log_dir / "reward.json", {"reward": 0.0})
    (args.log_dir / "reward.txt").write_text("0.0\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    destination = args.result_json or args.json_path
    if destination is not None:
        _write_result(destination, result)
    return 0 if result.get("correct") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
