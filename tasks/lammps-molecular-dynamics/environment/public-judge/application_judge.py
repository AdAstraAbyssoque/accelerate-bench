"""Public-only LAMMPS evaluator using the final verifier's artifact checks."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import application_core as core

PUBLIC = Path("/opt/public")


def evaluate(archive: Path) -> dict:
    result = {
        "schema": "accelbench.lammps-public-result.v1",
        "correct": False,
        "case_count": 0,
        "failure_reason": "public_evaluation_failed",
        "participant_reported_metrics_trusted": False,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="lammps-public-") as temporary:
            Path(temporary).chmod(0o711)
            root = Path(temporary) / "candidate"
            root.mkdir()
            core.safe_extract(archive, root)
            required = (
                root / "build_and_run.sh",
                root / "lammps/src/lammps.cpp",
                root / "lammps/src/pair_lj_cut.cpp",
                root / "lammps/src/MAKE/Makefile.serial",
            )
            if any(path.is_symlink() or not path.is_file() for path in required):
                raise core.EvaluationError("application_source_incomplete")
            if sum(path.is_file() for path in (root / "lammps/src").rglob("*")) < 2500:
                raise core.EvaluationError("application_source_incomplete")
            for path in root.rglob("*"):
                os.chown(path, core.CANDIDATE_UID, core.CANDIDATE_UID)
            os.chown(root, core.CANDIDATE_UID, core.CANDIDATE_UID)
            os.chmod(root / "build_and_run.sh", 0o555)
            completed, build_seconds = core.run(
                [str(root / "build_and_run.sh"), "--build-only"],
                cwd=root,
                timeout=900,
                uid=core.CANDIDATE_UID,
            )
            binary = root / "build/lmp_serial"
            if completed.returncode or binary.is_symlink() or not binary.is_file():
                raise core.EvaluationError("candidate_build_failed")
            core.create_and_check_build_cache(root, core.CANDIDATE_UID)
            os.chown(root, 0, 0)
            os.chmod(root, 0o711)

            candidate_seconds = baseline_seconds = 0.0
            application_cases = sorted((PUBLIC / "workloads").glob("*.lmp"))
            for input_path in application_cases:
                name = input_path.stem
                candidate_case, elapsed = core.candidate_workflow_case(
                    root, input_path, Path(temporary) / "candidate" / name
                )
                candidate_seconds += elapsed
                expected_rows, expected_dump, reference_elapsed = core.run_reference(
                    input_path, Path(temporary) / "reference" / name
                )
                baseline_seconds += reference_elapsed
                if (
                    not core.rows_match(core.thermo_rows(candidate_case / "run.log"), expected_rows)
                    or not core.dumps_match(candidate_case / "trajectory.dump", expected_dump)
                    or not core.data_match(
                        candidate_case / "final.data",
                        expected_dump.parent / "final.data",
                    )
                ):
                    raise core.EvaluationError("application_reference_mismatch")
                candidate_restart, _ = core.restart_rows(
                    candidate_case / "checkpoint.restart",
                    Path(temporary) / "candidate-restart" / name,
                )
                reference_restart, _ = core.restart_rows(
                    expected_dump.parent / "checkpoint.restart",
                    Path(temporary) / "reference-restart" / name,
                )
                if not core.rows_match(candidate_restart, reference_restart):
                    raise core.EvaluationError("restart_continuation_mismatch")

            legacy_cases = sorted((PUBLIC / "legacy").glob("*.lmp"))
            for input_path in legacy_cases:
                expected_rows, _, elapsed = core.run_reference(
                    input_path, Path(temporary) / "legacy-reference" / input_path.stem
                )
                baseline_seconds += elapsed
                area = Path(temporary) / "legacy-candidate" / input_path.stem
                area.mkdir(parents=True)
                os.chown(area, core.CANDIDATE_UID, core.CANDIDATE_UID)
                os.chmod(area, 0o700)
                staged = area / "input.lmp"
                staged.write_bytes(input_path.read_bytes())
                os.chown(staged, core.CANDIDATE_UID, core.CANDIDATE_UID)
                os.chmod(staged, 0o444)
                completed, elapsed = core.run(
                    [str(binary), "-log", "none", "-in", str(staged)],
                    cwd=area,
                    timeout=300,
                    uid=core.CANDIDATE_UID,
                )
                candidate_seconds += elapsed
                (area / "run.log").write_text(completed.stdout)
                if completed.returncode or not core.rows_match(
                    core.thermo_rows(area / "run.log"), expected_rows
                ):
                    raise core.EvaluationError("legacy_public_regression_mismatch")
            if len(application_cases) != 2 or len(legacy_cases) != 4:
                raise core.EvaluationError("public_coverage_incomplete")
            result.update(
                correct=True,
                case_count=6,
                application_case_count=2,
                legacy_public_case_count=4,
                build_runtime_seconds=build_seconds,
                runtime_seconds=candidate_seconds,
                baseline_runtime_seconds=baseline_seconds,
                failure_reason="",
            )
    except Exception as error:
        result["failure_reason"] = (
            str(error)
            if isinstance(error, core.EvaluationError)
            else "public_evaluator_internal_error"
        )
    return result
