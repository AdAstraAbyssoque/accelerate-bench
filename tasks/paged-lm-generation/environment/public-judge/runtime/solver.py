"""Dependency-free starter for the staged PAC paged-MQA contract."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _validate(case: dict[str, Any]) -> tuple[list[list[float]], list[list[float]], list[list[float]], int, list[int], float, bool]:
    query, key, value, page_size, page_order, scale, causal = (case.get(name) for name in ("query", "key", "value", "page_size", "page_order", "scale", "causal"))
    if not isinstance(query, list) or not query or not isinstance(query[0], list) or not query[0] or not all(isinstance(row, list) and len(row) == len(query[0]) for row in query) or not isinstance(key, list) or not key or not all(isinstance(row, list) and len(row) == len(query[0]) for row in key) or not isinstance(value, list) or len(value) != len(key) or not value or not isinstance(value[0], list) or not value[0] or not all(isinstance(row, list) and len(row) == len(value[0]) for row in value) or not all(isinstance(number, (int, float)) and not isinstance(number, bool) and math.isfinite(float(number)) for matrix in (query, key, value) for row in matrix for number in row) or not isinstance(page_size, int) or isinstance(page_size, bool) or not 1 <= page_size <= len(key) or len(key) % page_size != 0 or not isinstance(page_order, list) or len(page_order) != len(key) // page_size or sorted(page_order) != list(range(len(page_order))) or not isinstance(scale, (int, float)) or isinstance(scale, bool) or not math.isfinite(float(scale)) or not isinstance(causal, bool):
        raise ValueError("invalid_attention")
    return [[float(number) for number in row] for row in query], [[float(number) for number in row] for row in key], [[float(number) for number in row] for row in value], page_size, page_order, float(scale), causal


def solve_case(case: dict[str, Any]) -> dict[str, Any]:
    query, key, value, page_size, page_order, scale, causal = _validate(case); output = []
    positions = case.get("query_positions", list(range(len(query))))
    if "query_positions" in case and (not isinstance(positions, list) or len(positions) != len(query) or any(type(p) is not int or p < 0 or p >= len(key) for p in positions)):
        raise ValueError("invalid_query_positions")
    for i, row in enumerate(query):
        scores = []
        for logical in range(len(key)):
            physical = page_order[logical // page_size] * page_size + logical % page_size
            scores.append(sum(row[d] * key[physical][d] for d in range(len(row))) * scale if not (causal and logical > positions[i]) else -math.inf)
        maximum = max(scores); weights = [math.exp(score - maximum) if math.isfinite(score) else 0.0 for score in scores]; total = sum(weights); weights = [weight / total for weight in weights]; output.append([sum(weights[j] * value[page_order[j // page_size] * page_size + j % page_size][h] for j in range(len(key))) for h in range(len(value[0]))])
    canonical = json.dumps(output, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"output": output, "row_sums": [sum(row) for row in output], "checksum": f"sha256:{hashlib.sha256(canonical).hexdigest()}"}
