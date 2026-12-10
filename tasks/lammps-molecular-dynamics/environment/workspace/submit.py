#!/usr/bin/env python3
from __future__ import annotations

import os
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "submission.tar.gz"
MEMBERS = ("lammps", "build_and_run.sh", "workloads")

if OUTPUT.exists():
    OUTPUT.unlink()
with tarfile.open(OUTPUT, "w:gz", format=tarfile.PAX_FORMAT) as archive:
    for member in MEMBERS:
        path = ROOT / member
        if not path.exists() or path.is_symlink():
            raise SystemExit(f"required submission member missing: {member}")
        archive.add(path, arcname=member, recursive=True)
os.chmod(OUTPUT, 0o600)
print(OUTPUT)

