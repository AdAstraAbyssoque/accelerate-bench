#!/usr/bin/env python3
"""Archive-only public correctness feedback for the active miniVite task."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
PUBLIC_FIXTURE = SCRIPT_DIR.parent / "workspace" / "public_fixture.json"
TASK_SLUG = "minivite_cpu"
VERIFIER_SCHEMA_VERSION = "accelbench.verifier.v1"
PUBLIC_CASE_COUNT = 8
PUBLIC_FAMILIES = frozenset({"local_community_moves", "remote_community_moves"})
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
PUBLIC_NOTE = (
    "Public miniVite correctness is diagnostic only; formal baseline and hidden evidence are unavailable."
)
SAFE_ERRORS = frozenset(
    {
        "archive_missing",
        "archive_too_large",
        "archive_file_count_rejected",
        "archive_member_rejected",
        "archive_format_rejected",
        "archive_changed_during_read",
        "participant_source_rejected",
        "participant_build_failed",
        "trusted_runner_unavailable",
        "native_process_failed",
        "native_output_limit_exceeded",
        "native_output_rejected",
        "case_schema_rejected",
        "correctness_mismatch",
        "public_fixture_unavailable",
        "public_fixture_schema_rejected",
        "public_evaluation_failed",
    }
)


def _module(path: Path, name: str) -> Any:
    """Load one task-local module under a stable private name."""

    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError("public_evaluation_failed")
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


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _result(**fields: Any) -> dict[str, Any]:
    """Return an immutable public envelope whose score fields are host-owned."""

    result: dict[str, Any] = {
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
    result.update(fields)
    correct = result.get("correct") is True
    runtime = result.get("runtime_seconds")
    if runtime is not None and (not _finite(runtime) or float(runtime) <= 0):
        correct = False
        result["correct"] = False
        result["error_category"] = "public_evaluation_failed"
        result["runtime_seconds"] = None
    result["schema"] = "accelbench.public-result.v2"
    result["schema_version"] = VERIFIER_SCHEMA_VERSION
    result["task"] = TASK_SLUG
    result["metric_source"] = "public_oj"
    result["profile"] = "public"
    result["formal_status"] = "certification_pending"
    result["status"] = "completed" if correct else "failed"
    result["admissible"] = bool(result.get("admissible")) and correct
    result["correctness_reward"] = 1.0 if correct else 0.0
    result["baseline_seconds"] = None
    result["baseline_runtime_seconds"] = None
    result["speedup"] = None
    result["reward"] = 0.0
    result["metric_integrity_note"] = "public_runtime_diagnostic" if correct else "correctness_failed"
    result["failure_reason"] = "" if correct else str(result.get("error_category") or "correctness_failed")
    result["error_code"] = None if correct else result["failure_reason"]
    result["submission_sha256"] = result.get("submission_digest")
    return result


def _public_cases() -> list[dict[str, Any]]:
    try:
        metadata = PUBLIC_FIXTURE.lstat()
        if PUBLIC_FIXTURE.is_symlink() or not stat.S_ISREG(metadata.st_mode):
            raise ValueError("public_fixture_unavailable")
        if not 0 < metadata.st_size <= MAX_MANIFEST_BYTES:
            raise ValueError("public_fixture_schema_rejected")
        payload = json.loads(
            PUBLIC_FIXTURE.read_text(encoding="utf-8"),
            object_pairs_hook=_strict_object,
            parse_constant=lambda token: (_ for _ in ()).throw(ValueError(token)),
        )
    except ValueError as error:
        if str(error) in {"public_fixture_unavailable", "public_fixture_schema_rejected"}:
            raise
        raise ValueError("public_fixture_schema_rejected") from error
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("public_fixture_unavailable") from error

    required_top = {
        "case_digest_algorithm", "cases", "competition_material_used", "formal_status",
        "generator", "profile", "schema_version",
    }
    cases = payload.get("cases") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or set(payload) != required_top
        or payload.get("schema_version") != "accelbench.minivite-native-fixture.v1"
        or payload.get("profile") != "public"
        or payload.get("formal_status") != "certification_pending"
        or payload.get("competition_material_used") is not False
        or payload.get("case_digest_algorithm") != "sha256(canonical_case_without_case_id)"
        or payload.get("generator") != "tasks/competition_hpc/minivite_cpu_opt/environment/public_oj/generate_fixture.py"
        or not isinstance(cases, list)
        or len(cases) != PUBLIC_CASE_COUNT
    ):
        raise ValueError("public_fixture_schema_rejected")

    try:
        generator = _module(SCRIPT_DIR / "generate_fixture.py", "accelbench_minivite_public_generator")
    except Exception as error:
        raise ValueError("public_fixture_unavailable") from error
    ids: set[str] = set()
    digests: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("public_fixture_schema_rejected")
        required = {
            "candidate_count", "case_digest", "case_id", "family", "local_count",
            "remote_count", "repetitions", "scenario", "seed", "state_commitment",
        }
        if set(case) != required:
            raise ValueError("public_fixture_schema_rejected")
        case_id = case.get("case_id")
        digest = case.get("case_digest")
        commitment = case.get("state_commitment")
        if (
            not isinstance(case_id, str) or not case_id or case_id in ids
            or case.get("family") not in PUBLIC_FAMILIES
            or case.get("scenario") not in {"balanced", "gain_ties", "singleton_guard", "degree_skew"}
            or any(type(case.get(key)) is not int for key in ("seed", "local_count", "remote_count", "candidate_count", "repetitions"))
            or not 8 <= case["local_count"] <= 4096
            or not 0 <= case["remote_count"] <= 4096
            or not 3 <= case["candidate_count"] <= case["local_count"] + case["remote_count"]
            or not 1 <= case["repetitions"] <= 100_000_000
            or (case["family"] == "local_community_moves" and case["remote_count"] != 0)
            or (case["family"] == "remote_community_moves" and case["remote_count"] < 2)
            or not isinstance(digest, str) or len(digest) != 71 or not digest.startswith("sha256:")
            or any(character not in "0123456789abcdef" for character in digest[7:])
            or not isinstance(commitment, str) or len(commitment) != 71 or not commitment.startswith("sha256:")
            or any(character not in "0123456789abcdef" for character in commitment[7:])
        ):
            raise ValueError("public_fixture_schema_rejected")
        spec = {
            key: case[key]
            for key in (
                "case_id", "family", "seed", "local_count", "remote_count",
                "candidate_count", "repetitions", "scenario",
            )
        }
        try:
            generated = generator.generate_case(spec)
        except Exception as error:
            raise ValueError("public_fixture_schema_rejected") from error
        commitment = f"sha256:{hashlib.sha256(str(generated['state']).encode()).hexdigest()}"
        if generated.get("case_digest") != digest or commitment != case.get("state_commitment"):
            raise ValueError("public_fixture_schema_rejected")
        ids.add(case_id)
        if digest in digests:
            raise ValueError("public_fixture_schema_rejected")
        digests.add(digest)
    if {case["family"] for case in cases} != PUBLIC_FAMILIES:
        raise ValueError("public_fixture_schema_rejected")
    return cases


def submit_public(solution_archive: Path | str) -> dict[str, Any]:
    """Evaluate one frozen archive on the fixed public fixture."""

    try:
        archive_contract = _module(SCRIPT_DIR / "archive_contract.py", "accelbench_minivite_archive_contract")
        runtime = _module(SCRIPT_DIR / "native_runtime.py", "accelbench_minivite_native_runtime")
        with tempfile.TemporaryDirectory(prefix="minivite-public-") as temporary:
            root = Path(temporary)
            source, archive_digest = archive_contract.extract_submission(Path(solution_archive), root / "submission")
            report = runtime.evaluate(source, _public_cases(), root, timeout_per_case=30.0)
        correct = report.get("all_cases_passed") is True
        return _result(
            admissible=True,
            correct=correct,
            case_count=report["case_count"],
            unique_case_count=report["case_count"],
            case_family_count=report["case_family_count"],
            correct_case_count=report["correct_case_count"],
            deterministic_replay_passed=report["deterministic_replay_passed"],
            runtime_seconds=report["aggregate_kernel_seconds"],
            submission_digest=archive_digest,
            error_category=None if correct else "correctness_mismatch",
            hint="native miniVite public cases passed; reward stays zero until formal certification" if correct else None,
            diagnostics={
                "case_replay_count": report["case_count"] * 2,
                "case_family_count": report["case_family_count"],
                "all_cases_passed": report["all_cases_passed"],
            },
        )
    except Exception as error:
        observed = getattr(error, "category", str(error))
        category = observed if observed in SAFE_ERRORS else "public_evaluation_failed"
        return _result(error_category=category)


evaluate = submit_public


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("solution_archive", type=Path)
    parser.add_argument("result_json", nargs="?", type=Path)
    parser.add_argument("--json", dest="json_path", type=Path)
    args = parser.parse_args()
    result = submit_public(args.solution_archive)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    print(encoded)
    destination = args.result_json or args.json_path
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(encoded + "\n", encoding="utf-8")
    return 0 if result["correct"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
