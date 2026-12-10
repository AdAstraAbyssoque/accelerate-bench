"""Public-only ThunderSVM application and retained SMO evaluation."""
from __future__ import annotations

import os
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from archive_intake import extract
import application_core as core

PUBLIC = Path("/opt/judge")


def public_legacy(app: Path, work: Path) -> dict:
    runtime = core.load_legacy_runtime(PUBLIC / "legacy/native_runtime.py")
    runtime.subprocess = core.SecureSubprocessAdapter
    _, cases = runtime.load_fixture(PUBLIC / "legacy/public_fixture.json", "public")
    legacy_work = work / f"legacy-{secrets.token_hex(12)}"
    legacy_work.mkdir(mode=0o700)
    os.chown(legacy_work, core.PARTICIPANT_UID, core.PARTICIPANT_GID)
    projection = legacy_work / "submission/src/thundersvm/kernel"
    projection.mkdir(parents=True)
    shutil.copyfile(app / "src/thundersvm/kernel/smo_kernel.cpp", projection / "smo_kernel.cpp")
    core.NATIVE_ANCESTOR_BOUNDARY = legacy_work
    try:
        build = runtime.build_submission(
            legacy_work / "submission",
            vendor_root=PUBLIC / "legacy/vendor",
            work_root=legacy_work / "build",
        )
        result = runtime.run_cases(
            build,
            cases,
            profile="public",
            run_root=legacy_work / "runs",
        )
    finally:
        core.NATIVE_ANCESTOR_BOUNDARY = None
    if (
        result["all_cases_passed"] is not True
        or result["deterministic_replay_passed"] is not True
        or result["correct_case_count"] != 8
    ):
        raise core.VerificationError("legacy_smo_regression_failed")
    core.set_participant_access(legacy_work, False)
    return result


def evaluate(archive: Path) -> dict:
    result = {
        "schema": "accelbench.thundersvm-public-result.v1",
        "correct": False,
        "case_count": 0,
        "failure_reason": "public_evaluation_failed",
        "participant_reported_metrics_trusted": False,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="thundersvm-public-") as temporary:
            Path(temporary).chmod(0o711)
            submission = extract(
                archive,
                Path(temporary) / "submission",
                {
                    "CMakeLists.txt",
                    "include",
                    "src",
                    "build_cpu.sh",
                    "run_workflow.sh",
                    "run_public_workflow.sh",
                },
            )
            source_info = core.validate_source(submission)
            core.validate_libsvm_dataset(PUBLIC / "data/a9a", 32561, 123)
            core.validate_libsvm_dataset(PUBLIC / "data/a9a.t", 16281, 122)
            work = Path(temporary) / "work"
            work.mkdir(mode=0o711)
            source = work / f"source-{secrets.token_hex(12)}"
            core.copy_for_participant(submission, source)
            core.freeze_tree(source, top_mode=0)
            core.set_participant_access(source, True)
            build = source / "build"
            build.mkdir(mode=0o700)
            os.chown(build, core.PARTICIPANT_UID, core.PARTICIPANT_GID)
            started = time.monotonic()
            core.run_unprivileged(
                [
                    "/usr/bin/cmake",
                    "-S",
                    str(source),
                    "-B",
                    str(build),
                    "-DUSE_CUDA=OFF",
                    "-DBUILD_TESTS=OFF",
                    "-DCMAKE_BUILD_TYPE=Release",
                ],
                source,
                300,
            )
            core.run_unprivileged(
                ["/usr/bin/cmake", "--build", str(build), "--parallel", "4"],
                source,
                600,
            )
            build_seconds = time.monotonic() - started
            for binary in ("thundersvm-train", "thundersvm-predict"):
                path = build / "bin" / binary
                if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
                    raise core.VerificationError("application_binary_missing")
            core.freeze_tree(source, top_mode=0)
            source.chmod(0o555)
            profiles = (
                {
                    "name": "adult-linear",
                    "kernel": 0,
                    "train_limit": None,
                    "test_limit": None,
                    "minimum_accuracy": 0.83,
                    "minimum_sv": 1000,
                },
                {
                    "name": "adult-rbf",
                    "kernel": 2,
                    "train_limit": 5000,
                    "test_limit": 3000,
                    "minimum_accuracy": 0.82,
                    "minimum_sv": 500,
                },
            )
            rows = []
            for profile in profiles:
                rows.append(
                    core.workflow(
                        f"case-{secrets.token_hex(12)}",
                        source,
                        PUBLIC / "data/a9a",
                        PUBLIC / "data/a9a.t",
                        work,
                        kernel=profile["kernel"],
                        train_limit=profile["train_limit"],
                        test_limit=profile["test_limit"],
                        minimum_accuracy=profile["minimum_accuracy"],
                        minimum_sv=profile["minimum_sv"],
                    )
                )
            legacy = public_legacy(submission, work)
            runtime_seconds = sum(
                row["train_seconds"] + row["predict_seconds"] + row["replay_seconds"]
                for row in rows
            )
            result.update(
                correct=True,
                case_count=10,
                workflow_count=2,
                workflow_case_count=sum(row["test_samples"] for row in rows),
                legacy_public_case_count=legacy["case_count"],
                legacy_family_count=legacy["case_family_count"],
                deterministic_replay_passed=True,
                source_file_count=source_info["source_file_count"],
                build_runtime_seconds=build_seconds,
                runtime_seconds=runtime_seconds,
                legacy_runtime_seconds=legacy["runtime_seconds"],
                failure_reason="",
            )
    except Exception as error:
        result["failure_reason"] = (
            str(error)
            if isinstance(error, core.VerificationError)
            else "public_evaluator_internal_error"
        )
    return result
