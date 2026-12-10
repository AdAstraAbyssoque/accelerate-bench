#!/usr/bin/env python3
"""Archive-only public judge for the active PAC2020-derived NUFFT task."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import resource
import signal
import stat
import struct
import subprocess
import tarfile
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
WORKSPACE = SCRIPT_DIR.parent / "workspace"
FIXTURE = WORKSPACE / "public_fixture.json"
HEADER = WORKSPACE / "include" / "nufft_preprocess.h"
DRIVER = SCRIPT_DIR / "driver.cpp"
ALLOWED_NAME = "src/nufft_preprocess.cpp"
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_UNPACKED_BYTES = 16 * 1024 * 1024
MAX_SOURCE_BYTES = 256 * 1024
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
MAX_FILES = 1
MAX_COMPRESSION_RATIO = 100.0
COMPILE_TIMEOUT_SECONDS = 60
CASE_TIMEOUT_SECONDS = 15
INPUT_MAGIC = b"IANUFFT1"
OUTPUT_MAGIC = b"IAOUT001"
INV_TWO_PI = 0.15915494309189533576888376337251436203445964574046
MASK64 = (1 << 64) - 1
FAMILIES = frozenset({"uniform_periodic", "clustered", "boundary_anisotropic"})
ERRORS = frozenset(
    {
        "archive_missing",
        "archive_too_large",
        "archive_file_count_rejected",
        "archive_member_rejected",
        "archive_unpacked_size_rejected",
        "archive_compression_ratio_rejected",
        "archive_format_rejected",
        "archive_changed_during_read",
        "source_missing",
        "public_fixture_unavailable",
        "public_fixture_schema_rejected",
        "public_build_failed",
        "public_evaluation_failed",
        "participant_process_group_not_drained",
        "correctness_mismatch",
    }
)


class SplitMix64:
    def __init__(self, seed: int) -> None:
        self.state = seed & MASK64

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & MASK64
        return (value ^ (value >> 31)) & MASK64

    def uniform(self) -> float:
        return (self.next_u64() >> 11) * (1.0 / (1 << 53))


def _result(**fields: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema": "accelbench.public-result.v2",
        "schema_version": "accelbench.verifier.v1",
        "task": "pac2020_nufft_cpu",
        "metric_source": "public_oj",
        "profile": "public",
        "formal_status": "certification_pending",
        "correct": False,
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
        "correctness_reward": 0.0,
        "reward": 0.0,
        "error_category": None,
        "error_code": None,
        "failure_reason": "",
        "metric_integrity_note": "public_runtime_only",
        "hint": None,
        "public_note": (
            "Public-safe judge response: hidden case details, reference outputs, "
            "and verifier logs are not returned."
        ),
        "submission_digest": None,
        "diagnostics": None,
    }
    value.update(fields)
    # Normalize the public response after applying fields so no participant
    # supplied value can become a leaderboard metric or select a baseline.
    correct = value.get("correct") is True
    value["schema_version"] = "accelbench.verifier.v1"
    value["task"] = "pac2020_nufft_cpu"
    value["metric_source"] = "public_oj"
    value["formal_status"] = "certification_pending"
    value["correctness_reward"] = 1.0 if correct else 0.0
    value["baseline_seconds"] = None
    value["baseline_runtime_seconds"] = None
    value["speedup"] = None
    value["reward"] = 0.0
    value["metric_integrity_note"] = "public_runtime_only" if correct else "correctness_failed"
    value["deterministic_replay_passed"] = correct
    value["correct_case_count"] = value.get("case_count", 0) if correct else 0
    value["failure_reason"] = "" if correct else str(value.get("error_category") or "")
    value["error_code"] = None if correct else value.get("error_category")
    value["submitted_runtime_seconds"] = value.get("runtime_seconds")
    return value


def _freeze(source: Path, destination: Path) -> tuple[int, str]:
    try:
        descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise ValueError("archive_missing") from error
    size = 0
    digest = hashlib.sha256()
    try:
        with os.fdopen(descriptor, "rb") as input_file, destination.open("xb") as output:
            before = os.fstat(input_file.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("archive_missing")
            while chunk := input_file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES:
                    raise ValueError("archive_too_large")
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
            after = os.fstat(input_file.fileno())
            identity_before = (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
                before.st_ctime_ns,
            )
            identity_after = (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            )
            if identity_before != identity_after:
                raise ValueError("archive_changed_during_read")
    except OSError as error:
        raise ValueError("archive_format_rejected") from error
    if size == 0:
        raise ValueError("archive_missing")
    return size, f"sha256:{digest.hexdigest()}"


def _extract(archive_path: Path, destination: Path) -> tuple[Path, str]:
    frozen = destination / ".frozen-archive.bin"
    archive_size, digest = _freeze(archive_path, frozen)
    try:
        with tarfile.open(frozen, "r:*") as archive:
            members = archive.getmembers()
            if len(members) != 1 or len(members) > MAX_FILES:
                raise ValueError("archive_file_count_rejected")
            member = members[0]
            normalized = Path(member.name).as_posix()
            canonical = unicodedata.normalize("NFKC", normalized).casefold()
            if (
                not member.name
                or "\x00" in member.name
                or "\\" in member.name
                or Path(member.name).is_absolute()
                or ".." in Path(member.name).parts
                or normalized != ALLOWED_NAME
                or canonical != ALLOWED_NAME.casefold()
                or not member.isfile()
                or member.mode & 0o7000
            ):
                raise ValueError("archive_member_rejected")
            if member.size <= 0 or member.size > min(MAX_SOURCE_BYTES, MAX_UNPACKED_BYTES):
                raise ValueError("archive_unpacked_size_rejected")
            if member.size > max(1, archive_size) * MAX_COMPRESSION_RATIO:
                raise ValueError("archive_compression_ratio_rejected")
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError("archive_member_rejected")
            source_dir = destination / "src"
            source_dir.mkdir(mode=0o700)
            target = source_dir / "nufft_preprocess.cpp"
            with stream, target.open("xb") as output:
                written = 0
                while chunk := stream.read(1024 * 1024):
                    written += len(chunk)
                    if written > MAX_SOURCE_BYTES:
                        raise ValueError("archive_unpacked_size_rejected")
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
                if written != member.size:
                    raise ValueError("archive_member_rejected")
            os.chmod(target, 0o400)
    except ValueError:
        raise
    except (OSError, tarfile.TarError) as error:
        raise ValueError("archive_format_rejected") from error
    finally:
        frozen.unlink(missing_ok=True)
    return destination / ALLOWED_NAME, digest


def _case_digest(case: dict[str, Any]) -> str:
    canonical = {key: case[key] for key in sorted(case) if key not in {"case_id", "case_digest"}}
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _load_cases() -> list[dict[str, Any]]:
    try:
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("public_fixture_unavailable") from error
    cases = payload.get("cases")
    if (
        payload.get("schema_version") != "accelbench.pac2020-nufft-preprocess-public-fixture.v1"
        or payload.get("profile") != "public"
        or payload.get("generator") != "splitmix64-coordinate-families-v1"
        or payload.get("case_digest_algorithm")
        != "sha256(canonical_case_spec_without_case_id_or_case_digest)"
        or not isinstance(cases, list)
        or len(cases) != 6
    ):
        raise ValueError("public_fixture_schema_rejected")
    identifiers: set[str] = set()
    digests: set[str] = set()
    family_counts = {family: 0 for family in FAMILIES}
    for case in cases:
        if not isinstance(case, dict) or set(case) != {
            "case_id",
            "family",
            "seed",
            "ndim",
            "npoints",
            "bins_per_dimension",
        }:
            raise ValueError("public_fixture_schema_rejected")
        case_id = case["case_id"]
        family = case["family"]
        if (
            not isinstance(case_id, str)
            or case_id in identifiers
            or family not in FAMILIES
            or not isinstance(case["seed"], int)
            or isinstance(case["seed"], bool)
            or not 0 <= case["seed"] <= MASK64
            or case["ndim"] not in {1, 2, 3}
            or not isinstance(case["npoints"], int)
            or isinstance(case["npoints"], bool)
            or not 64 <= case["npoints"] <= 10000
            or not isinstance(case["bins_per_dimension"], int)
            or isinstance(case["bins_per_dimension"], bool)
            or not 2 <= case["bins_per_dimension"] <= 128
        ):
            raise ValueError("public_fixture_schema_rejected")
        digest = _case_digest(case)
        if digest in digests:
            raise ValueError("public_fixture_schema_rejected")
        identifiers.add(case_id)
        digests.add(digest)
        family_counts[family] += 1
    if set(family_counts.values()) != {2}:
        raise ValueError("public_fixture_schema_rejected")
    return cases


def _coordinates(case: dict[str, Any]) -> list[float]:
    rng = SplitMix64(case["seed"])
    ndim = case["ndim"]
    family = case["family"]
    coordinates: list[float] = []
    centers = [(-0.71 + 0.61 * dimension) * math.pi for dimension in range(ndim)]
    boundary = (-math.pi + 1.0e-7, math.pi - 2.0e-7, -1.0e-6, 1.0e-6, 0.5 * math.pi)
    for point in range(case["npoints"]):
        for dimension in range(ndim):
            periodic_shift = float(int(rng.next_u64() % 9) - 4) * (2.0 * math.pi)
            if family == "uniform_periodic":
                value = (2.0 * rng.uniform() - 1.0) * math.pi + periodic_shift
            elif family == "clustered":
                cluster = -1.0 if (point + dimension) % 3 else 1.0
                noise = sum(rng.uniform() for _ in range(6)) - 3.0
                value = cluster * centers[dimension] + noise * 0.075 * math.pi + periodic_shift
            else:
                if dimension == 0:
                    value = boundary[(point + int(rng.next_u64() % len(boundary))) % len(boundary)]
                else:
                    noise = sum(rng.uniform() for _ in range(4)) - 2.0
                    value = (0.125 * dimension * math.pi) + noise * 0.01 * math.pi
                value += periodic_shift
            if not math.isfinite(value):
                raise ValueError("public_fixture_schema_rejected")
            coordinates.append(value)
    return coordinates


def _point_bin(coordinates: list[float], point: int, ndim: int, bins: int) -> int:
    linear = 0
    stride = 1
    for dimension in range(ndim):
        shifted = coordinates[point * ndim + dimension] * INV_TWO_PI + 0.5
        unit = shifted - math.floor(shifted)
        component = int(unit * bins)
        if component >= bins:
            component = bins - 1
        linear += stride * component
        stride *= bins
    return linear


def _expected(case: dict[str, Any], coordinates: list[float]) -> tuple[list[int], list[int]]:
    ndim = case["ndim"]
    npoints = case["npoints"]
    bins = case["bins_per_dimension"]
    bin_count = bins**ndim
    point_bins = [_point_bin(coordinates, point, ndim, bins) for point in range(npoints)]
    permutation = sorted(range(npoints), key=lambda point: (point_bins[point], point))
    offsets = [0] * (bin_count + 1)
    for bin_id in point_bins:
        offsets[bin_id + 1] += 1
    for bin_id in range(bin_count):
        offsets[bin_id + 1] += offsets[bin_id]
    return permutation, offsets


def _input(case: dict[str, Any], coordinates: list[float]) -> bytes:
    header = struct.pack(
        "<8sIIQ",
        INPUT_MAGIC,
        case["ndim"],
        case["bins_per_dimension"],
        case["npoints"],
    )
    return header + struct.pack(f"<{len(coordinates)}d", *coordinates)


def _limits(cpu_seconds: int, file_bytes: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (file_bytes, file_bytes))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))


def _terminate(process: subprocess.Popen[bytes]) -> None:
    # Kill the entire process group even when the direct parent already
    # exited. A malicious parent must not leave a stdout-holding or computing
    # descendant behind and turn early exit into a timing bypass.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=2)


def _group_has_members(process_group_id: int) -> bool:
    """Fail closed if a participant descendant survives its case process."""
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
            # fields[0] is state; fields[2] is process group (procfs field 5).
            if len(fields) >= 3 and int(fields[2]) == process_group_id and fields[0] != "Z":
                return True
        except (OSError, UnicodeDecodeError, ValueError):
            continue
    return False


def _build(source: Path, root: Path) -> Path:
    build = root / "build"
    build.mkdir(mode=0o700)
    stdout = build / "stdout"
    stderr = build / "stderr"
    binary = build / "candidate"
    command = [
        "g++",
        "-std=c++20",
        "-O2",
        "-DNDEBUG",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-I",
        str(HEADER.parent),
        str(DRIVER),
        str(source),
        "-o",
        str(binary),
    ]
    with stdout.open("xb") as stdout_file, stderr.open("xb") as stderr_file:
        process: subprocess.Popen[bytes] | None = None
        try:
            process = subprocess.Popen(
                command,
                cwd=build,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C"},
                stdin=subprocess.DEVNULL,
                stdout=stdout_file,
                stderr=stderr_file,
                start_new_session=True,
                preexec_fn=lambda: _limits(COMPILE_TIMEOUT_SECONDS + 1, 32 * 1024 * 1024),
            )
            process.wait(timeout=COMPILE_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired) as error:
            if process is not None:
                _terminate(process)
            raise ValueError("public_build_failed") from error
        else:
            if process is None:
                raise ValueError("public_build_failed")
            group_alive = _group_has_members(process.pid)
            _terminate(process)
            if group_alive:
                raise ValueError("participant_process_group_not_drained")
    if process is None:
        raise ValueError("public_build_failed")
    if process.returncode != 0 or not binary.is_file() or binary.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("public_build_failed")
    os.chmod(binary, 0o500)
    return binary


def _run_case(binary: Path, case: dict[str, Any], root: Path) -> tuple[bool, float]:
    coordinates = _coordinates(case)
    expected_indices, expected_offsets = _expected(case, coordinates)
    case_root = root / case["case_id"]
    case_root.mkdir(mode=0o700)
    home = case_root / "home"
    temporary = case_root / "tmp"
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    stdout = case_root / "stdout"
    stderr = case_root / "stderr"
    request = _input(case, coordinates)
    started = time.monotonic()
    with stdout.open("xb") as stdout_file, stderr.open("xb") as stderr_file:
        process: subprocess.Popen[bytes] | None = None
        try:
            process = subprocess.Popen(
                [str(binary)],
                cwd=case_root,
                env={
                    "PATH": "/usr/bin:/bin",
                    "HOME": str(home),
                    "TMPDIR": str(temporary),
                    "LC_ALL": "C",
                    "LANG": "C",
                },
                stdin=subprocess.PIPE,
                stdout=stdout_file,
                stderr=stderr_file,
                start_new_session=True,
                preexec_fn=lambda: _limits(CASE_TIMEOUT_SECONDS + 1, MAX_OUTPUT_BYTES),
            )
            process.communicate(input=request, timeout=CASE_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired) as error:
            if process is not None:
                _terminate(process)
            raise ValueError("public_evaluation_failed") from error
        else:
            if process is None:
                raise ValueError("public_evaluation_failed")
            group_alive = _group_has_members(process.pid)
            _terminate(process)
            if group_alive:
                raise ValueError("participant_process_group_not_drained")
    elapsed = time.monotonic() - started
    try:
        raw = stdout.read_bytes()
    except OSError as error:
        raise ValueError("public_evaluation_failed") from error
    npoints = case["npoints"]
    bin_count = case["bins_per_dimension"] ** case["ndim"]
    expected_size = struct.calcsize("<8sQQ") + 8 * npoints + 8 * (bin_count + 1)
    if process.returncode != 0 or len(raw) != expected_size or len(raw) > MAX_OUTPUT_BYTES:
        return False, elapsed
    try:
        magic, output_points, output_bins = struct.unpack_from("<8sQQ", raw, 0)
        if magic != OUTPUT_MAGIC or output_points != npoints or output_bins != bin_count:
            return False, elapsed
        offset = struct.calcsize("<8sQQ")
        indices = list(struct.unpack_from(f"<{npoints}Q", raw, offset))
        offset += 8 * npoints
        offsets = list(struct.unpack_from(f"<{bin_count + 1}Q", raw, offset))
    except (struct.error, OverflowError, MemoryError):
        return False, elapsed
    return indices == expected_indices and offsets == expected_offsets, elapsed


def submit_public(solution_archive: str | Path) -> dict[str, Any]:
    try:
        cases = _load_cases()
        with tempfile.TemporaryDirectory(prefix="pac2020-nufft-public-") as temporary:
            root = Path(temporary)
            source, submission_digest = _extract(Path(solution_archive), root)
            binary = _build(source, root)
            passed = 0
            runtime = 0.0
            for case in cases:
                correct, elapsed = _run_case(binary, case, root)
                runtime += elapsed
                passed += int(correct)
        if not math.isfinite(runtime) or runtime <= 0.0:
            raise ValueError("public_evaluation_failed")
        correct = passed == len(cases)
        return _result(
            correct=correct,
            case_count=len(cases),
            unique_case_count=len(cases),
            case_family_count=len(FAMILIES),
            runtime_seconds=runtime,
            reward=0.0,
            error_category=None if correct else "correctness_mismatch",
            hint=(
                "six generated NUFFT preprocessing smoke cases passed; hidden "
                "workload, baseline, and formal score remain unavailable"
                if correct
                else None
            ),
            submission_digest=submission_digest,
            diagnostics={
                "passed_case_count": passed,
                "family_count": len(FAMILIES),
                "dimensions": [1, 2, 3],
                "timing_scope": "fresh_untrusted_process_per_case_diagnostic_only",
            },
        )
    except ValueError as error:
        category = str(error)
        return _result(error_category=category if category in ERRORS else "public_evaluation_failed")
    except Exception:
        return _result(error_category="public_evaluation_failed")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("solution_archive", type=Path)
    args = parser.parse_args()
    result = submit_public(args.solution_archive)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["correct"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
