#!/usr/bin/env python3
"""Build one submitted Quantum ESPRESSO ylmr2 kernel with locked host support."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any

RUNTIME_DIR = Path(__file__).resolve().parent
VENDOR = RUNTIME_DIR.parent
PACKAGE = VENDOR.parent.parent
ROOT = Path(os.environ.get("ACCELBENCH_ROOT", str(PACKAGE.parents[2]))).resolve()
def _load_local_archive() -> Any:
    """Load the runtime-local archive intake without consulting ``sys.path``."""

    module_name = 'accelbench_qe_public_archive'
    spec = importlib.util.spec_from_file_location(module_name, RUNTIME_DIR / 'archive.py')
    if spec is None or spec.loader is None:
        raise RuntimeError('archive_module_unavailable')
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


_ARCHIVE = _load_local_archive()
ArchiveLimits = _ARCHIVE.ArchiveLimits
ArchiveRejected = _ARCHIVE.ArchiveRejected
SecureArchiveIntake = _ARCHIVE.SecureArchiveIntake
SubmissionLayoutPolicy = _ARCHIVE.SubmissionLayoutPolicy

SOURCE_ROOT = VENDOR / "upstream"
OUTPUT_ROOT = ROOT / "workspace/qe_cpu/native-overlay"
EDITABLE_PATH = "upflib/ylmr2.f90"
WORKSPACE = PACKAGE / "environment/workspace"
STARTER = WORKSPACE / EDITABLE_PATH
DRIVER = VENDOR / "qe_ylmr2_driver.f90"
SUPPORT = VENDOR / "upf_support.f90"
DRIVER_SHA256 = "sha256:53c9cef92220ff779c5215102d793478d7b9fd7b19dbf20a35479db690baabde"
SUPPORT_SHA256 = "sha256:65cbfd53138dfcf399cdf925094a2e5badc8eb3629d0793c199bfc4dd661f211"
COMPILE_FLAGS = (
    "-O3",
    "-cpp",
    "-std=f2008",
    "-march=x86-64-v3",
    "-fno-math-errno",
    "-pipe",
)


class OverlayBuildError(RuntimeError):
    """Finite fail-closed native build category."""


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    return f"sha256:{value.hexdigest()}"


def _module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise OverlayBuildError("native_surface_validator_unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _has_symlink_boundary(path: Path) -> bool:
    current = Path(path.absolute().anchor or "/")
    for part in path.absolute().parts[1:]:
        current /= part
        if current.exists() and current.is_symlink():
            return True
    return False


def _workspace_path(root: Path, path: Path) -> Path:
    candidate = (path if path.is_absolute() else root / path).absolute()
    if _has_symlink_boundary(candidate):
        raise OverlayBuildError("output_symlink_boundary")
    try:
        candidate.resolve(strict=False).relative_to((root / "workspace").resolve())
    except (OSError, ValueError) as error:
        raise OverlayBuildError("output_outside_workspace") from error
    return candidate


def _regular_files(root: Path) -> set[str]:
    observed: set[str] = set()
    for path in root.rglob("*"):
        metadata = path.lstat()
        if stat.S_ISDIR(metadata.st_mode):
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise OverlayBuildError("submission_member_invalid")
        observed.add(path.relative_to(root).as_posix())
    return observed


def _accept_submission(archive: Path, run_root: Path) -> tuple[Path, str]:
    intake = SecureArchiveIntake(
        run_root / "intake/submission",
        limits=ArchiveLimits(
            max_archive_bytes=1024 * 1024,
            max_unpacked_bytes=1024 * 1024,
            max_file_bytes=512 * 1024,
            max_members=1,
            max_compression_ratio=100.0,
            max_staged_submissions=4,
        ),
        layout_policy=SubmissionLayoutPolicy(
            protected_paths=("tests", "judge", "private", "baseline", "task.toml", ".git"),
            editable_roots=(EDITABLE_PATH,),
        ),
    )
    try:
        stored = intake.accept(archive)
    except (ArchiveRejected, OSError, ValueError) as error:
        raise OverlayBuildError("submission_archive_rejected") from error
    if stored.file_count != 1 or _regular_files(stored.extracted_root) != {EDITABLE_PATH}:
        intake.discard(stored)
        raise OverlayBuildError("submission_editable_surface_mismatch")
    destination = run_root / "submission"
    os.replace(stored.extracted_root, destination)
    return destination / EDITABLE_PATH, stored.archive_digest


def _write_pristine_archive(root: Path, archive: Path) -> None:
    source = STARTER
    if not source.is_file() or _has_symlink_boundary(source):
        raise OverlayBuildError("starter_source_unavailable")
    with tarfile.open(archive, "w:gz") as output:
        output.add(source, arcname=EDITABLE_PATH, recursive=False)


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


def _compile(
    compiler: str,
    build_root: Path,
    support: Path,
    driver: Path,
    editable: Path,
    binary: Path,
    environment: dict[str, str],
    *,
    reference: bool,
) -> float:
    command = [compiler, *COMPILE_FLAGS]
    if reference:
        command.append("-DUSE_QE_REFERENCE")
    command.extend([str(support), str(driver)])
    if not reference:
        command.append(str(editable))
    command.extend(["-o", str(binary)])
    started = time.perf_counter()
    try:
        process = subprocess.run(
            command,
            cwd=build_root,
            env=environment,
            capture_output=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OverlayBuildError("native_overlay_command_failed") from error
    elapsed = time.perf_counter() - started
    combined = process.stdout + process.stderr
    log = build_root / f"{binary.name}.build.log"
    if len(combined) <= 4 * 1024 * 1024:
        log.write_bytes(combined)
        log.chmod(0o600)
    if process.returncode != 0 or len(combined) > 4 * 1024 * 1024:
        raise OverlayBuildError("native_overlay_command_failed")
    try:
        metadata = binary.lstat()
    except OSError as error:
        raise OverlayBuildError("native_build_artifact_invalid") from error
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 32 * 1024 * 1024:
        raise OverlayBuildError("native_build_artifact_invalid")
    binary.chmod(0o500)
    return elapsed


def prepare(
    root: Path,
    *,
    source_root: Path,
    output_root: Path,
    submission_archive: Path | None,
    pristine_submission: bool,
) -> tuple[int, dict[str, Any]]:
    root = root.absolute()
    source_root = source_root.absolute()
    output_root = _workspace_path(root, output_root)
    output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    validator = _module(RUNTIME_DIR / "verify_native_surface.py", "qe_surface_validator")
    surface = validator.validate_source(root, source_root)
    if surface.get("errors"):
        raise OverlayBuildError("source_identity_mismatch")
    if (
        _digest(root / DRIVER.relative_to(ROOT)) != DRIVER_SHA256
        or _digest(root / SUPPORT.relative_to(ROOT)) != SUPPORT_SHA256
    ):
        raise OverlayBuildError("native_build_support_unavailable")

    run_id = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{os.getpid()}"
    run_root = output_root / run_id
    run_root.mkdir(mode=0o700)
    if pristine_submission:
        if submission_archive is not None:
            raise OverlayBuildError("submission_mode_invalid")
        host = run_root / "host"
        host.mkdir(mode=0o700)
        submission_archive = host / "pristine-submission.tar.gz"
        _write_pristine_archive(root, submission_archive)
        submission_mode = "pristine_reference"
    elif submission_archive is None:
        raise OverlayBuildError("submission_archive_required")
    else:
        submission_mode = "participant_archive"

    submitted_source, submission_digest = _accept_submission(submission_archive, run_root)
    build_root = run_root / "build"
    source_tree = build_root / "source"
    editable = source_tree / EDITABLE_PATH
    editable.parent.mkdir(parents=True, mode=0o700)
    shutil.copyfile(submitted_source, editable)
    support = build_root / "upf_support.f90"
    shutil.copyfile(root / SUPPORT.relative_to(ROOT), support)
    driver = build_root / "qe_ylmr2_driver.f90"
    shutil.copyfile(root / DRIVER.relative_to(ROOT), driver)
    for path in (editable, support, driver):
        path.chmod(0o400)

    compiler = shutil.which("gfortran", path="/usr/bin:/bin")
    if compiler is None:
        raise OverlayBuildError("native_build_tool_unavailable")
    home = run_root / "home"
    temporary = run_root / "tmp"
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    environment = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "LC_ALL": "C",
        "LANG": "C",
    }
    participant_binary = build_root / "qe_ylmr2_participant"
    reference_binary = build_root / "qe_ylmr2_reference"
    participant_seconds = _compile(
        compiler, build_root, support, driver, editable, participant_binary, environment, reference=False
    )
    reference_seconds = _compile(
        compiler, build_root, support, driver, editable, reference_binary, environment, reference=True
    )
    report = {
        "schema_version": "accelbench.qe-native-overlay-build.v1",
        "slug": "qe_cpu",
        "status": "passed_local_overlay_build",
        "formal_status": "not_formal",
        "formal_evidence_eligible": False,
        "formal_counts_mutated": False,
        "submission_mode": submission_mode,
        "submission_archive_sha256": submission_digest,
        "submitted_source_sha256": _digest(editable),
        "source_revision": validator.UPSTREAM_REVISION,
        "source_tree": validator.UPSTREAM_TREE,
        "compile_flags": list(COMPILE_FLAGS),
        "build_seconds": {
            "participant": participant_seconds,
            "trusted_reference": reference_seconds,
        },
        "participant_binary_sha256": _digest(participant_binary),
        "reference_binary_sha256": _digest(reference_binary),
        "artifacts": {
            "run_root": str(run_root.relative_to(root)),
            "participant_binary": str(participant_binary.relative_to(root)),
            "reference_binary": str(reference_binary.relative_to(root)),
        },
        "boundary": {
            "case_material_supplied_to_build_command": False,
            "exact_editable_file_count": 1,
            "editable_path": EDITABLE_PATH,
            "reference_backend_host_owned": True,
            "reference_includes_participant_source": False,
            "host_support_modules_locked": True,
            "full_qe_build_claimed": False,
            "competition_payload_used": False,
            "pseudopotential_used": False,
            "fft_blas_mpi_gpu_runtime_used": False,
        },
    }
    _write_json(run_root / "build-report.json", report)
    _write_json(
        output_root / "latest.json",
        {
            "schema_version": "accelbench.qe-native-overlay-pointer.v1",
            "slug": "qe_cpu",
            "status": report["status"],
            "formal_counts_mutated": False,
            "report_path": str((run_root / "build-report.json").relative_to(root)),
        },
    )
    return 0, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--source-root", type=Path, default=SOURCE_ROOT)
    parser.add_argument("--output-root", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--submission-archive", type=Path)
    parser.add_argument("--pristine", action="store_true")
    args = parser.parse_args()
    try:
        _, report = prepare(
            args.root,
            source_root=args.source_root,
            output_root=args.output_root,
            submission_archive=args.submission_archive,
            pristine_submission=args.pristine,
        )
    except OverlayBuildError as error:
        print(json.dumps({"status": "blocked", "error_category": str(error)}, sort_keys=True))
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
