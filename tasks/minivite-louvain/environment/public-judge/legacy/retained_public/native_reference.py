#!/usr/bin/env python3
"""Independent reference for miniVite distGetMaxIndex replay cases."""

from __future__ import annotations

import hashlib
import json
from typing import Any

MASK64 = (1 << 64) - 1
FAMILIES = ("local_community_moves", "remote_community_moves")


def xorshift64(value: int) -> int:
    value ^= (value << 13) & MASK64
    value ^= value >> 7
    value ^= (value << 17) & MASK64
    return value & MASK64


def case_digest(case: dict[str, Any]) -> str:
    identity = {key: value for key, value in case.items() if key not in {"case_id", "case_digest"}}
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _select(case: dict[str, Any], counter: list[float]) -> int:
    current = int(case["current"]["community"])
    current_size = int(case["current"]["size"])
    vertex_degree = float(case["current"]["vertex_degree"])
    current_degree = float(case["current"]["degree"])
    self_loop = float(case["current"]["self_loop"])
    constant = float(case["constant"])
    base = int(case["base"])
    local = case["local_communities"]
    remote = {int(item["id"]): item for item in case["remote_communities"]}

    best = current
    best_gain = 0.0
    best_size = current_size
    current_edges = counter[0] - self_loop
    degree_without_vertex = current_degree - vertex_degree
    for index, item in enumerate(case["candidates"]):
        identifier = int(item["id"])
        if identifier == current:
            continue
        info = local[identifier - base] if base <= identifier < base + len(local) else remote[identifier]
        gain = 2.0 * (counter[index] - current_edges) - 2.0 * vertex_degree * (
            float(info["degree"]) - degree_without_vertex
        ) * constant
        if gain > best_gain or (gain == best_gain and gain != 0.0 and identifier < best):
            best = identifier
            best_gain = gain
            best_size = int(info["size"])
    if best_size == 1 and current_size == 1 and best > current:
        best = current
    return best


def expected(case: dict[str, Any]) -> dict[str, Any]:
    counters = [float(item["counter"]) for item in case["candidates"]]
    initial = list(counters)
    previous_a = previous_b = -1
    state = int(case["state"])
    perturbation = float(case["perturbation"])
    repetitions = int(case["repetitions"])
    digest = 1469598103934665603
    selections: set[int] = set()
    span = len(counters) - 1
    for _ in range(repetitions):
        if previous_a > 0:
            counters[previous_a] = initial[previous_a]
        if previous_b > 0:
            counters[previous_b] = initial[previous_b]
        state = xorshift64(state)
        index_a = 1 + state % span
        state = xorshift64(state)
        index_b = 1 + state % span
        if index_b == index_a:
            index_b = 1 + index_b % span
        state = xorshift64(state)
        counters[index_a] = initial[index_a] + ((state >> 9) & 31) * perturbation
        state = xorshift64(state)
        counters[index_b] = initial[index_b] - ((state >> 17) & 15) * perturbation * 0.5
        previous_a, previous_b = index_a, index_b
        selected = _select(case, counters)
        selections.add(selected)
        digest ^= selected & MASK64
        digest = (digest * 1099511628211) & MASK64
    return {"digest": f"{digest:016x}", "repetitions": repetitions, "unique_selection_count": len(selections)}


def request_text(case: dict[str, Any]) -> str:
    local = case["local_communities"]
    remote = case["remote_communities"]
    candidates = case["candidates"]
    current = case["current"]
    header = (
        len(local), len(remote), len(candidates), case["repetitions"], case["base"],
        case["base"] + len(local), current["community"], current["size"], current["degree"],
        current["vertex_degree"], current["self_loop"], case["constant"], case["perturbation"], case["state"],
    )
    lines = [" ".join(str(value) for value in header)]
    lines.extend(f"{item['size']} {item['degree']}" for item in local)
    lines.extend(f"{item['id']} {item['size']} {item['degree']}" for item in remote)
    lines.extend(f"{item['id']} {item['counter']}" for item in candidates)
    return "\n".join(lines) + "\n"
