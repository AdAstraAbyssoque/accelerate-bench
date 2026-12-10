#!/usr/bin/env python3
"""Archive-only public judge for the ShengBTE conductivity task.

The judge owns the ABI support, input construction, independent equations,
case order, timing, and result fields. A participant can submit only one
source archive; no selector or self-reported metric is accepted.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import importlib.util
import json
import math
import os
import resource
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
NATIVE = HERE / "native"
FIXTURE = HERE.parent / "workspace" / "public_fixture.json"
TASK_SLUG = "shengbte_cpu"
VERIFIER_SCHEMA_VERSION = "accelbench.verifier.v1"
PUBLIC_NOTE = "Public ShengBTE correctness is diagnostic only; formal certification evidence is unavailable."
EDITABLE_MEMBER = "Src/conductivity.f90"
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_UNPACKED_BYTES = 2 * 1024 * 1024
MAX_SOURCE_BYTES = 1024 * 1024
MAX_INPUT_BYTES = 96 * 1024 * 1024
MAX_OUTPUT_BYTES = 4096
BUILD_TIMEOUT_SECONDS = 240
CASE_TIMEOUT_SECONDS = 90
REPLAY_COUNT = 2
FIXTURE_MAX_BYTES = 256 * 1024
EXPECTED_NATIVE = {
    "shengbte_host_modules.f90": "sha256:4729c1a79e689fc1cd1bb7c43dee286de4c090698e4a50210d84014c56a3719d",
    "reference_conductivity.f90": "sha256:6409a9da8fe1d92df63c2084ca36a2c762bb463c947188b3be984809ad49ee3f",
    "shengbte_conductivity_driver.F90": "sha256:5a2cc562595ee8b303e73055d7925bcd4253a7273cd66e9cab4a351095f83817",
}
CASE_KEYS = frozenset(
    {
        "case_id",
        "family",
        "nbands",
        "nptk",
        "nticks",
        "repetitions",
        "response_variant",
        "spectrum_variant",
        "temperature",
        "velocity_variant",
        "volume",
        "case_digest",
    }
)
FAMILIES = frozenset(
    {
        "tensor_transport_sweeps",
        "mean_free_path_cumulative_sweeps",
        "frequency_cumulative_sweeps",
    }
)

def _load_local_archive_contract() -> Any:
    """Load this task's archive contract without consulting ``sys.path``."""

    module_name = 'accelbench_shengbte_public_archive_contract'
    spec = importlib.util.spec_from_file_location(module_name, HERE / 'archive_contract.py')
    if spec is None or spec.loader is None:
        raise RuntimeError('archive_contract_unavailable')
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous
        raise
    return module


freeze_and_validate_archive = _load_local_archive_contract().freeze_and_validate_archive


class PublicEvaluationError(RuntimeError):
    """Finite public failure category; implementation details stay local."""


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _digest(path: Path) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    value = hashlib.sha256()
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise PublicEvaluationError("judge_contract_rejected")
        with os.fdopen(descriptor, "rb") as stream:
            for chunk in iter(lambda: stream.read(64 * 1024), b""):
                value.update(chunk)
            after = os.fstat(stream.fileno())
        identity = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if identity(before) != identity(after):
            raise PublicEvaluationError("judge_contract_rejected")
    except PublicEvaluationError:
        raise
    except OSError as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    return f"sha256:{value.hexdigest()}"


def _read_json(path: Path, maximum: int) -> dict[str, Any]:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    if path.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size > maximum:
        raise PublicEvaluationError("judge_contract_rejected")
    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_strict_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise PublicEvaluationError("judge_contract_rejected") from error
    if not isinstance(payload, dict):
        raise PublicEvaluationError("judge_contract_rejected")
    return payload


