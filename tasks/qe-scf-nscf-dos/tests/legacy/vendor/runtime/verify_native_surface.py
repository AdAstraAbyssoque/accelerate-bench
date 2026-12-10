#!/usr/bin/env python3
"""Verify the exact Quantum ESPRESSO 6.8 ylmr2 source and host surface."""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
import subprocess
import tarfile
from pathlib import Path
from typing import Any

RUNTIME_DIR = Path(__file__).resolve().parent
VENDOR = RUNTIME_DIR.parent
PACKAGE = VENDOR.parent.parent
ROOT = Path(__import__("os").environ.get("ACCELBENCH_ROOT", str(PACKAGE.parents[2]))).resolve()
UPSTREAM_URL = "https://github.com/QEF/q-e.git"
UPSTREAM_TAG = "qe-6.8"
UPSTREAM_TAG_OBJECT = "163724c8ec85cfe41611596a3d7954f03d90ce2d"
UPSTREAM_REVISION = "03a7fa640903173662b24e4c30e520c9beaba16d"
UPSTREAM_TREE = "e0a307b324775f6d1ff3287e0f3dcb412dfccbdb"
EDITABLE_PATH = "upflib/ylmr2.f90"
LOCKED_FILES = {
    EDITABLE_PATH: ("aa1d87f939e177481e2fa47f73af3695e5ed66c6", "b66a8b4db439829adb0db09d54889714ee9a10eafb165dd6eb82d2cf317c44cb"),
    "License": ("5b6e7c66c276e7610d4a73c70ec1a1f7c1003259", "204d8eff92f95aac4df6c8122bc1505f468f3a901e5a4cc08940e0ede1938994"),
    "README.md": ("700178c9e4228abdf3dab43770bfa60b7b32b645", "1c0ff888f51bdbf14fe41e1905d4b11dc1b32d58e208ac0d70f3d56f51cea948"),
}
HOST_FILES = {
    "environment/vendor/upf_support.f90": "65cbfd53138dfcf399cdf925094a2e5badc8eb3629d0793c199bfc4dd661f211",
    "environment/vendor/qe_ylmr2_driver.f90": "53c9cef92220ff779c5215102d793478d7b9fd7b19dbf20a35479db690baabde",
}
SOURCE_ARCHIVE = VENDOR / "qe-6.8-ylmr2.tar.gz"
SOURCE_ARCHIVE_SHA256 = "sha256:3105c1d5990b9a3b08bf7969076b7271de2e23ed394c320e3ecf5927db29fe25"
ARCHIVE_FILES = {
    "qe-6.8/upflib/ylmr2.f90": "b66a8b4db439829adb0db09d54889714ee9a10eafb165dd6eb82d2cf317c44cb",
    "qe-6.8/License": "204d8eff92f95aac4df6c8122bc1505f468f3a901e5a4cc08940e0ede1938994",
    "qe-6.8/README.md": "1c0ff888f51bdbf14fe41e1905d4b11dc1b32d58e208ac0d70f3d56f51cea948",
}
ARCHIVE_DIRS = frozenset({"qe-6.8", "qe-6.8/upflib"})


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _regular(path: Path, maximum: int = 2 * 1024 * 1024) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(metadata.st_mode) and metadata.st_size <= maximum


def _package_paths(root: Path) -> tuple[Path, Path, Path]:
    root = root.absolute()
    package = root / "tasks/competition_hpc/qe_cpu_opt"
    if not package.is_dir():
        package = PACKAGE
    vendor = package / "environment/vendor"
    workspace = package / "environment/workspace"
    return package, vendor, workspace


def validate_source(root: Path, source_git: Path | None = None) -> dict[str, Any]:
    root = root.absolute()
    package, vendor, workspace = _package_paths(root)
    errors: list[str] = []
    if (
        not _regular(SOURCE_ARCHIVE, 4 * 1024 * 1024)
        or f"sha256:{_digest(SOURCE_ARCHIVE)}" != SOURCE_ARCHIVE_SHA256
    ):
        errors.append("source_archive_mismatch")
    observed: dict[str, dict[str, str | None]] = {}
    try:
        with tarfile.open(SOURCE_ARCHIVE, "r:gz") as archive:
            members = archive.getmembers()
            if len(members) != len(ARCHIVE_FILES) + len(ARCHIVE_DIRS):
                errors.append("source_archive_members_mismatch")
            for member in members:
                if member.isdir():
                    if (
                        member.name not in ARCHIVE_DIRS
                        or member.size != 0
                        or member.mode & 0o7000
                    ):
                        errors.append(f"source_archive_directory_invalid:{member.name}")
                    observed[member.name] = {"sha256": None}
                    continue
                stream = archive.extractfile(member) if member.isfile() else None
                digest_value = None
                if stream is not None:
                    with stream:
                        digest_value = hashlib.sha256(stream.read(4 * 1024 * 1024 + 1)).hexdigest()
                observed[member.name] = {"sha256": digest_value}
                if (
                    member.name not in ARCHIVE_FILES
                    or not member.isfile()
                    or member.mode & 0o7000
                    or digest_value != ARCHIVE_FILES.get(member.name)
                ):
                    errors.append(f"source_archive_member_invalid:{member.name}")
    except (OSError, tarfile.TarError):
        errors.append("source_archive_unreadable")
    if set(observed) != set(ARCHIVE_FILES) | set(ARCHIVE_DIRS):
        errors.append("source_archive_members_mismatch")

    tracked_copies = {
        EDITABLE_PATH: workspace / EDITABLE_PATH,
        "License": package / "LICENSE.upstream",
        "README.md": package / "README.upstream",
    }
    for relative, path in tracked_copies.items():
        if not _regular(path) or _digest(path) != LOCKED_FILES[relative][1]:
            errors.append(f"tracked_copy_mismatch:{relative}")
    for relative, expected_digest in HOST_FILES.items():
        path = package / relative
        if not _regular(path) or _digest(path) != expected_digest:
            errors.append(f"host_surface_mismatch:{relative}")
    return {
        "schema_version": "accelbench.qe-native-source-validation.v1",
        "slug": "qe_cpu",
        "status": "pass" if not errors else "blocked",
        "formal_status": "not_formal",
        "upstream_tag": UPSTREAM_TAG,
        "upstream_revision": UPSTREAM_REVISION,
        "upstream_tree": UPSTREAM_TREE,
        "origin": UPSTREAM_URL,
        "locked_files": observed,
        "errors": sorted(set(errors)),
        "competition_payload_used": False,
        "pseudopotential_used": False,
        "full_qe_runtime_used": False,
        "fft_blas_mpi_gpu_runtime_used": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--source-git", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    report = validate_source(args.root, args.source_git)
    print(json.dumps(report, sort_keys=True))
    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
