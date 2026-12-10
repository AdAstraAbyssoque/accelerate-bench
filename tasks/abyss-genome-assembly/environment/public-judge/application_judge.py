"""Public-only ABySS evaluator built from the final verifier's validation core."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import application_core as core

PUBLIC = Path("/opt/public")


def evaluate(archive: Path) -> dict:
    result = {
        "schema": "accelbench.abyss-public-result.v1",
        "correct": False,
        "case_count": 0,
        "failure_reason": "public_evaluation_failed",
        "participant_reported_metrics_trusted": False,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="abyss-public-") as temporary:
            Path(temporary).chmod(0o711)
            root = Path(temporary) / "candidate"
            root.mkdir()
            core.safe_extract(archive, root)
            required = (
                root / "abyss/ABYSS/abyss.cc",
                root / "abyss/Common/Kmer.cpp",
                root / "abyss/configure.ac",
                root / "build_and_run.sh",
            )
            if any(path.is_symlink() or not path.is_file() for path in required):
                raise core.EvalError("application_source_incomplete")
            if sum(path.is_file() for path in (root / "abyss").rglob("*")) < 300:
                raise core.EvalError("application_source_incomplete")
            for path in root.rglob("*"):
                os.chown(path, core.CAND_UID, core.CAND_UID)
            os.chown(root, core.CAND_UID, core.CAND_UID)
            os.chmod(root / "build_and_run.sh", 0o555)
            code, _, _, build_seconds = core.run(
                [str(root / "build_and_run.sh"), "--build-only"],
                root,
                600,
                core.CAND_UID,
            )
            if code or not (root / "build/ABYSS").is_file() or not (root / "build/abyss-fac").is_file():
                raise core.EvalError("candidate_build_failed")
            core.freeze_tree(root)
            os.chown(root, 0, 0)
            os.chmod(root, 0o711)

            reference = "".join(
                line.strip()
                for line in (PUBLIC / "case/reference.fa").read_text().splitlines()
                if not line.startswith(">")
            )
            case = {"name": "public", "path": PUBLIC / "case", "reference": reference}
            candidate_seconds, candidate = core.run_candidate(
                root, case, Path(temporary) / "candidate-run"
            )
            baseline_seconds, baseline = core.run_reference(
                case, Path(temporary) / "reference-run"
            )
            if not core.compatible(candidate, baseline):
                raise core.EvalError("application_reference_mismatch")

            legacy_area = Path(temporary) / "legacy"
            legacy_area.mkdir()
            os.chown(legacy_area, core.CAND_UID, core.CAND_UID)
            os.chmod(legacy_area, 0o700)
            legacy_output = legacy_area / "result.json"
            code, _, _, legacy_seconds = core.run(
                [
                    sys.executable,
                    "-I",
                    str(PUBLIC / "public-legacy/run_public_legacy.py"),
                    str(root / "abyss"),
                    str(legacy_output),
                ],
                legacy_area,
                900,
                core.CAND_UID,
            )
            if code:
                raise core.EvalError("legacy_public_regression_failed")
            legacy = json.loads(legacy_output.read_text())
            if legacy.get("correct") is not True or legacy.get("case_count") != 8:
                raise core.EvalError("legacy_public_regression_failed")
            result.update(
                correct=True,
                case_count=9,
                application_case_count=1,
                legacy_public_case_count=8,
                build_runtime_seconds=build_seconds,
                runtime_seconds=candidate_seconds,
                baseline_runtime_seconds=baseline_seconds,
                legacy_runtime_seconds=legacy_seconds,
                failure_reason="",
            )
    except Exception as error:
        result["failure_reason"] = (
            str(error) if isinstance(error, core.EvalError) else "public_evaluator_internal_error"
        )
    return result
