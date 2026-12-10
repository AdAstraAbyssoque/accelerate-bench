"""Independent public reference for the PAC paged-MQA reconstruction."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _attention(case: dict[str, Any]) -> list[list[float]]:
    query, key, value = case["query"], case["key"], case["value"]; size, order, scale, causal = int(case["page_size"]), case["page_order"], float(case["scale"]), bool(case["causal"]); output = []
    for i, row in enumerate(query):
        logical_rows = [order[logical // size] * size + logical % size for logical in range(len(key))]; scores = [sum(float(row[d]) * float(key[physical][d]) for d in range(len(row))) * scale if not (causal and logical > i) else -math.inf for logical, physical in enumerate(logical_rows)]; maximum = max(scores); weights = [math.exp(score - maximum) if math.isfinite(score) else 0.0 for score in scores]; total = sum(weights); output.append([sum((weight / total) * float(value[logical_rows[j]][head]) for j, weight in enumerate(weights)) for head in range(len(value[0]))])
    return output


def expected_output(case: dict[str, Any]) -> dict[str, Any]:
    output = _attention(case); canonical = json.dumps(output, sort_keys=True, separators=(",", ":")).encode("utf-8"); return {"output": output, "row_sums": [sum(row) for row in output], "checksum": f"sha256:{hashlib.sha256(canonical).hexdigest()}"}


def close_output(actual: Any, expected: dict[str, Any], tolerance: float = 1e-9) -> bool:
    if not isinstance(actual, dict) or set(actual) != set(expected): return False
    output, row_sums = actual.get("output"), actual.get("row_sums"); is_number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
    if not isinstance(output, list) or len(output) != len(expected["output"]) or not all(isinstance(row, list) and len(row) == len(expected["output"][0]) and all(is_number(value) for value in row) for row in output) or not isinstance(row_sums, list) or len(row_sums) != len(output) or not all(is_number(value) for value in row_sums): return False
    canonical = json.dumps(output, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if actual.get("checksum") != f"sha256:{hashlib.sha256(canonical).hexdigest()}": return False
    return all(abs(float(output[i][j]) - float(expected["output"][i][j])) <= tolerance for i in range(len(output)) for j in range(len(output[0]))) and all(abs(float(row_sums[i]) - float(expected["row_sums"][i])) <= tolerance for i in range(len(row_sums)))
