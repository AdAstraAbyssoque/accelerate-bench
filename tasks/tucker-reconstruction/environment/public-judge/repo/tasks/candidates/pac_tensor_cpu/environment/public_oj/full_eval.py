#!/usr/bin/env python3
"""Public full-workflow evaluator for the application-derived TAPP task.

The six historical PAC contraction cases keep their exact inputs and repetition
counts.  Two additional host-created three-dimensional tensors exercise the
complete Tucker decomposition, three-stage TAPP reconstruction, and full-tensor
comparison.  Candidate code runs only in fresh subprocesses with a minimal
environment and no-new-privileges.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import math
import os
import random
import resource
import shutil
import signal
import stat
import subprocess
import sys
import time
import tempfile
import statistics
from pathlib import Path
from typing import Any

import numpy as np
from stock_native_process import NativeProcess


def _child_setup(uid: int) -> None:
    os.setgroups([])
    os.setgid(uid)
    os.setuid(uid)
    resource.setrlimit(resource.RLIMIT_CPU, (600, 601))
    resource.setrlimit(resource.RLIMIT_FSIZE, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024 * 1024, 1536 * 1024 * 1024))
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")


def _environment(submission_dir: Path, log_dir: Path) -> dict[str, str]:
    home = log_dir / "home"
    temporary = log_dir / "tmp"
    home.mkdir(mode=0o700, exist_ok=True)
    temporary.mkdir(mode=0o700, exist_ok=True)
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(Path(np.__file__).resolve().parents[1]),
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "PAC_TENSOR_SUBMISSION": str(submission_dir),
    }


def _freeze_tree(root: Path) -> None:
    for path in sorted(root.rglob("*"), reverse=True):
        mode = path.lstat().st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise RuntimeError("native_build_failed")
        executable = bool(mode & 0o111)
        path.chmod(0o555 if path.is_dir() or executable else 0o444)
        os.chown(path, 0, 0)
    root.chmod(0o700); os.chown(root, 0, 0)


def _fresh_runtime(root: Path, label: str, uid: int) -> tuple[Path, Path, Path]:
    runtime = root / label; runtime.mkdir()
    home, temporary = runtime / "home", runtime / "tmp"; home.mkdir(); temporary.mkdir()
    for path in sorted(runtime.rglob("*"), reverse=True):
        path.chmod(0o700 if path.is_dir() else 0o600); os.chown(path, uid, uid)
    runtime.chmod(0o700); os.chown(runtime, uid, uid)
    return runtime, home, temporary


def _protect_runtime(runtime: Path) -> None:
    # Seal the trusted parent without following participant-created symlinks.
    runtime.chmod(0o700); os.chown(runtime, 0, 0)


def _run(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    payload: dict[str, Any] | None = None,
    expect_json: bool = True,
    uid: int,
) -> dict[str, Any]:
    encoded = None if payload is None else (json.dumps(payload, separators=(",", ":")) + "\n").encode()
    completed = NativeProcess(lambda path: None, uid=uid).run(
        command, cwd=cwd, env=env, timeout=timeout, input=encoded,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise RuntimeError("candidate_process_failed")
    if not expect_json:
        return {}
    try:
        result = json.loads(completed.stdout)
    except (TypeError, UnicodeError, json.JSONDecodeError) as error:
        raise RuntimeError("candidate_output_rejected") from error
    if not isinstance(result, dict):
        raise RuntimeError("candidate_output_rejected")
    return result


def _legacy_expected(case: dict[str, Any]) -> dict[str, Any]:
    left = np.asarray(case["left"], dtype=np.float64)
    right = np.asarray(case["right"], dtype=np.float64)
    bias = np.asarray(case["bias"], dtype=np.float64)
    result = float(case["alpha"]) * (left @ right) + float(case["beta"]) * bias
    return {
        "result": result,
        "frobenius_l2": float(np.linalg.norm(result.ravel())),
        "repetitions": int(case["repetitions"]),
    }


def _legacy_close(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    if set(actual) != {"result", "frobenius_l2", "repetitions", "checksum"}:
        return False
    try:
        result = np.asarray(actual["result"], dtype=np.float64)
        norm = float(actual["frobenius_l2"])
        repetitions = actual["repetitions"]
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    canonical = json.dumps(actual["result"], sort_keys=True, separators=(",", ":")).encode("utf-8")
    return bool(
        result.shape == expected["result"].shape
        and np.isfinite(result).all()
        and math.isfinite(norm)
        and np.allclose(result, expected["result"], rtol=1e-12, atol=1e-12)
        and math.isclose(norm, expected["frobenius_l2"], rel_tol=1e-12, abs_tol=1e-12)
        and type(repetitions) is int
        and repetitions == expected["repetitions"]
        and actual.get("checksum") == f"sha256:{hashlib.sha256(canonical).hexdigest()}"
    )


def _mode_product(tensor: np.ndarray, matrix: np.ndarray, mode: int) -> np.ndarray:
    return np.ascontiguousarray(
        np.moveaxis(np.tensordot(matrix, tensor, axes=(1, mode)), 0, mode),
        dtype=np.float64,
    )


def _tucker_reference(image: np.ndarray, ranks: list[int], repetitions: int) -> tuple[np.ndarray, list[np.ndarray], np.ndarray, list[list[np.ndarray]]]:
    rounds: list[list[np.ndarray]] = []
    core = reconstructed = None
    factors: list[np.ndarray] = []
    for _ in range(repetitions):
        factors = []
        for mode, rank in enumerate(ranks):
            unfolding = np.moveaxis(image, mode, 0).reshape(image.shape[mode], -1)
            left, _, _ = np.linalg.svd(unfolding, full_matrices=False)
            factors.append(np.ascontiguousarray(left[:, :rank], dtype=np.float64))
        core = np.ascontiguousarray(image, dtype=np.float64)
        for mode, factor in enumerate(factors):
            core = _mode_product(core, factor.T, mode)
        reconstructed = core
        stages = []
        for mode, factor in enumerate(factors):
            reconstructed = _mode_product(reconstructed, factor, mode)
            stages.append(reconstructed)
        rounds.append(stages)
    assert core is not None and reconstructed is not None
    return core, factors, reconstructed, rounds


def _workflow_cases() -> list[dict[str, Any]]:
    # The random offset makes each request a fresh public state while both
    # deterministic replays within that request receive the same tensor.
    rng = np.random.default_rng(int.from_bytes(os.urandom(8), "big"))
    cases: list[dict[str, Any]] = []
    for case_id, height, width, ranks, repetitions, family in (
        ("tucker-analytic", 64, 80, [22, 26, 3], 3, "tucker_analytic_rgb"),
        ("tucker-noisy", 72, 60, [24, 20, 3], 3, "tucker_noisy_rgb"),
    ):
        y, x = np.mgrid[:height, :width]
        phase = rng.uniform(-0.8, 0.8, size=3)
        image = np.stack(
            (
                np.sin(x / (3.2 + phase[0])) + y / (2.0 * height),
                np.cos(y / (2.9 + phase[1])) + x / (3.0 * width),
                np.sin((x + y) / (4.4 + phase[2])),
            ),
            axis=2,
        )
        if family == "tucker_noisy_rgb":
            image += rng.normal(0.0, 0.012, size=image.shape)
        cases.append(
            {
                "case_id": case_id,
                "family": family,
                "image": np.ascontiguousarray(image, dtype=np.float64),
                "ranks": ranks,
                "repetitions": repetitions,
            }
        )
    return cases


def _workflow_close(actual: dict[str, Any], case: dict[str, Any], reference: tuple[np.ndarray, list[np.ndarray], np.ndarray, list[list[np.ndarray]]]) -> bool:
    image = case["image"]
    core, factors, expected, expected_rounds = reference
    try:
        reconstructed = np.asarray(actual["reconstructed"], dtype=np.float64)
        relative_error = float(actual["relative_error"])
        rounds = actual["rounds"]
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    compressed = int(core.size + sum(factor.size for factor in factors))
    expected_error = float(
        np.linalg.norm((expected - image).ravel())
        / max(float(np.linalg.norm(image.ravel())), np.finfo(np.float64).tiny)
    )
    metadata = {
        "shape": list(image.shape),
        "core_shape": list(core.shape),
        "factor_shapes": [list(factor.shape) for factor in factors],
        "input_values": int(image.size),
        "compressed_values": compressed,
        "repetitions": case["repetitions"],
        "contraction_stages": 3 * case["repetitions"],
        "finite": True,
    }
    stages_ok = isinstance(rounds, list) and len(rounds) == case["repetitions"]
    if stages_ok:
        for round_index, item in enumerate(rounds):
            if not isinstance(item, dict) or set(item) != {"stages"} or not isinstance(item["stages"], list) or len(item["stages"]) != image.ndim:
                stages_ok = False
                break
            for stage_index, raw_stage in enumerate(item["stages"]):
                try:
                    stage = np.asarray(raw_stage, dtype=np.float64)
                except (TypeError, ValueError, OverflowError):
                    stages_ok = False
                    break
                wanted = expected_rounds[round_index][stage_index]
                if stage.shape != wanted.shape or not np.isfinite(stage).all() or not np.allclose(stage, wanted, rtol=1e-10, atol=1e-10):
                    stages_ok = False
                    break
    return bool(
        stages_ok
        and
        reconstructed.shape == expected.shape
        and np.isfinite(reconstructed).all()
        and np.allclose(reconstructed, expected, rtol=1e-10, atol=1e-10)
        and math.isclose(relative_error, expected_error, rel_tol=1e-10, abs_tol=1e-10)
        and all(actual.get(key) == value for key, value in metadata.items())
    )


def evaluate_archive(submission_dir: Path, log_dir: Path) -> dict[str, Any]:
    if os.geteuid() != 0:
        return {"correct": False, "failure_reason": "sandbox_unavailable"}
    source_submission = Path(submission_dir).resolve()
    log_dir = Path(log_dir).resolve()
    log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    uid = random.SystemRandom().randrange(200000, 1200000)
    baseline_uid = random.SystemRandom().randrange(200000, 1200000)
    while baseline_uid == uid:
        baseline_uid = random.SystemRandom().randrange(200000, 1200000)
    sandbox_owner = tempfile.TemporaryDirectory(prefix="pac-tensor-public-uid-", dir="/tmp")
    sandbox = Path(sandbox_owner.name)
    submission_dir = sandbox / "candidate"
    home = sandbox / "home"
    temporary = sandbox / "tmp"
    shutil.copytree(source_submission, submission_dir, symlinks=False)
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    for path in sorted(sandbox.rglob("*"), reverse=True):
        path.chmod(0o700 if path.is_dir() else 0o600)
        os.chown(path, uid, uid)
    sandbox.chmod(0o711)
    os.chown(sandbox, 0, 0)
    pristine = sandbox / "pristine"
    shutil.copytree(Path(__file__).with_name("reference_application"), pristine, symlinks=False, ignore=shutil.ignore_patterns(".build", "__pycache__", "*.pyc"))
    baseline_home, baseline_temporary = sandbox / "baseline-home", sandbox / "baseline-tmp"
    baseline_home.mkdir(mode=0o700); baseline_temporary.mkdir(mode=0o700)
    for path in sorted((pristine, baseline_home, baseline_temporary), key=lambda value: len(value.parts), reverse=True):
        for child in sorted(path.rglob("*"), reverse=True):
            child.chmod(0o700 if child.is_dir() or child.name in {"build.sh", "run_workflow.py"} else 0o600); os.chown(child, baseline_uid, baseline_uid)
        path.chmod(0o700); os.chown(path, baseline_uid, baseline_uid)
    env = _environment(submission_dir, log_dir)
    env["HOME"] = str(home)
    env["TMPDIR"] = str(temporary)
    baseline_env = _environment(pristine, log_dir)
    baseline_env["HOME"] = str(baseline_home)
    baseline_env["TMPDIR"] = str(baseline_temporary)
    fixture_path = Path(__file__).resolve().parents[1] / "workspace" / "public_fixture.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    cases = fixture.get("cases")
    if not isinstance(cases, list) or len(cases) != 6:
        return {"correct": False, "failure_reason": "public_fixture_unavailable"}

    started = time.monotonic()
    try:
        identity = _run(
            [sys.executable, "-c", "import json,os; print(json.dumps({'uid':os.geteuid()}))"],
            cwd=submission_dir,
            env=env,
            timeout=30,
            uid=uid,
        )
        if identity.get("uid") != uid:
            raise RuntimeError("sandbox_unavailable")
        try:
            _run(["bash", "build.sh"], cwd=submission_dir, env=env, timeout=600, expect_json=False, uid=uid)
            _run(["bash", "build.sh"], cwd=pristine, env=baseline_env, timeout=600, expect_json=False, uid=baseline_uid)
        except RuntimeError as error:
            raise RuntimeError("native_build_failed") from error
        _freeze_tree(submission_dir); _freeze_tree(pristine)
        denial_runtime, denial_home, denial_tmp = _fresh_runtime(sandbox, "baseline-denial-control", uid)
        denial_env = dict(env, HOME=str(denial_home), TMPDIR=str(denial_tmp))
        denied = []
        for command in (
            [sys.executable, "-c", "from pathlib import Path;import sys;Path(sys.argv[1]).read_bytes()", str(pristine / "run_workflow.py")],
            [str(pristine / "run_workflow.py")],
        ):
            try:
                _run(command, cwd=denial_runtime, env=denial_env, timeout=30,
                     payload={} if command[0] != sys.executable else None,
                     expect_json=False, uid=uid)
            except RuntimeError:
                denied.append(True)
            else:
                denied.append(False)
        _protect_runtime(denial_runtime)
        if denied != [True, True]:
            raise RuntimeError("baseline_material_exposed")

        correct = 0
        for case_index, case in enumerate(cases):
            expected = _legacy_expected(case)
            observations = []
            for replay in range(2):
                runtime, run_home, run_tmp = _fresh_runtime(sandbox, f"legacy-{case_index}-{replay}", uid)
                legacy_env = dict(env, HOME=str(run_home), TMPDIR=str(run_tmp),
                                  PYTHONPATH=str(submission_dir) + os.pathsep + str(Path(np.__file__).resolve().parents[1]))
                try:
                    submission_dir.chmod(0o555)
                    observation = _run(
                    [sys.executable, "-c", "import json,sys; from solver import solve_case; print(json.dumps(solve_case(json.load(sys.stdin)),separators=(',',':')))"],
                    cwd=runtime,
                    env=legacy_env,
                    timeout=30,
                    payload=case,
                    uid=uid,
                    )
                finally:
                    submission_dir.chmod(0o700)
                    _protect_runtime(runtime)
                observations.append(observation)
            if not all(_legacy_close(value, expected) for value in observations) or observations[0] != observations[1]:
                raise RuntimeError("correctness_mismatch")
            correct += 1

        application_samples = {"candidate": [], "baseline": []}
        application_cases = []
        verified_stages = 0
        verified_stage_values = 0
        for case in _workflow_cases():
            request = {
                "image": case["image"].tolist(),
                "ranks": case["ranks"],
                "repetitions": case["repetitions"],
            }
            observations = []
            case_samples = {"candidate": [], "baseline": []}
            for replay in range(2):
                pair = {}
                for role in (("baseline", "candidate") if replay == 0 else ("candidate", "baseline")):
                    source, role_uid = (pristine, baseline_uid) if role == "baseline" else (submission_dir, uid)
                    runtime, run_home, run_tmp = _fresh_runtime(sandbox, f"runtime-{case['case_id']}-{replay}-{role}", role_uid)
                    role_env = dict(SAFE_ENV if 'SAFE_ENV' in globals() else env,
                                    HOME=str(run_home), TMPDIR=str(run_tmp),
                                    PYTHONPATH=str(Path(np.__file__).resolve().parents[1]),
                                    PAC_TENSOR_SUBMISSION=str(source))
                    source.chmod(0o555)
                    sample_started = time.monotonic()
                    try:
                        pair[role] = _run(
                            [sys.executable, str(source / "run_workflow.py")], cwd=runtime,
                            env=role_env, timeout=240, payload=request, uid=role_uid,
                        )
                    finally:
                        seconds = time.monotonic() - sample_started
                        source.chmod(0o700)
                        _protect_runtime(runtime)
                    case_samples[role].append(seconds)
                semantic_reference = _tucker_reference(case["image"], case["ranks"], case["repetitions"])
                if not _workflow_close(pair["candidate"], case, semantic_reference) or not _workflow_close(pair["baseline"], case, semantic_reference):
                    raise RuntimeError("correctness_mismatch")
                observations.append(pair["candidate"])
            first = np.asarray(observations[0]["reconstructed"], dtype=np.float64)
            second = np.asarray(observations[1]["reconstructed"], dtype=np.float64)
            if first.shape != second.shape or not np.array_equal(first, second) or observations[0] != observations[1]:
                raise RuntimeError("deterministic_replay_mismatch")
            for role in application_samples:
                application_samples[role].append(float(statistics.median(case_samples[role])))
            for item in observations:
                for round_item in item["rounds"]:
                    verified_stages += len(round_item["stages"])
                    verified_stage_values += sum(np.asarray(stage).size for stage in round_item["stages"])
            application_cases.append({"case_id": case["case_id"], "samples": case_samples, "full_replays": 2, "rounds_per_replay": case["repetitions"]})
            correct += 1
    except subprocess.TimeoutExpired:
        return {"correct": False, "failure_reason": "public_evaluation_timeout"}
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        reason = str(error)
        allowed = {
            "candidate_output_rejected",
            "candidate_process_failed",
            "correctness_mismatch",
            "deterministic_replay_mismatch",
            "native_build_failed",
        }
        return {"correct": False, "failure_reason": reason if reason in allowed else "public_evaluation_failed"}

    receipt = {
        "schema": "accelbench.public-coverage-receipt.v1",
        "case_count": 8,
        "unique_case_count": 8,
        "case_family_count": 4,
        "correct_case_count": correct,
        "deterministic_replay_passed": True,
    }
    candidate_seconds = sum(application_samples["candidate"])
    baseline_seconds = sum(application_samples["baseline"])
    application_receipt = {
        "metric_scope": "complete_tucker_hosvd_three_round_tapp_reconstruction",
        "timing_boundary": "same_native_process_json_stage_io_fresh_runtime",
        "candidate_seconds": candidate_seconds,
        "baseline_seconds": baseline_seconds,
        "speedup": baseline_seconds / candidate_seconds,
        "reward": max(0.0, min(1.0, 1.0 - candidate_seconds / baseline_seconds)),
        "full_workflow_replays": 4,
        "verified_contraction_stages": verified_stages,
        "verified_stage_tensor_values": int(verified_stage_values),
        "cases": application_cases,
        "baseline_uid": baseline_uid,
        "fresh_runtime_per_invocation": True,
        "source_frozen_before_timing": True,
        "source_sealed_between_invocations": True,
        "baseline_material_read_execute_denied": True,
    }
    (log_dir / "public-full-receipt.json").write_text(
        json.dumps({"semantic_receipt": receipt, "application_receipt": application_receipt, "elapsed_seconds": time.monotonic() - started, "untrusted_uid": uid, "rlimit_nproc": 128}, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    return {"correct": True, "semantic_receipt": receipt, "application_receipt": application_receipt}
