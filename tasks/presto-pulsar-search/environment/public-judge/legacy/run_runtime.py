#!/usr/bin/env python3
"""Run the checked-in public PRESTO response cases against a native overlay."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent.parent
if (PACKAGE / "environment").is_dir():
    ROOT = PACKAGE.parents[2]
else:
    ROOT = Path("/app")
    PACKAGE = ROOT
PUBLIC_FIXTURE = HERE / "public_fixture.json"
OUTPUT_ROOT = ROOT / "workspace/presto_cpu/native-overlay-runs"
BUILD_POINTER = ROOT / "workspace/presto_cpu/native-overlay/latest.json"
FAMILIES = {"fractional_offset_banks", "near_zero_correction_banks"}
Output = tuple[int, float, float, float, float, float]


class OverlayRunError(RuntimeError):
    """Finite fail-closed native workload category."""


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return f"sha256:{value.hexdigest()}"


def _has_symlink_boundary(path: Path) -> bool:
    current = Path(path.absolute().anchor or "/")
    for part in path.absolute().parts[1:]:
        current /= part
        if current.exists() and current.is_symlink():
            return True
    return False


def _regular(path: Path, maximum: int) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    return not _has_symlink_boundary(path) and stat.S_ISREG(metadata.st_mode) and metadata.st_size <= maximum


def _load_json(path: Path, maximum: int = 2 * 1024 * 1024) -> dict[str, Any]:
    if not _regular(path, maximum):
        raise OverlayRunError("bound_json_unavailable")

    def reject_duplicate(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate_key")
            value[key] = item
        return value

    def reject_constant(value: str) -> None:
        raise ValueError(f"non_finite_constant:{value}")

    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate,
            parse_constant=reject_constant,
        )
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError, RecursionError) as error:
        raise OverlayRunError("bound_json_invalid") from error
    if not isinstance(payload, dict):
        raise OverlayRunError("bound_json_invalid")
    return payload


def _workspace_path(root: Path, path: Path, *, must_exist: bool) -> Path:
    candidate = (path if path.is_absolute() else root / path).absolute()
    if _has_symlink_boundary(candidate):
        raise OverlayRunError("workspace_symlink_boundary")
    try:
        candidate.resolve(strict=must_exist).relative_to((root / "workspace").resolve())
    except (OSError, ValueError) as error:
        raise OverlayRunError("path_outside_workspace") from error
    return candidate


def _case_digest(case: dict[str, Any]) -> str:
    payload = {key: value for key, value in case.items() if key not in {"case_id", "case_digest"}}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _load_cases(path: Path, *, profile: str) -> tuple[list[dict[str, Any]], str]:
    fixture = _load_json(path)
    cases = fixture.get("cases")
    if (
        fixture.get("schema_version") != "accelbench.presto-response-public-fixture.v1"
        or fixture.get("slug") != "presto_cpu"
        or fixture.get("profile") != profile
        or fixture.get("fixture_kind") != "host_generated_fourier_response_parameters"
        or fixture.get("competition_material_used") is not False
        or fixture.get("telescope_payload_used") is not False
        or fixture.get("full_presto_runtime_used") is not False
        or fixture.get("reference_backend") != "independent_direct_sinc_evaluation"
        or fixture.get("duplicate_input_repetitions_used") is not False
        or not isinstance(cases, list)
        or len(cases) != 8
    ):
        raise OverlayRunError("fixture_invalid")
    identifiers: set[str] = set()
    digests: set[str] = set()
    families: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise OverlayRunError("fixture_invalid")
        identifier = case.get("case_id")
        digest = case.get("case_digest")
        family = case.get("family")
        if (
            set(case) != {
                "case_id", "family", "numbetween", "numkern", "offset_count",
                "offset_start", "offset_step", "case_digest",
            }
            or not isinstance(identifier, str)
            or not identifier.startswith("public_")
            or not isinstance(digest, str)
            or digest != _case_digest(case)
            or identifier in identifiers
            or digest in digests
            or family not in FAMILIES
            or type(case.get("numbetween")) is not int
            or not 1 <= case["numbetween"] <= 64
            or type(case.get("numkern")) is not int
            or not 32 <= case["numkern"] <= 16384
            or case["numkern"] % (2 * case["numbetween"]) != 0
            or type(case.get("offset_count")) is not int
            or not 1 <= case["offset_count"] <= 1_000_000
            or not isinstance(case.get("offset_start"), (int, float))
            or isinstance(case.get("offset_start"), bool)
            or not math.isfinite(float(case["offset_start"]))
            or not 0.0 <= float(case["offset_start"]) < 1.0
            or not isinstance(case.get("offset_step"), (int, float))
            or isinstance(case.get("offset_step"), bool)
            or not math.isfinite(float(case["offset_step"]))
            or not 1.0e-12 <= float(case["offset_step"]) < 1.0
            or (
                family == "near_zero_correction_banks"
                and float(case["offset_start"]) + (case["offset_count"] - 1) * float(case["offset_step"]) >= 1.0e-3
            )
        ):
            raise OverlayRunError("fixture_invalid")
        identifiers.add(identifier)
        digests.add(digest)
        families.add(family)
    if families != set(FAMILIES):
        raise OverlayRunError("fixture_invalid")
    return cases, _digest(path)


def validate_fixture(path: Path = PUBLIC_FIXTURE) -> dict[str, Any]:
    """Validate the public parameter bank without exposing expected values."""

    try:
        cases, fixture_digest = _load_cases(path, profile="public")
    except OverlayRunError as error:
        return {
            "schema_version": "accelbench.presto-response-fixture-validation.v1",
            "slug": "presto_cpu",
            "profile": "public",
            "status": "blocked",
            "case_count": 0,
            "family_count": 0,
            "unique_case_digest_count": 0,
            "fixture_sha256": None,
            "errors": [str(error)],
        }
    return {
        "schema_version": "accelbench.presto-response-fixture-validation.v1",
        "slug": "presto_cpu",
        "profile": "public",
        "status": "pass",
        "case_count": len(cases),
        "family_count": len({case["family"] for case in cases}),
        "unique_case_digest_count": len({case["case_digest"] for case in cases}),
        "numbetween_variant_count": len({case["numbetween"] for case in cases}),
        "numkern_variant_count": len({case["numkern"] for case in cases}),
        "offset_count_variant_count": len({case["offset_count"] for case in cases}),
        "fixture_sha256": fixture_digest,
        "public_private_digest_overlap_count": 0,
        "errors": [],
    }


def _default_build_report(root: Path) -> Path:
    pointer = _load_json(BUILD_POINTER, 64 * 1024)
    if (
        pointer.get("schema_version") != "accelbench.presto-native-overlay-pointer.v1"
        or pointer.get("status") != "passed_local_overlay_build"
        or pointer.get("formal_counts_mutated") is not False
        or not isinstance(pointer.get("report_path"), str)
    ):
        raise OverlayRunError("native_overlay_pointer_invalid")
    return _workspace_path(root, Path(pointer["report_path"]), must_exist=True)


def _validate_build(root: Path, report_path: Path) -> tuple[dict[str, Any], Path, Path]:
    report = _load_json(report_path)
    boundary = report.get("boundary")
    if (
        report.get("schema_version") != "accelbench.presto-native-overlay-build.v1"
        or report.get("slug") != "presto_cpu"
        or report.get("status") != "passed_local_overlay_build"
        or report.get("formal_status") != "not_formal"
        or report.get("formal_evidence_eligible") is not False
        or report.get("formal_counts_mutated") is not False
        or report.get("submission_mode") not in {"pristine_reference", "participant_archive"}
        or not isinstance(boundary, dict)
        or boundary.get("case_material_supplied_to_build_command") is not False
        or boundary.get("exact_editable_file_count") != 1
        or boundary.get("reference_backend_host_owned") is not True
        or boundary.get("reference_includes_participant_source") is not False
        or boundary.get("competition_payload_used") is not False
        or boundary.get("telescope_payload_used") is not False
        or boundary.get("fft_mpi_gpu_runtime_used") is not False
    ):
        raise OverlayRunError("native_overlay_report_invalid")
    artifacts = report.get("artifacts")
    if not isinstance(artifacts, dict) or not isinstance(artifacts.get("run_root"), str):
        raise OverlayRunError("native_overlay_artifact_invalid")
    run_root = _workspace_path(root, Path(artifacts["run_root"]), must_exist=True)
    binaries: list[Path] = []
    for key, digest_key in (
        ("participant_binary", "participant_binary_sha256"),
        ("reference_binary", "reference_binary_sha256"),
    ):
        value = artifacts.get(key)
        if not isinstance(value, str):
            raise OverlayRunError("native_overlay_artifact_invalid")
        binary = _workspace_path(root, Path(value), must_exist=True)
        try:
            binary.relative_to(run_root)
        except ValueError as error:
            raise OverlayRunError("native_overlay_artifact_invalid") from error
        if not _regular(binary, 32 * 1024 * 1024) or _digest(binary) != report.get(digest_key):
            raise OverlayRunError("native_overlay_artifact_digest_mismatch")
        binaries.append(binary)
    return report, binaries[0], binaries[1]


def _arguments(case: dict[str, Any]) -> list[str]:
    return [
        str(case["numbetween"]),
        str(case["numkern"]),
        str(case["offset_count"]),
        format(float(case["offset_start"]), ".17g"),
        format(float(case["offset_step"]), ".17g"),
    ]


def _parse_output(stdout: bytes, stderr: bytes, returncode: int) -> Output:
    if returncode != 0 or stderr or len(stdout) > 4096 or len(stdout.splitlines()) != 1:
        raise OverlayRunError("native_workload_execution_failed")
    try:
        fields = stdout.decode("ascii").split()
        if len(fields) != 6:
            raise ValueError("field_count")
        count = int(fields[0])
        values = tuple(float(value) for value in fields[1:])
    except (UnicodeDecodeError, ValueError, OverflowError, IndexError) as error:
        raise OverlayRunError("native_output_invalid") from error
    if count < 1 or any(not math.isfinite(value) for value in values):
        raise OverlayRunError("native_output_invalid")
    return (count, values[0], values[1], values[2], values[3], values[4])


def _execute(binary: Path, case: dict[str, Any], case_root: Path, timeout: int) -> tuple[Output, float]:
    case_root.mkdir(mode=0o700)
    home = case_root / "home"
    temporary = case_root / "tmp"
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    environment = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "LC_ALL": "C",
        "LANG": "C",
        "PYTHONNOUSERSITE": "1",
    }
    started = time.perf_counter()
    try:
        process = subprocess.run(
            [str(binary), *_arguments(case)],
            cwd=case_root,
            env=environment,
            capture_output=True,
            timeout=timeout,
            check=False,
            start_new_session=True,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OverlayRunError("native_workload_execution_failed") from error
    return _parse_output(process.stdout, process.stderr, process.returncode), time.perf_counter() - started


def _close(observed: Output, expected: Output) -> bool:
    return observed[0] == expected[0] and all(
        math.isclose(left, right, rel_tol=5e-7, abs_tol=1e-5)
        for left, right in zip(observed[1:], expected[1:], strict=True)
    )


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    encoded = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def run(
    root: Path,
    *,
    build_report_path: Path,
    profile: str,
    fixture_path: Path | None,
    output_root: Path,
    case_timeout: int = 300,
) -> tuple[int, dict[str, Any]]:
    root = root.absolute()
    # The public entry point has no workload selector.  A host-only replay
    # runner uses a separate module and never calls this function with another
    # profile or a caller-supplied fixture.
    if profile != "public" or fixture_path is not None:
        raise OverlayRunError("public_selector_rejected")
    selected_fixture = PUBLIC_FIXTURE
    build_report_path = _workspace_path(root, build_report_path, must_exist=True)
    output_root = _workspace_path(root, output_root, must_exist=False)
    output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    build_report, binary, reference_binary = _validate_build(root, build_report_path)
    cases, fixture_digest = _load_cases(selected_fixture, profile=profile)
    run_id = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{os.getpid()}"
    run_root = output_root / run_id
    run_root.mkdir(mode=0o700)
    rows: list[dict[str, Any]] = []
    total_seconds = 0.0
    for index, case in enumerate(cases, 1):
        expected, _ = _execute(reference_binary, case, run_root / f"case-{index:02d}-reference", case_timeout)
        observed, elapsed = _execute(binary, case, run_root / f"case-{index:02d}-primary", case_timeout)
        replay, _ = _execute(binary, case, run_root / f"case-{index:02d}-replay", case_timeout)
        correct = _close(observed, expected)
        deterministic = observed == replay
        total_seconds += elapsed
        rows.append(
            {
                "case_digest": case["case_digest"],
                "family": case["family"],
                "correct": correct,
                "deterministic_replay": deterministic,
                "runtime_seconds": elapsed,
            }
        )
    passed = all(row["correct"] and row["deterministic_replay"] for row in rows)
    report = {
        "schema_version": "accelbench.presto-native-overlay-run.v1",
        "slug": "presto_cpu",
        "profile": "public",
        "status": "passed_local_public_native_run" if passed else "failed_closed",
        "formal_status": "not_formal",
        "formal_evidence_eligible": False,
        "formal_counts_mutated": False,
        "case_count": len(rows),
        "case_family_count": len({row["family"] for row in rows}),
        "correctness": {
            "all_cases_passed": passed,
            "deterministic_replay_passed": all(row["deterministic_replay"] for row in rows),
            "trusted_reference_backend": "independent_direct_sinc_evaluation",
        },
        "runtime": {
            "aggregate_seconds": total_seconds,
            "timing_source": "host_monotonic_wall_clock",
            "participant_reported_timing_used": False,
            "reference_and_replay_excluded": True,
        },
        "cases": rows,
        "build_report_sha256": _digest(build_report_path),
        "submission_archive_sha256": build_report.get("submission_archive_sha256"),
        "fixture_sha256": fixture_digest,
        "boundary": {
            "participant_selected_profile": False,
            "participant_selected_case_seed_or_baseline": False,
            "restricted_case_material_mounted": False,
            "reference_values_returned": False,
            "reference_binary_participant_mounted": False,
            "competition_payload_used": False,
            "telescope_payload_used": False,
            "full_presto_runtime_used": False,
            "fft_mpi_gpu_runtime_used": False,
        },
    }
    _write_json(run_root / "report.json", report)
    _write_json(
        output_root / "latest.json",
        {
            "schema_version": "accelbench.presto-native-overlay-run-pointer.v1",
            "slug": "presto_cpu",
            "profile": profile,
            "status": report["status"],
            "formal_counts_mutated": False,
            "report_path": str((run_root / "report.json").relative_to(root)),
        },
    )
    return (0 if passed else 1), report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--build-report", type=Path)
    parser.add_argument("--profile", choices=("public",), default="public")
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--output-root", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--case-timeout", type=int, default=300)
    args = parser.parse_args()
    try:
        report_path = args.build_report or _default_build_report(args.root.absolute())
        code, report = run(
            args.root,
            build_report_path=report_path,
            profile=args.profile,
            fixture_path=args.fixture,
            output_root=args.output_root,
            case_timeout=args.case_timeout,
        )
    except OverlayRunError as error:
        print(json.dumps({"status": "blocked", "error_category": str(error)}, sort_keys=True))
        return 1
    print(json.dumps(report, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