def _case_digest(case: dict[str, Any]) -> str:
    payload = {key: value for key, value in case.items() if key not in {"case_id", "case_digest"}}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _load_cases() -> list[dict[str, Any]]:
    fixture = _read_json(FIXTURE, FIXTURE_MAX_BYTES)
    if (
        fixture.get("schema_version") != "accelbench.shengbte-native-public-fixture.v1"
        or fixture.get("slug") != TASK_SLUG
        or fixture.get("profile") != "public"
        or fixture.get("fixture_kind") != "host_generated_conductivity_parameters"
        or fixture.get("competition_input_used") is not False
        or fixture.get("force_constants_used") is not False
        or fixture.get("full_shengbte_runtime_used") is not False
        or fixture.get("mpi_runtime_used") is not False
        or fixture.get("participant_receives_seed") is not False
        or fixture.get("duplicate_input_repetitions_used") is not False
        or fixture.get("reference_backend") != "independent_host_conductivity_equations"
        or fixture.get("case_digest_algorithm") not in {None, "sha256(canonical_case_without_case_id_or_case_digest)"}
    ):
        raise PublicEvaluationError("judge_contract_rejected")
    raw_cases = fixture.get("cases")
    if not isinstance(raw_cases, list) or len(raw_cases) != 8:
        raise PublicEvaluationError("judge_contract_rejected")
    cases: list[dict[str, Any]] = []
    ids: set[str] = set()
    digests: set[str] = set()
    families: set[str] = set()
    for raw in raw_cases:
        if not isinstance(raw, dict) or set(raw) != CASE_KEYS:
            raise PublicEvaluationError("judge_contract_rejected")
        case_id = raw.get("case_id")
        family = raw.get("family")
        digest = raw.get("case_digest")
        integer_ranges = (
            ("nbands", 2, 64),
            ("nptk", 4, 131072),
            ("nticks", 2, 1024),
            ("repetitions", 1, 16),
            ("response_variant", 0, 2**31 - 1),
            ("spectrum_variant", 0, 2**31 - 1),
            ("velocity_variant", 0, 2**31 - 1),
        )
        valid = (
            isinstance(case_id, str)
            and case_id.startswith("public_")
            and case_id not in ids
            and family in FAMILIES
            and isinstance(digest, str)
            and digest == _case_digest(raw)
            and digest not in digests
            and _finite(raw.get("temperature"))
            and _finite(raw.get("volume"))
            and float(raw["temperature"]) > 0.0
            and float(raw["volume"]) > 0.0
        )
        for key, low, high in integer_ranges:
            valid = valid and type(raw.get(key)) is int and low <= raw[key] <= high
        if not valid:
            raise PublicEvaluationError("judge_contract_rejected")
        ids.add(case_id)
        digests.add(digest)
        families.add(str(family))
        cases.append(dict(raw))
    if families != FAMILIES or any(sum(case["family"] == family for case in cases) < 2 for family in FAMILIES):
        raise PublicEvaluationError("judge_contract_rejected")
    return cases


def _limits(*, build: bool) -> None:
    cpu = BUILD_TIMEOUT_SECONDS + 5 if build else CASE_TIMEOUT_SECONDS + 5
    address = 1024 * 1024 * 1024
    file_size = 16 * 1024 * 1024 if build else MAX_INPUT_BYTES
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    resource.setrlimit(resource.RLIMIT_AS, (address, address))
    resource.setrlimit(resource.RLIMIT_FSIZE, (file_size, file_size))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))


def _terminate(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


def _group_has_members(group_id: int) -> bool:
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return True
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "stat").read_text(encoding="ascii")
            closing = raw.rfind(")")
            fields = raw[closing + 2 :].split() if closing >= 0 else []
            if len(fields) >= 3 and int(fields[2]) == group_id and fields[0] != "Z":
                return True
        except (OSError, UnicodeDecodeError, ValueError):
            continue
    return False


def _environment(root: Path) -> dict[str, str]:
    home = root / "home"
    temporary = root / "tmp"
    home.mkdir(mode=0o700, exist_ok=True)
    temporary.mkdir(mode=0o700, exist_ok=True)
    home.chmod(0o700)
    temporary.chmod(0o700)
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "LC_ALL": "C",
        "LANG": "C",
        "OMP_NUM_THREADS": "1",
        "OMP_DYNAMIC": "FALSE",
    }


