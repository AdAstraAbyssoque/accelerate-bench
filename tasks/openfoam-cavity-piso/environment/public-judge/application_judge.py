"""Public OpenFOAM profile executed by the isolated final-validation core."""
from __future__ import annotations

import tempfile
from pathlib import Path

from archive_intake import extract
from eval_core import EvaluationError, evaluate as evaluate_core

PUBLIC = Path("/opt/judge")


def evaluate(archive: Path) -> dict:
    result = {
        "schema": "accelbench.openfoam-cfd-public.v1",
        "correct": False,
        "case_count": 0,
        "failure_reason": "public_evaluation_failed",
        "participant_reported_metrics_trusted": False,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="openfoam-public-") as temporary:
            submission = extract(
                archive,
                Path(temporary) / "submission",
                {"solver", "cases", "legacy"},
            )
            report = evaluate_core(
                submission,
                PUBLIC,
                ["public"],
                PUBLIC / "legacy_public_fixture.json",
            )
            application = report["application_cases"][0]
            result.update(
                correct=True,
                case_count=9,
                application_case_count=1,
                legacy_public_case_count=report["legacy"]["case_count"],
                application_cell_count=application["summary"]["cell_count"],
                application_time_step_count=application["summary"]["time_step_count"],
                build_runtime_seconds=report["build_runtime_seconds"],
                runtime_seconds=report["application_runtime_seconds"],
                baseline_runtime_seconds=report["baseline_runtime_seconds"],
                failure_reason="",
            )
    except Exception as error:
        result["failure_reason"] = (
            str(error) if isinstance(error, EvaluationError) else "public_evaluator_internal_error"
        )
    return result
