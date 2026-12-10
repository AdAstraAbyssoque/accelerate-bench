#!/usr/bin/env python3
"""Participant-visible public run: one real CFD case plus all 8 legacy cases."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path("/app")
ASSETS = ROOT / "public_assets"


def run(command: list[str], cwd: Path, timeout: int = 600) -> tuple[str, float]:
    started = time.monotonic()
    result = subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=timeout,
                            env={**os.environ, "WM_PROJECT_DIR": "/opt/OpenFOAM/OpenFOAM-v1912"})
    elapsed = time.monotonic() - started
    if result.returncode:
        tail = result.stdout[-1200:].replace("\n", " | ")
        raise RuntimeError(f"{Path(command[0]).name}_failed:{tail}")
    return result.stdout, elapsed


def render_case(destination: Path) -> None:
    shutil.copytree(ROOT / "cases/cavity", destination)
    values = {
        "@NX@": "48", "@NY@": "48", "@END_TIME@": "0.6",
        "@DELTA_T@": "0.002", "@WRITE_INTERVAL@": "300",
        "@NU@": "0.0001", "@LID_VELOCITY@": "1.0",
    }
    counts = {key: 0 for key in values}
    for path in destination.rglob("*"):
        if path.is_file():
            text = path.read_text()
            for token, value in values.items():
                counts[token] += text.count(token)
                text = text.replace(token, value)
            path.write_text(text)
    if any(count != 1 for count in counts.values()):
        raise RuntimeError("workload_template_contract_rejected")


def legacy_gate(work: Path) -> float:
    source = ROOT / "legacy/src/OpenFOAM/matrices/lduMatrix/lduMatrix/lduMatrixATmul.C"
    driver = ASSETS / "openfoam_ldu_driver.cpp"
    flags = ["g++", "-O3", "-std=gnu++17", "-fno-math-errno", "-pipe", "-I", str(ASSETS)]
    candidate, reference = work / "ldu_candidate", work / "ldu_reference"
    run(flags + [str(driver), str(source), "-o", str(candidate)], work, 180)
    run(flags + ["-DUSE_OPENFOAM_REFERENCE", str(driver), "-o", str(reference)], work, 180)
    elapsed_total = 0.0
    rows = json.loads((ASSETS / "legacy_public_fixture.json").read_text())["cases"]
    for row in rows:
        args = [str(row[key]) for key in ("family_mode", "operation", "cell_count", "face_count", "repetitions", "seed")]
        want, _ = run([str(reference), *args], work, 300)
        got, elapsed = run([str(candidate), *args], work, 300)
        elapsed_total += elapsed
        lhs, rhs = [float(x) for x in got.split()], [float(x) for x in want.split()]
        if len(lhs) != 6 or any(abs(a-b) > 1e-9 * max(1.0, abs(b)) for a, b in zip(lhs, rhs)):
            raise RuntimeError("legacy_ldu_regression_failed")
    return elapsed_total


def main() -> int:
    try:
        _, build_time = run([str(ROOT / "build.sh")], ROOT, 300)
        with tempfile.TemporaryDirectory(prefix="openfoam-public-") as raw:
            work = Path(raw)
            case = work / "cavity"
            render_case(case)
            _, mesh_time = run(["blockMesh", "-case", str(case)], case, 120)
            check, check_time = run(["checkMesh", "-case", str(case)], case, 120)
            if "Mesh OK" not in check:
                raise RuntimeError("check_mesh_failed")
            log, solve_time = run([str(ROOT / "bin/accelBenchPisoFoam"), "-case", str(case)], case, 600)
            steps = len(re.findall(r"(?m)^Time = ", log))
            final_u = case / "0.6/U"
            field = final_u.read_text()
            count_match = re.search(r"internalField\s+nonuniform\s+List<vector>\s+(\d+)", field)
            if steps != 300 or not count_match or int(count_match.group(1)) != 48 * 48:
                raise RuntimeError("application_output_incomplete")
            legacy_time = legacy_gate(work)
        report = {
            "schema": "accelbench.openfoam-cfd-public.v1", "correct": True,
            "application_case_count": 1, "application_cell_count": 2304,
            "application_time_step_count": 300, "legacy_ldu_case_count": 8,
            "build_runtime_seconds": build_time,
            "application_runtime_seconds": mesh_time + check_time + solve_time,
            "legacy_runtime_seconds": legacy_time,
            "note": "Public diagnostics are not the hidden score.",
        }
        print(json.dumps(report, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"schema": "accelbench.openfoam-cfd-public.v1", "correct": False,
                          "failure_reason": str(exc)}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