def _run_command(command: list[str], cwd: Path, *, timeout: int, build: bool) -> tuple[bytes, bytes, float]:
    cwd.mkdir(parents=True, exist_ok=True, mode=0o700)
    started = time.monotonic()
    stdout_path = cwd / f".stdout-{os.getpid()}-{time.monotonic_ns()}"
    stderr_path = cwd / f".stderr-{os.getpid()}-{time.monotonic_ns()}"
    process: subprocess.Popen[bytes] | None = None
    try:
        with stdout_path.open("xb") as stdout_file, stderr_path.open("xb") as stderr_file:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                env=_environment(cwd),
                stdin=subprocess.DEVNULL,
                stdout=stdout_file,
                stderr=stderr_file,
                start_new_session=True,
                preexec_fn=lambda: _limits(build=build),
            )
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as error:
                _terminate(process)
                raise PublicEvaluationError("native_process_timeout") from error
    except PublicEvaluationError:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        if process is not None:
            _terminate(process)
        raise PublicEvaluationError("native_process_failed") from error
    elapsed = time.monotonic() - started
    if process is None:
        raise PublicEvaluationError("native_process_failed")
    if _group_has_members(process.pid):
        _terminate(process)
        raise PublicEvaluationError("participant_process_group_not_drained")
    try:
        if stdout_path.stat().st_size > MAX_OUTPUT_BYTES or stderr_path.stat().st_size > MAX_OUTPUT_BYTES:
            raise PublicEvaluationError("native_output_invalid")
        stdout = stdout_path.read_bytes()
        stderr = stderr_path.read_bytes()
    except PublicEvaluationError:
        raise
    except OSError as error:
        raise PublicEvaluationError("native_output_invalid") from error
    finally:
        stdout_path.unlink(missing_ok=True)
        stderr_path.unlink(missing_ok=True)
    if process.returncode != 0:
        raise PublicEvaluationError("native_process_failed")
    return stdout, stderr, elapsed


def _copy_regular(source: Path, destination: Path, maximum: int) -> None:
    try:
        metadata = source.lstat()
    except OSError as error:
        raise PublicEvaluationError("submission_archive_rejected") from error
    if source.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size > maximum:
        raise PublicEvaluationError("submission_archive_rejected")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copyfile(source, destination)
    destination.chmod(0o400)


def _copy_native(name: str, destination: Path) -> None:
    source = NATIVE / name
    if source.is_symlink() or not source.is_file() or _digest(source) != EXPECTED_NATIVE[name]:
        raise PublicEvaluationError("judge_contract_rejected")
    _copy_regular(source, destination, 128 * 1024)


def _build(source: Path, root: Path) -> tuple[Path, Path]:
    compiler = shutil.which("gfortran", path="/usr/bin:/bin")
    if compiler is None or not NATIVE.is_dir():
        raise PublicEvaluationError("native_build_tool_unavailable")
    participant_root = root / "participant-build"
    reference_root = root / "reference-build"
    for build_root in (participant_root, reference_root):
        build_root.mkdir(mode=0o700)
    participant_source = participant_root / EDITABLE_MEMBER
    _copy_regular(source, participant_source, MAX_SOURCE_BYTES)
    _copy_native("reference_conductivity.f90", reference_root / "reference_conductivity.f90")
    _copy_native("shengbte_host_modules.f90", participant_root / "shengbte_host_modules.f90")
    _copy_native("shengbte_conductivity_driver.F90", participant_root / "shengbte_conductivity_driver.F90")
    _copy_native("shengbte_host_modules.f90", reference_root / "shengbte_host_modules.f90")
    _copy_native("shengbte_conductivity_driver.F90", reference_root / "shengbte_conductivity_driver.F90")
    flags = [compiler, "-O3", "-fopenmp", "-cpp", "-march=x86-64-v3", "-ffree-line-length-none", "-fno-fast-math", "-pipe"]
    participant = participant_root / "participant.bin"
    reference = reference_root / "reference.bin"
    _run_command(
        flags
        + [
            str(participant_root / "shengbte_host_modules.f90"),
            str(participant_source),
            str(participant_root / "shengbte_conductivity_driver.F90"),
            "-o",
            str(participant),
        ],
        participant_root,
        timeout=BUILD_TIMEOUT_SECONDS,
        build=True,
    )
    _run_command(
        flags
        + [
            "-DUSE_SHENGBTE_REFERENCE",
            str(reference_root / "shengbte_host_modules.f90"),
            str(reference_root / "reference_conductivity.f90"),
            str(reference_root / "shengbte_conductivity_driver.F90"),
            "-o",
            str(reference),
        ],
        reference_root,
        timeout=BUILD_TIMEOUT_SECONDS,
        build=True,
    )
    for binary in (participant, reference):
        try:
            metadata = binary.lstat()
        except OSError as error:
            raise PublicEvaluationError("native_build_failed") from error
        if binary.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 64 * 1024 * 1024:
            raise PublicEvaluationError("native_build_failed")
        binary.chmod(0o500)
    return participant, reference


