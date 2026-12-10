#!/usr/bin/env python3
"""Trusted, self-contained QuEST source-overlay build and runtime engine."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import tarfile
import time
import unicodedata
from pathlib import Path
from typing import Any

SOURCE_REVISION = "9d7618d7263e3bfba433b88cf1eac0647f08fa0a"
SOURCE_ARCHIVE_SHA256 = "sha256:50aa24277ef5f9940c060cd8fa00ed6b51eeec7e8f75375e4b0ed0602694b633"
SOURCE_LICENSE_SHA256 = "sha256:cff51b14700543185e6f4b5fa0bd6deb6d7c48073c3c96dfdec57ce8fae729da"
RUNNER_SHA256 = "sha256:bd995ed5552185a7cfb506cadbdc2bd253b8149a2dceadc0e7fd765f2dcc1f14"
EDITABLE_PATHS = (
    "quest/src/cpu/cpu_subroutines.cpp",
    "quest/src/cpu/cpu_subroutines.hpp",
)
BUILD_OPTIONS = {
    "BUILD_SHARED_LIBS": "ON",
    "BUILD_EXAMPLES": "OFF",
    "ENABLE_TESTING": "OFF",
    "DOWNLOAD_CATCH2": "OFF",
    "ENABLE_MULTITHREADING": "ON",
    "ENABLE_DISTRIBUTION": "OFF",
    "ENABLE_CUDA": "OFF",
    "ENABLE_HIP": "OFF",
    "ENABLE_CUQUANTUM": "OFF",
    "CMAKE_BUILD_WITH_INSTALL_RPATH": "OFF",
}
MAX_SOURCE_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_SOURCE_UNPACKED_BYTES = 64 * 1024 * 1024
MAX_SOURCE_FILE_BYTES = 16 * 1024 * 1024
MAX_SOURCE_MEMBERS = 2048
MAX_EDITABLE_FILE_BYTES = 2 * 1024 * 1024
MAX_RUNNER_OUTPUT_BYTES = 4096
MAX_LOG_BYTES = 8 * 1024 * 1024
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class QuestRuntimeError(RuntimeError):
    """Finite trusted-runtime error category safe for host-side mapping."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def scaled_case_digest(case: dict[str, Any]) -> str:
    payload = {
        "family": case.get("family"),
        "qubits": case.get("qubits"),
        "repetitions": case.get("repetitions", 1),
        "gates": case.get("gates"),
    }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def digest_set(digests: set[str]) -> str:
    encoded = ("\n".join(sorted(digests)) + "\n").encode("ascii")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _has_symlink_boundary(path: Path) -> bool:
    absolute = path.absolute()
    cursor = Path(absolute.anchor or "/")
    for part in absolute.parts[1:]:
        cursor /= part
        if cursor.exists() and cursor.is_symlink():
            return True
    return False


def _require_regular(path: Path, *, maximum: int, category: str) -> os.stat_result:
    if _has_symlink_boundary(path):
        raise QuestRuntimeError(category)
    try:
        metadata = path.lstat()
    except OSError as error:
        raise QuestRuntimeError(category) from error
    if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= maximum:
        raise QuestRuntimeError(category)
    return metadata


def _safe_source_name(name: str) -> tuple[Path, str]:
    if not name or "\\" in name or "\x00" in name:
        raise QuestRuntimeError("source_archive_invalid")
    relative = Path(name)
    normalized = relative.as_posix()
    if relative.is_absolute() or ".." in relative.parts or normalized != name:
        raise QuestRuntimeError("source_archive_invalid")
    canonical = "/".join(unicodedata.normalize("NFKC", part).casefold() for part in relative.parts)
    if not canonical:
        raise QuestRuntimeError("source_archive_invalid")
    return relative, canonical


