"""Public-only QuEST build, legacy fingerprint, and full-state evaluation."""
from __future__ import annotations

import json
import secrets
import tempfile
from pathlib import Path

from archive_intake import extract
import application_core as core

PUBLIC = Path("/opt/judge")


def evaluate(archive: Path) -> dict:
    result = {
        "schema": "accelbench.quest-public-result.v1",
        "correct": False,
        "case_count": 0,
        "failure_reason": "public_evaluation_failed",
        "participant_reported_metrics_trusted": False,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="quest-public-") as temporary:
            # ``TemporaryDirectory`` is 0700 by default.  NativeProcess drops
            # to UID 65534 before invoking cmake/g++, so the private ancestor
            # must be traversable even though the candidate work directories
            # themselves remain owner-controlled.  Without this, the child
            # sees its source as missing and the old broad exception wrapper
            # reports the misleading ``application_resource_rejected``.
            Path(temporary).chmod(0o711)
            submission = extract(
                archive,
                Path(temporary) / "submission",
                {"quest", "build_cpu.sh", "run_public_workflow.sh", "quest_workflow.cpp"},
            )
            source_info = core.validate_source(submission)
            work = Path(temporary) / "work"
            work.mkdir(mode=0o711)
            build = core.build(
                submission / "quest",
                work / f"build-{secrets.token_hex(12)}",
                PUBLIC,
            )
            reference = core.load_reference(PUBLIC / "reference.py")
            cases = json.loads((PUBLIC / "public_fixture.json").read_text())["cases"]
            runtime_seconds = 0.0
            for index, case in enumerate(cases):
                elapsed, raw = core.execute(
                    build,
                    case,
                    "legacy",
                    work / f"legacy-{index}-{secrets.token_hex(8)}",
                )
                runtime_seconds += elapsed
                count = 1 << (
                    case["qubits"]
                    if case["family"] == "state_vector_circuits"
                    else 2 * case["qubits"]
                )
                digest, _ = core.parse_legacy(raw, count, elapsed)
                if digest != reference.expected_fingerprint(case):
                    raise core.VerificationError("legacy_regression_failed")
                elapsed, raw = core.execute(
                    build,
                    case,
                    "full",
                    work / f"full-{index}-{secrets.token_hex(8)}",
                )
                runtime_seconds += elapsed
                parsed = core.parse_full(raw, case)
                core.validate_full(parsed, case, core.expected(case, reference))
            if len(cases) != 8:
                raise core.VerificationError("public_coverage_incomplete")
            result.update(
                correct=True,
                case_count=8,
                legacy_public_case_count=8,
                full_state_case_count=8,
                source_file_count=source_info["source_files"],
                build_runtime_seconds=build["build_seconds"],
                runtime_seconds=runtime_seconds,
                failure_reason="",
            )
    except Exception as error:
        result["failure_reason"] = (
            str(error)
            if isinstance(error, core.VerificationError)
            else "public_evaluator_internal_error"
        )
    return result
