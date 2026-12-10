#!/usr/bin/env python3
"""Generate rights-safe miniVite distGetMaxIndex cases from public specs."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
from pathlib import Path
from typing import Any

REFERENCE_PATH = Path(__file__).with_name("native_reference.py")
SCHEMA = "accelbench.minivite-native-fixture.v1"
FAMILIES = ("local_community_moves", "remote_community_moves")
SCENARIOS = ("balanced", "gain_ties", "singleton_guard", "degree_skew")


def _reference() -> Any:
    spec = importlib.util.spec_from_file_location("minivite_native_reference_generator", REFERENCE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("reference_unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def generate_case(spec: dict[str, Any]) -> dict[str, Any]:
    required = {"case_id", "family", "seed", "local_count", "remote_count", "candidate_count", "repetitions", "scenario"}
    if set(spec) != required or spec["family"] not in FAMILIES or spec["scenario"] not in SCENARIOS:
        raise ValueError("fixture_spec_invalid")
    for key in ("seed", "local_count", "remote_count", "candidate_count", "repetitions"):
        if type(spec[key]) is not int:
            raise ValueError("fixture_spec_invalid")
    local_count, remote_count, candidate_count = spec["local_count"], spec["remote_count"], spec["candidate_count"]
    if not 8 <= local_count <= 4096 or not 0 <= remote_count <= 4096:
        raise ValueError("fixture_scale_invalid")
    if not 3 <= candidate_count <= local_count + remote_count or not 1 <= spec["repetitions"] <= 100_000_000:
        raise ValueError("fixture_scale_invalid")
    if (spec["family"] == FAMILIES[0] and remote_count != 0) or (spec["family"] == FAMILIES[1] and remote_count < 2):
        raise ValueError("fixture_family_invalid")

    rng = random.Random(spec["seed"])
    base = 1000 + rng.randrange(20) * 100
    local = [{"size": 1 + rng.randrange(8), "degree": (32 + rng.randrange(97)) / 4.0} for _ in range(local_count)]
    remote_ids = [base + local_count + 100 + index * 3 for index in range(remote_count)]
    remote = [{"id": identifier, "size": 1 + rng.randrange(8), "degree": (32 + rng.randrange(97)) / 4.0} for identifier in remote_ids]
    current_offset = local_count // 2
    current_id = base + current_offset
    if spec["scenario"] == "singleton_guard":
        local[current_offset]["size"] = 1
    current = {
        "community": current_id, "size": local[current_offset]["size"], "degree": 20.0,
        "vertex_degree": 4.0, "self_loop": 0.5,
    }

    available = [base + index for index in range(local_count) if index != current_offset]
    if spec["family"] == FAMILIES[1]:
        local_quota = max(1, (candidate_count - 1) // 3)
        selected = rng.sample(available, min(local_quota, len(available)))
        remaining = candidate_count - 1 - len(selected)
        if remaining > len(remote_ids):
            extra = rng.sample([value for value in available if value not in selected], remaining - len(remote_ids))
            selected.extend(extra)
            remaining = len(remote_ids)
        selected.extend(rng.sample(remote_ids, remaining))
    else:
        selected = rng.sample(available, candidate_count - 1)
    rng.shuffle(selected)
    candidates = [{"id": current_id, "counter": 1.0}]
    for index, identifier in enumerate(selected, start=1):
        candidates.append({"id": identifier, "counter": 1.0 + ((index * 5 + spec["seed"]) % 7 - 3) / 64.0})

    def info(identifier: int) -> dict[str, Any]:
        if base <= identifier < base + local_count:
            return local[identifier - base]
        return next(item for item in remote if item["id"] == identifier)

    if spec["scenario"] == "gain_ties" and len(candidates) >= 3:
        candidates[1]["counter"] = candidates[2]["counter"] = 1.25
        info(candidates[1]["id"])["degree"] = 16.0
        info(candidates[2]["id"])["degree"] = 16.0
    if spec["scenario"] == "singleton_guard":
        for item in candidates[1:]:
            if item["id"] > current_id:
                info(item["id"])["size"] = 1

    case = {
        "case_id": spec["case_id"], "family": spec["family"], "scenario": spec["scenario"],
        "base": base, "constant": 0.015625, "perturbation": 0.03125,
        "state": (spec["seed"] * 0x9E3779B97F4A7C15) & ((1 << 64) - 1) or 1,
        "repetitions": spec["repetitions"], "current": current,
        "local_communities": local, "remote_communities": remote, "candidates": candidates,
    }
    reference = _reference()
    probe_case = {**case, "repetitions": min(case["repetitions"], 10001)}
    result = reference.expected(probe_case)
    if result["unique_selection_count"] < 2:
        raise ValueError("fixture_selection_diversity_invalid")
    case["case_digest"] = reference.case_digest(case)
    return case


def public_specs() -> tuple[dict[str, Any], ...]:
    specs: list[dict[str, Any]] = []
    for family_index, family in enumerate(FAMILIES):
        for index, scenario in enumerate(SCENARIOS):
            local_count = 20 + index * 8
            remote_count = 0 if family_index == 0 else 24 + index * 8
            specs.append({
                "case_id": f"public_{'local' if family_index == 0 else 'remote'}_{index + 1:02d}",
                "family": family, "seed": 2026082801 + family_index * 100 + index,
                "local_count": local_count, "remote_count": remote_count,
                "candidate_count": min(local_count + remote_count, 16 + index * 8),
                "repetitions": 10001 + index * 4000, "scenario": scenario,
            })
    return tuple(specs)


def manifest(specs: tuple[dict[str, Any], ...], profile: str) -> dict[str, Any]:
    cases, golden = [], {}
    reference = _reference()
    for spec in specs:
        case = generate_case(spec)
        cases.append({
            **spec, "case_digest": case["case_digest"],
            "state_commitment": f"sha256:{hashlib.sha256(str(case['state']).encode()).hexdigest()}",
        })
        golden[spec["case_id"]] = reference.expected(case)
    return {"schema_version": SCHEMA, "profile": profile, "generator": "tasks/competition_hpc/minivite_cpu_opt/environment/public_oj/generate_fixture.py", "competition_material_used": False, "cases": cases, "golden": golden}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(manifest(public_specs(), "public"), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
