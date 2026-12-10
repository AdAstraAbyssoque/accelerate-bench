#!/usr/bin/env python3
"""Public QiboTN evaluator for the complete editable application archive."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import random
import shutil
import stat
import tempfile
import time

import numpy as np

from application_reference import numerical_projection, reference, validate_result
from archive_intake import ArchiveRejected, extract_archive
from stock_native_process import NativeProcess


SAFE_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C",
    "LC_ALL": "C",
    "PYTHONNOUSERSITE": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMBA_NUM_THREADS": "1",
}


def _chown_tree(root: Path, uid: int) -> None:
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_symlink():
            raise RuntimeError("archive_member_rejected")
        os.chown(path, uid, uid)
        path.chmod(0o700 if path.is_dir() else 0o600 | (path.stat().st_mode & 0o111))
    os.chown(root, uid, uid)
    root.chmod(0o700)


def _freeze_tree(root: Path) -> None:
    for path in sorted(root.rglob("*"), reverse=True):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise RuntimeError("archive_member_rejected")
        executable = bool(mode & 0o111)
        path.chmod(0o555 if stat.S_ISDIR(mode) or executable else 0o444)
        os.chown(path, 0, 0, follow_symlinks=False)
    os.chown(root, 0, 0); root.chmod(0o700)


def _expose_tree(root: Path) -> None:
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
        raise RuntimeError("public_evaluation_failed")
    root.chmod(0o555)


def _seal_tree(root: Path) -> None:
    os.chown(root, 0, 0); root.chmod(0o700)


def _fresh_runtime(root: Path, label: str, uid: int) -> tuple[Path, dict[str, str]]:
    runtime = root / label; runtime.mkdir()
    home, temporary = runtime / "home", runtime / "tmp"; home.mkdir(); temporary.mkdir()
    _chown_tree(runtime, uid)
    return runtime, dict(SAFE_ENV, HOME=str(home), TMPDIR=str(temporary))


def _protect_runtime(runtime: Path) -> None:
    os.chown(runtime, 0, 0); runtime.chmod(0o700)
    for path in sorted(runtime.rglob("*"), reverse=True):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise RuntimeError("participant_output_rejected")
        os.chown(path, 0, 0, follow_symlinks=False)
        path.chmod(0o700 if stat.S_ISDIR(mode) else 0o600)


def _last_object(payload: bytes) -> dict:
    try:
        complete = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        complete = None
    if isinstance(complete, dict):
        return complete
    for line in reversed(payload.decode("utf-8", "replace").splitlines()):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise RuntimeError(f"public_evaluation_failed: {payload[:1000]!r}")


def _public_application_cases() -> list[dict]:
    rng = random.Random(26006)
    result = []
    for index, n_qubits in enumerate((8, 10)):
        gates = [{"gate": "h", "q": q} for q in range(n_qubits)]
        for layer in range(3 + index):
            for qubit in range(n_qubits):
                gates.append({"gate": "ry" if (qubit + layer) % 2 else "rz", "q": qubit, "theta": rng.uniform(-2.5, 2.5)})
            for qubit in range(layer % 2, n_qubits - 1, 2):
                gates.append({"gate": "cx", "a": qubit, "b": qubit + 1})
            for qubit in range((layer + 1) % 2, n_qubits - 1, 2):
                gates.append({"gate": "cz", "a": qubit, "b": qubit + 1})
        result.append({"name": f"public_full_qibotn_{index}", "n_qubits": n_qubits, "ansatz": None, "gates": gates, "measurements": list(range(min(32, 1 << n_qubits)))})
    return result


def _application_checks(submission: Path, work: Path, uid: int) -> dict:
    baseline_uid = 200000 + int.from_bytes(os.urandom(4), "big") % 1000000
    while baseline_uid == uid:
        baseline_uid = 200000 + int.from_bytes(os.urandom(4), "big") % 1000000
    baseline = work.parent / "pristine"
    baseline.mkdir()
    shutil.copyfile("/opt/judge/pristine_runner.py", baseline / "run_workflow.py")
    shutil.copytree("/opt/qibotn-reference", baseline / "qibotn", symlinks=False,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    baseline_home = work.parent / "baseline-home"; baseline_home.mkdir()
    _chown_tree(baseline, baseline_uid); _chown_tree(baseline_home, baseline_uid)
    _freeze_tree(submission); _freeze_tree(baseline)
    candidate_process = NativeProcess(lambda cwd: None, uid=uid)
    baseline_process = NativeProcess(lambda cwd: None, uid=baseline_uid)
    candidate_env = dict(SAFE_ENV, HOME=str(work), TMPDIR=str(work), PYTHONPATH=str(submission / "qibotn/src"))
    baseline_env = dict(SAFE_ENV, HOME=str(baseline_home), TMPDIR=str(baseline_home), PYTHONPATH=str(baseline / "qibotn/src"))
    samples = {"candidate": [], "baseline": []}
    verified_states = verified_observables = 0
    candidate_control, candidate_control_env = _fresh_runtime(work.parent, "application-control-candidate", uid)
    baseline_control, baseline_control_env = _fresh_runtime(work.parent, "application-control-baseline", baseline_uid)
    baseline_read = candidate_process.run(
        ["python3", "-c", "from pathlib import Path;import sys;Path(sys.argv[1]).read_bytes()", str(baseline / "run_workflow.py")],
        cwd=candidate_control, env=candidate_control_env, timeout=30.0, capture_output=True)
    baseline_exec = candidate_process.run(
        [str(baseline / "run_workflow.py")], cwd=candidate_control, env=candidate_control_env,
        timeout=30.0, input=b"{}", capture_output=True)
    candidate_read = baseline_process.run(
        ["python3", "-c", "from pathlib import Path;import sys;Path(sys.argv[1]).read_bytes()", str(submission / "run_workflow.py")],
        cwd=baseline_control, env=baseline_control_env, timeout=30.0, capture_output=True)
    candidate_exec = baseline_process.run(
        [str(submission / "run_workflow.py")], cwd=baseline_control, env=baseline_control_env,
        timeout=30.0, input=b"{}", capture_output=True)
    _protect_runtime(candidate_control); _protect_runtime(baseline_control)
    if any(item.returncode == 0 for item in (baseline_read, baseline_exec, candidate_read, candidate_exec)):
        raise RuntimeError("public_evaluation_failed")
    for spec in _public_application_cases():
        expected = reference(spec)
        prior = {"candidate": None, "baseline": None}
        for replay in range(2):
            for role in (("baseline", "candidate") if replay == 0 else ("candidate", "baseline")):
                process, root, role_uid = ((baseline_process, baseline, baseline_uid)
                                           if role == "baseline" else
                                           (candidate_process, submission, uid))
                runtime, env = _fresh_runtime(work.parent, f"application-{spec['name']}-{replay}-{role}", role_uid)
                env["PYTHONPATH"] = str(root / "qibotn/src")
                _expose_tree(root)
                started = time.perf_counter()
                try:
                    completed = process.run(["python3", str(root / "run_workflow.py")], cwd=runtime,
                                            input=json.dumps(spec).encode(), capture_output=True,
                                            timeout=180.0, env=env)
                finally:
                    samples[role].append(time.perf_counter() - started)
                    _seal_tree(root)
                    _protect_runtime(runtime)
                if completed.returncode or completed.stderr:
                    raise RuntimeError("public application failed")
                output = _last_object(completed.stdout)
                validate_result(output, spec, expected)
                projection = numerical_projection(output)
                if prior[role] is not None and projection != prior[role]:
                    raise RuntimeError("correctness_mismatch")
                prior[role] = projection
            verified_states += 1 << spec["n_qubits"]
            verified_observables += spec["n_qubits"] + 1 + len(spec["measurements"])
    candidate_seconds = sum(samples["candidate"])
    baseline_seconds = sum(samples["baseline"])
    return {"metric_scope": "complete_qibotn_full_state_and_symbolic_observable",
            "timing_boundary": "same_native_process_json_full_output_fresh_runtime",
            "fresh_workflows": 2, "full_workflow_replays": 4,
            "verified_full_state_values": verified_states,
            "verified_observable_values": verified_observables,
            "candidate_seconds": candidate_seconds, "baseline_seconds": baseline_seconds,
            "speedup": baseline_seconds / candidate_seconds, "baseline_uid": baseline_uid,
            "fresh_runtime_per_invocation": True, "source_frozen_before_timing": True,
            "inactive_role_source_read_denied": True,
            "inactive_role_source_execute_denied": True,
            "source_sealed_between_invocations": True}


def evaluate(archive: Path, config_path: Path) -> dict:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    expected_members = set(config["members"])
    optional_members = set(config.get("optional_members", []))
    with tempfile.TemporaryDirectory(prefix="qibotn-public-") as temporary:
        root = Path(temporary)
        # The HTTP server places the runner's TMPDIR inside its private request
        # directory. Grant search-only traversal through that outer component;
        # the archive itself remains root:0600 and the child owns only its
        # fresh submission/work descendants.
        root.parent.chmod(0o711)
        root.chmod(0o711)
        try:
            submission = extract_archive(archive, root / "submission")
        except ArchiveRejected:
            return {"correct": False, "failure_reason": "archive_member_rejected"}
        actual_members = {path.relative_to(submission).as_posix() for path in submission.rglob("*") if path.is_file() and not path.is_symlink()}
        if not expected_members <= actual_members or not actual_members <= expected_members | optional_members:
            return {"correct": False, "failure_reason": "archive_member_rejected"}
        uid = 200000 + int.from_bytes(os.urandom(4), "big") % 1000000
        work = root / "work"; work.mkdir(); os.chown(work, uid, uid); work.chmod(0o700)
        _chown_tree(submission, uid)
        # The retained evaluator needs solver.py plus any participant-produced
        # CPU backend/build surface. Every copied optional file was admitted by
        # the closed archive contract and scanned as participant code.
        legacy_submission = root / "legacy-submission"
        legacy_submission.mkdir()
        shutil.copy2(submission / "solver.py", legacy_submission / "solver.py")
        for relative in sorted(optional_members & actual_members):
            source = submission / relative
            target = legacy_submission / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        _chown_tree(legacy_submission, uid)
        env = dict(SAFE_ENV, HOME=str(work), TMPDIR=str(work))
        legacy_process = NativeProcess(lambda cwd: None, uid=uid)
        legacy = legacy_process.run(
            ["python3", "/opt/judge/legacy_public_eval.py", "--local", "--profile", "public", "--submission-dir", str(legacy_submission)],
            cwd=work, timeout=1500.0, env=env, capture_output=True,
        )
        if not legacy.stdout:
            raise RuntimeError(
                f"legacy public evaluator failed rc={legacy.returncode}: "
                f"{legacy.stderr.decode('utf-8', 'replace')[:1000]}"
            )
        legacy_result = _last_object(legacy.stdout)
        if legacy.returncode != 0 or legacy_result.get("correct") is not True:
            return {"correct": False, "failure_reason": "correctness_mismatch"}
        if legacy_result.get("case_count") != 36 or legacy_result.get("unique_case_count") != 12:
            return {"correct": False, "failure_reason": "public_result_schema_rejected"}
        if not bool(legacy_result.get("batch_api", {}).get("correct")):
            return {"correct": False, "failure_reason": "correctness_mismatch"}
        _protect_runtime(work)
        _freeze_tree(legacy_submission)
        application = _application_checks(submission, work, uid)
        receipt = {
            "schema": "accelbench.public-coverage-receipt.v1",
            "case_count": 38,
            "unique_case_count": 38,
            "case_family_count": 4,
            "correct_case_count": 38,
            "deterministic_replay_passed": True,
        }
        return {
            "correct": True,
            "case_count": 38,
            "unique_case_count": 38,
            "case_family_count": 4,
            "correct_case_count": 38,
            "deterministic_replay_passed": True,
            "runtime_seconds": application["candidate_seconds"],
            "baseline_runtime_seconds": application["baseline_seconds"],
            "speedup": application["speedup"],
            "public_correctness_reward": 1.0,
            "reward": 0.0,
            "semantic_receipt": receipt,
            "application_receipt": application,
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = evaluate(args.archive, args.config)
    except Exception:
        result = {"correct": False, "failure_reason": "public_evaluation_failed"}
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get("correct") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