def _extract_source(archive_path: Path, destination: Path) -> Path:
    metadata = _require_regular(
        archive_path,
        maximum=MAX_SOURCE_ARCHIVE_BYTES,
        category="source_archive_invalid",
    )
    if sha256_file(archive_path) != SOURCE_ARCHIVE_SHA256:
        raise QuestRuntimeError("source_identity_mismatch")
    destination.mkdir(mode=0o700)
    seen: set[str] = set()
    unpacked = 0
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            if not members or len(members) > MAX_SOURCE_MEMBERS:
                raise QuestRuntimeError("source_archive_invalid")
            for member in members:
                relative, canonical = _safe_source_name(member.name)
                if canonical in seen or member.mode & 0o7000 or not (member.isdir() or member.isfile()):
                    raise QuestRuntimeError("source_archive_invalid")
                seen.add(canonical)
                if member.isfile():
                    if not 0 < member.size <= MAX_SOURCE_FILE_BYTES:
                        raise QuestRuntimeError("source_archive_invalid")
                    unpacked += member.size
                    if (
                        unpacked > MAX_SOURCE_UNPACKED_BYTES
                        or unpacked > max(1, metadata.st_size) * 200
                    ):
                        raise QuestRuntimeError("source_archive_invalid")
                output = destination / relative
                if member.isdir():
                    output.mkdir(parents=True, exist_ok=True, mode=0o700)
                    continue
                output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                source = archive.extractfile(member)
                if source is None:
                    raise QuestRuntimeError("source_archive_invalid")
                written = 0
                with source, output.open("xb") as target:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if written > member.size:
                            raise QuestRuntimeError("source_archive_invalid")
                        target.write(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                if written != member.size:
                    raise QuestRuntimeError("source_archive_invalid")
    except QuestRuntimeError:
        raise
    except (OSError, tarfile.TarError) as error:
        raise QuestRuntimeError("source_archive_invalid") from error
    if sha256_file(destination / "LICENCE.txt") != SOURCE_LICENSE_SHA256:
        raise QuestRuntimeError("source_identity_mismatch")
    for required in ("CMakeLists.txt", *EDITABLE_PATHS):
        _require_regular(destination / required, maximum=MAX_SOURCE_FILE_BYTES, category="source_identity_mismatch")
    return destination


def _submission_files(submission_dir: Path) -> dict[str, Path]:
    if _has_symlink_boundary(submission_dir):
        raise QuestRuntimeError("submission_invalid")
    try:
        root_metadata = submission_dir.lstat()
    except OSError as error:
        raise QuestRuntimeError("submission_invalid") from error
    if not stat.S_ISDIR(root_metadata.st_mode):
        raise QuestRuntimeError("submission_invalid")
    observed: dict[str, Path] = {}
    for path in submission_dir.rglob("*"):
        try:
            metadata = path.lstat()
        except OSError as error:
            raise QuestRuntimeError("submission_invalid") from error
        if stat.S_ISDIR(metadata.st_mode):
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise QuestRuntimeError("submission_invalid")
        relative = path.relative_to(submission_dir).as_posix()
        canonical = unicodedata.normalize("NFKC", relative).casefold()
        if relative not in EDITABLE_PATHS or canonical in observed:
            raise QuestRuntimeError("submission_invalid")
        if not 0 < metadata.st_size <= MAX_EDITABLE_FILE_BYTES:
            raise QuestRuntimeError("submission_invalid")
        observed[canonical] = path
    expected = {unicodedata.normalize("NFKC", item).casefold() for item in EDITABLE_PATHS}
    if set(observed) != expected:
        raise QuestRuntimeError("submission_invalid")
    return {relative: submission_dir / relative for relative in EDITABLE_PATHS}


def _copy_regular(source: Path, destination: Path) -> None:
    _require_regular(source, maximum=MAX_EDITABLE_FILE_BYTES, category="submission_invalid")
    _require_regular(destination, maximum=MAX_EDITABLE_FILE_BYTES, category="source_identity_mismatch")
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.overlay")
    source_fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    target_fd = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        with os.fdopen(source_fd, "rb") as input_handle, os.fdopen(target_fd, "wb") as output_handle:
            source_fd = target_fd = -1
            copied = 0
            while chunk := input_handle.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_EDITABLE_FILE_BYTES:
                    raise QuestRuntimeError("submission_invalid")
                output_handle.write(chunk)
            output_handle.flush()
            os.fsync(output_handle.fileno())
        os.replace(temporary, destination)
    finally:
        if source_fd >= 0:
            os.close(source_fd)
        if target_fd >= 0:
            os.close(target_fd)
        temporary.unlink(missing_ok=True)


def _run_logged(command: list[str], *, cwd: Path, env: dict[str, str], log: Path, timeout: int) -> None:
    stdout = log.with_suffix(".stdout")
    stderr = log.with_suffix(".stderr")
    try:
        with stdout.open("xb") as output, stderr.open("xb") as errors:
            process = subprocess.run(
                command,
                cwd=cwd,
                env=env,
                stdout=output,
                stderr=errors,
                timeout=timeout,
                check=False,
            )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise QuestRuntimeError("native_build_failed") from error
    if process.returncode != 0:
        raise QuestRuntimeError("native_build_failed")
    if stdout.stat().st_size > MAX_LOG_BYTES or stderr.stat().st_size > MAX_LOG_BYTES:
        raise QuestRuntimeError("native_build_failed")


def build_submission(
    submission_dir: Path,
    *,
    source_archive: Path,
    runner_source: Path,
    work_root: Path,
) -> dict[str, Any]:
    """Build one frozen two-file overlay without loading workload material."""

    submission_dir = submission_dir.absolute()
    source_archive = source_archive.absolute()
    runner_source = runner_source.absolute()
    work_root = work_root.absolute()
    submitted = _submission_files(submission_dir)
    _require_regular(runner_source, maximum=1024 * 1024, category="runner_identity_mismatch")
    if sha256_file(runner_source) != RUNNER_SHA256:
        raise QuestRuntimeError("runner_identity_mismatch")
    try:
        work_root.mkdir(parents=True, mode=0o700)
    except FileExistsError as error:
        if any(work_root.iterdir()):
            raise QuestRuntimeError("work_root_not_empty") from error
    source_root = _extract_source(source_archive, work_root / "source")
    overlay_digests: dict[str, str] = {}
    for relative, source in submitted.items():
        _copy_regular(source, source_root / relative)
        overlay_digests[relative] = sha256_file(source_root / relative)

    build_root = work_root / "build"
    logs = work_root / "build-logs"
    home = work_root / "home"
    temporary = work_root / "tmp"
    logs.mkdir(mode=0o700)
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "LC_ALL": "C",
        "LANG": "C",
        "CMAKE_BUILD_PARALLEL_LEVEL": "4",
    }
    cmake = shutil.which("cmake", path=env["PATH"])
    compiler = shutil.which("g++", path=env["PATH"])
    if cmake is None or compiler is None:
        raise QuestRuntimeError("native_build_failed")
    configure = [cmake, "-S", str(source_root), "-B", str(build_root), "-DCMAKE_BUILD_TYPE=Release"]
    configure.extend(f"-D{key}={value}" for key, value in BUILD_OPTIONS.items())
    started = time.perf_counter()
    _run_logged(configure, cwd=logs, env=env, log=logs / "configure", timeout=180)
    _run_logged(
        [cmake, "--build", str(build_root), "--target", "QuEST", "--parallel", "4"],
        cwd=logs,
        env=env,
        log=logs / "build",
        timeout=900,
    )
    library = build_root / "libQuEST.so.4.2.0"
    _require_regular(library, maximum=128 * 1024 * 1024, category="native_build_failed")
    runner = work_root / "quest_runner"
    _run_logged(
        [
            compiler,
            "-std=c++17",
            "-O2",
            "-fopenmp",
            str(runner_source),
            "-I",
            str(source_root),
            "-I",
            str(source_root / "quest/include"),
            "-I",
            str(build_root),
            "-L",
            str(build_root),
            f"-Wl,-rpath,{build_root}",
            "-lQuEST",
            "-o",
            str(runner),
        ],
        cwd=logs,
        env=env,
        log=logs / "runner",
        timeout=180,
    )
    _require_regular(runner, maximum=16 * 1024 * 1024, category="native_build_failed")
    return {
        "source_revision": SOURCE_REVISION,
        "source_archive_sha256": SOURCE_ARCHIVE_SHA256,
        "editable_file_sha256": overlay_digests,
        "build_options": dict(BUILD_OPTIONS),
        "build_root": build_root,
        "runner": runner,
        "native_library_sha256": sha256_file(library),
        "runner_binary_sha256": sha256_file(runner),
        "build_runtime_seconds": time.perf_counter() - started,
    }