def _write_doubles(handle: Any, values: array.array[float]) -> None:
    if values.itemsize != 8:
        raise PublicEvaluationError("host_input_generation_failed")
    if sys.byteorder != "little":
        values.byteswap()
    handle.write(values.tobytes())


def _write_input(path: Path, case: dict[str, Any]) -> None:
    bands, points = case["nbands"], case["nptk"]
    spectrum_phase = case["spectrum_variant"] * 1.0e-6
    velocity_phase = case["velocity_variant"] * 1.0e-6
    response_phase = case["response_variant"] * 1.0e-6
    omega = array.array("d")
    velocity = array.array("d")
    response = array.array("d")
    for point in range(points):
        normalized = point / max(1, points - 1)
        for band in range(bands):
            omega.append(0.55 + 0.105 * band + 8.0 * normalized + 0.04 * math.sin((point + 1) * (band + 1) * 0.00073 + spectrum_phase))
    for point in range(points):
        normalized = point / max(1, points - 1)
        for band in range(bands):
            for direction in range(3):
                velocity.append(0.28 + 0.065 * direction + 0.011 * band + 0.17 * normalized + 0.025 * math.cos((point + 3) * (band + direction + 1) * 0.0011 + velocity_phase))
    for point in range(points):
        normalized = point / max(1, points - 1)
        for band in range(bands):
            frequency = omega[point * bands + band]
            lifetime = 0.35 + 0.012 * band + 0.25 * normalized + 0.03 * math.sin((point + band + 1) * 0.0017 + response_phase)
            for direction in range(3):
                speed = velocity[(point * bands + band) * 3 + direction]
                response.append(speed * frequency * lifetime)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o400)
    except OSError as error:
        raise PublicEvaluationError("host_input_generation_failed") from error
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(b"SBT_CONDUCT_V1__")
            handle.write(struct.pack("<4i2d", bands, points, case["nticks"], case["repetitions"], float(case["temperature"]), float(case["volume"])))
            _write_doubles(handle, omega)
            _write_doubles(handle, velocity)
            _write_doubles(handle, response)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    try:
        metadata = path.lstat()
    except OSError as error:
        raise PublicEvaluationError("host_input_generation_failed") from error
    if path.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_size <= 0 or metadata.st_size > MAX_INPUT_BYTES:
        raise PublicEvaluationError("host_input_generation_failed")


def _parse_output(stdout: bytes, stderr: bytes) -> tuple[int, float, float, float, float, float, float, float]:
    if stderr or len(stdout) > MAX_OUTPUT_BYTES or len(stdout.splitlines()) != 1:
        raise PublicEvaluationError("native_output_invalid")
    try:
        fields = stdout.decode("ascii").split()
        if len(fields) != 8:
            raise ValueError("field_count")
        count = int(fields[0])
        values = tuple(float(value) for value in fields[1:])
    except (UnicodeDecodeError, ValueError, OverflowError) as error:
        raise PublicEvaluationError("native_output_invalid") from error
    if count < 1 or any(not math.isfinite(value) for value in values):
        raise PublicEvaluationError("native_output_invalid")
    return (count, *values)


def _execute(binary: Path, input_path: Path, root: Path) -> tuple[tuple[int, float, float, float, float, float, float, float], float]:
    stdout, stderr, elapsed = _run_command([str(binary), str(input_path)], root, timeout=CASE_TIMEOUT_SECONDS, build=False)
    if input_path.exists() or input_path.is_symlink():
        raise PublicEvaluationError("native_input_not_consumed")
    return _parse_output(stdout, stderr), elapsed


def _close(left: tuple[float, ...], right: tuple[float, ...]) -> bool:
    return left[0] == right[0] and all(math.isclose(a, b, rel_tol=2.0e-9, abs_tol=1.0e-12) for a, b in zip(left[1:], right[1:], strict=True))


