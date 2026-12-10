"""Independent public reference for the PAC FP64 contraction reconstruction."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _contract(case: dict[str, Any]) -> list[list[float]]:
    left = [[float(value) for value in row] for row in case["left"]]; right = [[float(value) for value in row] for row in case["right"]]; bias = [[float(value) for value in row] for row in case["bias"]]; alpha, beta = float(case["alpha"]), float(case["beta"]); rows, inner, cols = len(left), len(right), len(right[0]); result = []
    for _ in range(int(case["repetitions"])): result = [[alpha * sum(left[i][k] * right[k][j] for k in range(inner)) + beta * bias[i][j] for j in range(cols)] for i in range(rows)]
    return result


def expected_output(case: dict[str, Any]) -> dict[str, Any]:
    result = _contract(case); canonical = json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8"); return {"result": result, "frobenius_l2": math.sqrt(sum(value * value for row in result for value in row)), "repetitions": int(case["repetitions"]), "checksum": f"sha256:{hashlib.sha256(canonical).hexdigest()}"}


def close_output(actual: Any, expected: dict[str, Any], tolerance: float = 1e-9) -> bool:
    if not isinstance(actual, dict) or set(actual) != set(expected): return False
    result = actual.get("result"); is_number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
    if not isinstance(result, list) or len(result) != len(expected["result"]) or not all(isinstance(row, list) and len(row) == len(expected["result"][0]) and all(is_number(value) for value in row) for row in result) or not is_number(actual.get("frobenius_l2")) or not isinstance(actual.get("repetitions"), int) or isinstance(actual.get("repetitions"), bool): return False
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if actual.get("checksum") != f"sha256:{hashlib.sha256(canonical).hexdigest()}": return False
    return all(abs(float(result[i][j]) - float(expected["result"][i][j])) <= tolerance for i in range(len(result)) for j in range(len(result[0]))) and abs(float(actual["frobenius_l2"]) - float(expected["frobenius_l2"])) <= tolerance and actual["repetitions"] == expected["repetitions"]