def validate_fixture(payload: object, *, profile: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise QuestRuntimeError("workload_invalid")
    expected_schema = {
        "public": "accelbench.quest-cpu-public-fixture.v1",
        "heldout_d2": "accelbench.quest-cpu-private-d2.v2",
    }.get(profile)
    if expected_schema is None or payload.get("schema_version") != expected_schema or payload.get("profile") != profile:
        raise QuestRuntimeError("workload_invalid")
    cases = payload.get("cases")
    if not isinstance(cases, list) or len(cases) != 8:
        raise QuestRuntimeError("workload_invalid")
    family_counts = {"state_vector_circuits": 0, "density_matrix_circuits": 0}
    validated: list[dict[str, Any]] = []
    seen_digests: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise QuestRuntimeError("workload_invalid")
        family = case.get("family")
        qubits = case.get("qubits")
        gates = case.get("gates")
        repetitions = case.get("repetitions", 1)
        if family not in family_counts or isinstance(qubits, bool) or not isinstance(qubits, int):
            raise QuestRuntimeError("workload_invalid")
        maximum_qubits = 24 if family == "state_vector_circuits" else 12
        if not 1 <= qubits <= maximum_qubits:
            raise QuestRuntimeError("workload_invalid")
        if isinstance(repetitions, bool) or not isinstance(repetitions, int) or not 1 <= repetitions <= 100000:
            raise QuestRuntimeError("workload_invalid")
        if not isinstance(gates, list) or not 1 <= len(gates) <= 4096 or repetitions * len(gates) > 200000:
            raise QuestRuntimeError("workload_invalid")
        normalized_gates: list[dict[str, Any]] = []
        for gate in gates:
            if not isinstance(gate, dict) or gate.get("name") not in {"h", "x", "z", "cx"}:
                raise QuestRuntimeError("workload_invalid")
            targets = gate.get("targets")
            if (
                not isinstance(targets, list)
                or len(targets) != 1
                or isinstance(targets[0], bool)
                or not isinstance(targets[0], int)
                or not 0 <= targets[0] < qubits
            ):
                raise QuestRuntimeError("workload_invalid")
            normalized = {"name": gate["name"], "targets": [targets[0]]}
            if gate["name"] == "cx":
                controls = gate.get("controls")
                if (
                    not isinstance(controls, list)
                    or len(controls) != 1
                    or isinstance(controls[0], bool)
                    or not isinstance(controls[0], int)
                    or not 0 <= controls[0] < qubits
                    or controls[0] == targets[0]
                ):
                    raise QuestRuntimeError("workload_invalid")
                normalized["controls"] = [controls[0]]
            normalized_gates.append(normalized)
        case_digest = case.get("case_digest")
        if profile == "heldout_d2":
            if (
                not isinstance(case_digest, str)
                or not DIGEST_RE.fullmatch(case_digest)
                or case_digest != scaled_case_digest(case)
                or case_digest in seen_digests
            ):
                raise QuestRuntimeError("workload_invalid")
            seen_digests.add(case_digest)
        family_counts[family] += 1
        validated.append(
            {
                "family": family,
                "qubits": qubits,
                "repetitions": repetitions,
                "gates": normalized_gates,
                "case_digest": case_digest,
            }
        )
    if set(family_counts.values()) != {4}:
        raise QuestRuntimeError("workload_invalid")
    return validated


def _encode_case(case: dict[str, Any]) -> bytes:
    family = "S" if case["family"] == "state_vector_circuits" else "D"
    gates = case["gates"]
    lines = [f'{family} {case["qubits"]} {case["repetitions"]} {len(gates)}']
    for gate in gates:
        if gate["name"] == "cx":
            lines.append(f'cx {gate["controls"][0]} {gate["targets"][0]}')
        else:
            lines.append(f'{gate["name"]} {gate["targets"][0]}')
    return ("\n".join(lines) + "\n").encode("ascii")


def _parse_runner_output(raw: bytes, *, expected_amplitudes: int) -> tuple[str, float]:
    if len(raw) > MAX_RUNNER_OUTPUT_BYTES:
        raise QuestRuntimeError("native_run_failed")
    try:
        lines = raw.decode("ascii").splitlines()
        amplitude_count = int(lines[2])
        elapsed_ns = int(lines[3])
        norm = float(lines[4])
    except (UnicodeDecodeError, ValueError, IndexError) as error:
        raise QuestRuntimeError("native_run_failed") from error
    if (
        len(lines) != 5
        or lines[0] != "accelbench.quest-native-scale-result.v1"
        or not DIGEST_RE.fullmatch(lines[1])
        or amplitude_count != expected_amplitudes
        or elapsed_ns <= 0
        or not math.isfinite(norm)
        or not 0.999999 <= norm <= 1.000001
    ):
        raise QuestRuntimeError("native_run_failed")
    return lines[1], elapsed_ns / 1_000_000_000.0


def run_cases(
    build: dict[str, Any],
    cases: list[dict[str, Any]],
    *,
    expected_fingerprints: list[str],
    run_root: Path,
    case_timeout_seconds: int = 900,
) -> dict[str, Any]:
    if len(cases) != len(expected_fingerprints) or any(
        not DIGEST_RE.fullmatch(value) for value in expected_fingerprints
    ):
        raise QuestRuntimeError("reference_registry_invalid")
    runner = build.get("runner")
    build_root = build.get("build_root")
    if not isinstance(runner, Path) or not isinstance(build_root, Path):
        raise QuestRuntimeError("native_build_failed")
    _require_regular(runner, maximum=16 * 1024 * 1024, category="native_build_failed")
    run_root.mkdir(parents=True, mode=0o700)
    rows: list[dict[str, Any]] = []
    for index, (case, expected) in enumerate(zip(cases, expected_fingerprints, strict=True)):
        case_root = run_root / f"case-{index + 1:02d}"
        home = case_root / "home"
        temporary = case_root / "tmp"
        case_root.mkdir(mode=0o700)
        home.mkdir(mode=0o700)
        temporary.mkdir(mode=0o700)
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(home),
            "TMPDIR": str(temporary),
            "LC_ALL": "C",
            "LANG": "C",
            "LD_LIBRARY_PATH": str(build_root),
            "OMP_NUM_THREADS": "4",
        }
        wall_started = time.perf_counter()
        try:
            process = subprocess.run(
                [str(runner)],
                cwd=case_root,
                env=env,
                input=_encode_case(case),
                capture_output=True,
                timeout=case_timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise QuestRuntimeError("native_run_failed") from error
        wall_seconds = time.perf_counter() - wall_started
        if process.returncode != 0 or process.stderr:
            raise QuestRuntimeError("native_run_failed")
        expected_amplitudes = 1 << (case["qubits"] if case["family"] == "state_vector_circuits" else 2 * case["qubits"])
        observed, simulation_seconds = _parse_runner_output(
            process.stdout,
            expected_amplitudes=expected_amplitudes,
        )
        if simulation_seconds > wall_seconds * 1.01 + 0.001:
            raise QuestRuntimeError("native_run_failed")
        rows.append(
            {
                "passed": observed == expected,
                "simulation_seconds": simulation_seconds,
                "host_wall_seconds": wall_seconds,
            }
        )
    return {
        "case_count": len(rows),
        "correct_case_count": sum(row["passed"] is True for row in rows),
        "runtime_seconds": sum(float(row["simulation_seconds"]) for row in rows),
        "host_wall_seconds": sum(float(row["host_wall_seconds"]) for row in rows),
        "fresh_process_per_case": True,
    }


def load_json(path: Path, *, maximum: int = 8 * 1024 * 1024) -> dict[str, Any]:
    _require_regular(path, maximum=maximum, category="workload_invalid")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise QuestRuntimeError("workload_invalid") from error
    if not isinstance(payload, dict):
        raise QuestRuntimeError("workload_invalid")
    return payload
