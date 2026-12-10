#!/usr/bin/env python3
"""Participant-visible full CFD evaluation."""
from __future__ import annotations
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, "/public_tests")
from eval_core import PROFILES, collect_outputs, compare_fields, compare_replay, render_case

ROOT = Path("/app")
ASSETS = Path("/public_tests")

def run(command: list[str], cwd: Path, timeout: int = 1200) -> tuple[str, float]:
    started = time.monotonic()
    result = subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=timeout,
                            env={"PATH": "/usr/bin:/bin", "HOME": str(cwd), "TMPDIR": str(cwd), "LC_ALL": "C"})
    elapsed = time.monotonic() - started
    if result.returncode:
        raise RuntimeError(f"{Path(command[0]).name}_failed:{result.stdout[-1200:].replace(chr(10), ' | ')}")
    return result.stdout, elapsed

def application_run(binary: Path, template: Path, destination: Path) -> tuple[dict, float]:
    render_case(template, destination, PROFILES["public"])
    log, elapsed = run([str(binary), "inv_NACA0012.cfg"], destination)
    if "Exit Success" not in log:
        raise RuntimeError("solver_incomplete")
    return collect_outputs(destination, PROFILES["public"]), elapsed

def main() -> int:
    try:
        _, build_time = run([str(ROOT / "build.sh")], ROOT)
        with tempfile.TemporaryDirectory(prefix="su2-public-") as raw:
            work = Path(raw)
            first, t1 = application_run(ROOT / "bin/SU2_CFD", ROOT / "case", work / "candidate-1")
            baseline, tb = application_run(Path("/opt/su2/bin/SU2_CFD"), ASSETS / "pristine_case", work / "baseline")
            second, t2 = application_run(ROOT / "bin/SU2_CFD", ROOT / "case", work / "candidate-2")
            compare_fields(first, baseline); compare_fields(second, baseline); compare_replay(first, second)
        result = {"schema": "accelbench.su2-cfd-public.v1", "correct": True,
                  "application_case_count": 1, "mesh_elements": 10216, "mesh_points": 5233,
                  "solver_iterations": 250, "full_field_snapshots": 5, "candidate_repeat_count": 2,
                  "build_runtime_seconds": build_time,
                  "candidate_runtime_seconds": (t1+t2)/2, "baseline_runtime_seconds": tb,
                  "note": "Public diagnostics are not the hidden score."}
        print(json.dumps(result, sort_keys=True)); return 0
    except Exception as exc:
        print(json.dumps({"schema": "accelbench.su2-cfd-public.v1", "correct": False,
                          "failure_reason": str(exc)}, sort_keys=True)); return 1

if __name__ == "__main__":
    raise SystemExit(main())
