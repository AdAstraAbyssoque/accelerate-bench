"""Retain every legacy tridiagonal public/private case with an independent host reference."""
from __future__ import annotations

import json
import math
from pathlib import Path
import shutil


def _validate(case: dict) -> dict:
    required = {"case_id", "family", "ncol", "nlev", "klev", "repetitions", "seed"}
    if not isinstance(case, dict) or set(case) != required:
        raise ValueError("legacy_case_schema")
    expected = {"t_level_columns": 0, "w_level_columns": 1}.get(case["family"])
    if (
        expected is None
        or case["klev"] != expected
        or any(type(case[key]) is not int for key in ("ncol", "nlev", "klev", "repetitions", "seed"))
        or not 8 <= case["ncol"] <= 1 << 20
        or not 8 <= case["nlev"] <= 4096
        or not 1 <= case["repetitions"] <= 100000
        or not 1 <= case["seed"] < 1 << 63
    ):
        raise ValueError("legacy_case_schema")
    return case


def _parse(raw: bytes, case: dict) -> dict:
    try:
        value = json.loads(raw.decode().strip().splitlines()[-1], parse_constant=lambda token: (_ for _ in ()).throw(ValueError(token)))
    except (UnicodeDecodeError, IndexError, json.JSONDecodeError, ValueError) as error:
        raise ValueError("legacy_output_rejected") from error
    required = {"correct", "finite", "kernel_seconds", "relative_error", "relative_residual", "checksum", "active_value_count"}
    numeric = ("kernel_seconds", "relative_error", "relative_residual", "checksum")
    expected_values = case["ncol"] * (case["nlev"] - 1 - case["klev"])
    if (
        not isinstance(value, dict)
        or set(value) != required
        or value["correct"] is not True
        or value["finite"] is not True
        or any(type(value[key]) not in (int, float) or not math.isfinite(value[key]) for key in numeric)
        or value["kernel_seconds"] <= 0
        or value["relative_error"] > 5e-12
        or value["relative_residual"] > 5e-12
        or value["active_value_count"] != expected_values
    ):
        raise ValueError("legacy_correctness_mismatch")
    return value


def evaluate(root: Path, source: Path, work: Path, private: bool, app) -> dict:
    fixture = root / ("hidden_fixture.json" if private else "public_fixture.json")
    cases = [_validate(case) for case in json.loads(fixture.read_text())["cases"]]
    expected_count = 8 if private else 4
    if len(cases) != expected_count or len({case["case_id"] for case in cases}) != expected_count:
        raise ValueError("legacy_fixture_coverage")
    build = work / "legacy-build"
    build.mkdir()
    candidate_source = build / "tridia_solver.F90"
    trusted = build / "native_runner.cpp"
    shutil.copyfile(source, candidate_source)
    shutil.copyfile(root / "native_runner.cpp", trusted)
    object_path = build / "participant.o"
    worker = build / "nemo_native_worker"
    runner = build / "nemo_native_runner"
    app.run(["gfortran", "-O3", "-march=x86-64-v3", "-fopenmp", "-fPIC", "-J", build, "-I", build, "-c", candidate_source, "-o", object_path], build, "legacy-build-fortran", 90)
    app.run(["g++", "-O3", "-march=x86-64-v3", "-fopenmp", "-std=c++17", "-DNEMO_WORKER", trusted, object_path, "-lgfortran", "-o", worker], build, "legacy-build-worker", 90)
    app.run(["g++", "-O3", "-march=x86-64-v3", "-fopenmp", "-std=c++17", trusted, "-o", runner], build, "legacy-build-runner", 90)
    reports = []
    aggregate_seconds = 0.0
    stable = ("correct", "finite", "relative_error", "relative_residual", "checksum", "active_value_count")
    for index, case in enumerate(cases):
        samples = []
        for replay in range(2):
            command = [runner, case["ncol"], case["nlev"], case["klev"], case["repetitions"], case["seed"]]
            _, raw = app.run(command, build, f"legacy-case-{index}-{replay}", 90, capture=True)
            samples.append(_parse(raw, case))
        if any(samples[0][key] != samples[1][key] for key in stable):
            raise ValueError("legacy_deterministic_replay_mismatch")
        aggregate_seconds += samples[0]["kernel_seconds"]
        reports.append({"case": index, "family": case["family"], "correct": True, "exact_replay": True})
    return {
        "correct": True,
        "case_count": expected_count,
        "case_family_count": 2,
        "candidate_invocations": expected_count * 2,
        "deterministic_replay_passed": True,
        "independent_long_double_reference": True,
        "aggregate_kernel_seconds": aggregate_seconds,
        "cases": reports,
    }