def _result(**fields: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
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
    payload.update(fields)
    correct = payload.get("correct") is True
    category = None if correct else str(payload.get("error_category") or "correctness_failed")
    payload.update(
        {
            "schema_version": VERIFIER_SCHEMA_VERSION,
            "task": TASK_SLUG,
            "formal_status": "certification_pending",
            "status": "completed" if correct or payload.get("admissible") else "failed",
            "correctness_reward": 1.0 if correct else 0.0,
            "baseline_seconds": None,
            "baseline_runtime_seconds": None,
            "speedup": None,
            "reward": 0.0,
            "metric_integrity_note": "public_runtime_diagnostic" if correct else "correctness_failed",
            "failure_reason": "" if correct else category,
            "error_code": None if correct else category,
            "submission_sha256": payload.get("submission_digest"),
        }
    )
    return payload


def evaluate(solution_archive: Path) -> dict[str, Any]:
    submission_digest: str | None = None
    try:
        cases = _load_cases()
        with tempfile.TemporaryDirectory(prefix="accelbench-shengbte-public-") as temporary:
            root = Path(temporary)
            submission_digest, _ = freeze_and_validate_archive(solution_archive, root / "submission.tar")
            source = root / "validated-members" / EDITABLE_MEMBER
            if source.is_symlink() or not source.is_file():
                raise PublicEvaluationError("archive_member_rejected")
            participant, reference = _build(source, root)
            rows: list[dict[str, Any]] = []
            runtime_total = 0.0
            for index, case in enumerate(cases, 1):
                material = root / f"material-{index:02d}"
                material.mkdir(mode=0o700)
                source_input = material / "input.bin"
                _write_input(source_input, case)
                role_paths: dict[str, Path] = {}
                for role in ("reference", "participant", "replay"):
                    role_root = root / f"case-{index:02d}-{role}"
                    role_root.mkdir(mode=0o700)
                    target = role_root / "input.bin"
                    shutil.copyfile(source_input, target)
                    target.chmod(0o400)
                    role_paths[role] = target
                source_input.unlink()
                expected, _ = _execute(reference, role_paths["reference"], role_paths["reference"].parent)
                observed, elapsed = _execute(participant, role_paths["participant"], role_paths["participant"].parent)
                replay, _ = _execute(participant, role_paths["replay"], role_paths["replay"].parent)
                correct = _close(observed, expected)
                deterministic = _close(observed, replay)
                runtime_total += elapsed
                rows.append({"family": case["family"], "correct": correct, "deterministic": deterministic})
            correct_cases = sum(row["correct"] and row["deterministic"] for row in rows)
            deterministic = all(row["deterministic"] for row in rows)
            correct = correct_cases == len(rows) and deterministic
            return _result(
                admissible=True,
                correct=correct,
                case_count=len(rows),
                unique_case_count=len(rows),
                case_family_count=len({row["family"] for row in rows}),
                correct_case_count=correct_cases,
                deterministic_replay_passed=deterministic,
                runtime_seconds=runtime_total,
                submitted_runtime_seconds=runtime_total,
                error_category=None if correct else "correctness_mismatch",
                hint="native ShengBTE conductivity cases passed; formal evidence remains unavailable" if correct else None,
                submission_digest=submission_digest,
                diagnostics={
                    "case_replay_count": len(rows) * REPLAY_COUNT,
                    "build_phase_included_in_runtime": False,
                    "reference_and_replay_excluded": True,
                    "participant_reported_timing_used": False,
                    "public_runtime_diagnostic_only": True,
                },
            )
    except Exception as error:
        category = str(error) if isinstance(error, (PublicEvaluationError, RuntimeError)) else "public_evaluation_failed"
        allowed = {
            "archive_missing",
            "archive_too_large",
            "archive_changed_during_read",
            "archive_format_rejected",
            "archive_unpacked_size_rejected",
            "archive_compression_ratio_rejected",
            "archive_file_count_rejected",
            "archive_member_rejected",
            "submission_contract_rejected",
            "submission_archive_rejected",
            "judge_contract_rejected",
            "native_build_tool_unavailable",
            "native_build_failed",
            "native_process_timeout",
            "native_process_failed",
            "participant_process_group_not_drained",
            "native_output_invalid",
            "native_input_not_consumed",
            "host_input_generation_failed",
            "public_evaluation_failed",
        }
        if category not in allowed:
            category = "public_evaluation_failed"
        return _result(failure_reason=category, error_category=category, submission_digest=submission_digest)


def submit_public(solution_archive: str | Path) -> dict[str, Any]:
    return evaluate(Path(solution_archive))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solution_archive", type=Path)
    args = parser.parse_args()
    result = submit_public(args.solution_archive)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get("admissible") else 1


if __name__ == "__main__":
    raise SystemExit(main())
