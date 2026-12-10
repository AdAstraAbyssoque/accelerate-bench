"""Dependency-free starter for the staged PAC FP64 contraction contract."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _validate(case: dict[str, Any]) -> tuple[list[list[float]], list[list[float]], list[list[float]], float, float, int]:
    left, right, bias, alpha, beta, repetitions = (case.get(key) for key in ("left", "right", "bias", "alpha", "beta", "repetitions"))
    if not isinstance(left, list) or not left or not isinstance(left[0], list) or not left[0] or not all(isinstance(row, list) and len(row) == len(left[0]) for row in left) or not isinstance(right, list) or len(right) != len(left[0]) or not right or not all(isinstance(row, list) and row for row in right) or len({len(row) for row in right}) != 1 or not isinstance(bias, list) or len(bias) != len(left) or not all(isinstance(row, list) and len(row) == len(right[0]) for row in bias) or not all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)) for matrix in (left, right, bias) for row in matrix for value in row) or not all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)) for value in (alpha, beta)) or not isinstance(repetitions, int) or isinstance(repetitions, bool) or not 1 <= repetitions <= 256:
        raise ValueError("invalid_contraction")
    return [[float(value) for value in row] for row in left], [[float(value) for value in row] for row in right], [[float(value) for value in row] for row in bias], float(alpha), float(beta), repetitions


def solve_case(case: dict[str, Any]) -> dict[str, Any]:
    left, right, bias, alpha, beta, repetitions = _validate(case); rows, inner, cols = len(left), len(right), len(right[0]); result = []
    for _ in range(repetitions):
        result = [[alpha * sum(left[i][k] * right[k][j] for k in range(inner)) + beta * bias[i][j] for j in range(cols)] for i in range(rows)]
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"result": result, "frobenius_l2": math.sqrt(sum(value * value for row in result for value in row)), "repetitions": repetitions, "checksum": f"sha256:{hashlib.sha256(canonical).hexdigest()}"}
