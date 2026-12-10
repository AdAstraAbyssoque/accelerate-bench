"""Independent public reference for the Siesta proxy."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _eigenvalues(matrix: list[list[float]], count: int) -> list[float]:
    a = [[float(x) for x in row] for row in matrix]; n = len(a)
    for _ in range(count):
        largest = (0, 1) if n > 1 else (0, 0)
        for i in range(n):
            for j in range(i + 1, n):
                if abs(a[i][j]) > abs(a[largest[0]][largest[1]]): largest = (i, j)
        p, q = largest
        if p == q or abs(a[p][q]) < 1e-12: break
        theta = math.atan2(2.0 * a[p][q], a[q][q] - a[p][p]) / 2.0; c, s = math.cos(theta), math.sin(theta)
        old = [row[:] for row in a]
        for k in range(n): a[p][k], a[q][k] = c * old[p][k] - s * old[q][k], s * old[p][k] + c * old[q][k]
        old = [row[:] for row in a]
        for k in range(n): a[k][p], a[k][q] = c * old[k][p] - s * old[k][q], s * old[k][p] + c * old[k][q]
    return sorted(a[i][i] for i in range(n))


def expected_output(case: dict[str, Any]) -> dict[str, Any]:
    energies = _eigenvalues(case["matrix"], int(case["sweeps"])); temperature = max(float(case["temperature"]), 1e-9); occupations = [1.0 / (1.0 + math.exp(value / temperature)) for value in energies]; payload = {"orbital_energies": energies, "occupations": occupations}; raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(); return {**payload, "checksum": f"sha256:{hashlib.sha256(raw).hexdigest()}"}


def close_output(actual: Any, expected: dict[str, Any], tolerance: float = 1e-9) -> bool:
    if not isinstance(actual, dict) or set(actual) != set(expected): return False
    energies, occupations = actual.get("orbital_energies"), actual.get("occupations")
    if not isinstance(energies, list) or not isinstance(occupations, list) or len(energies) != len(expected["orbital_energies"]) or len(occupations) != len(expected["occupations"]): return False
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x)) for x in energies + occupations): return False
    payload = {"orbital_energies": energies, "occupations": occupations}; raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return actual.get("checksum") == f"sha256:{hashlib.sha256(raw).hexdigest()}" and all(abs(float(a) - float(b)) <= tolerance for a, b in zip(energies, expected["orbital_energies"], strict=True)) and all(abs(float(a) - float(b)) <= tolerance for a, b in zip(occupations, expected["occupations"], strict=True))
