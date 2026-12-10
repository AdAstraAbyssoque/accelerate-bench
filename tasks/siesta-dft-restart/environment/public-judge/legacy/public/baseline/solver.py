"""Dependency-free starter for the staged Siesta proxy."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _diagonalize(matrix: list[list[float]], sweeps: int) -> list[float]:
    a = [[float(v) for v in row] for row in matrix]
    for _ in range(sweeps):
        p, q = max(((i, j) for i in range(len(a)) for j in range(i + 1, len(a))), key=lambda pair: abs(a[pair[0]][pair[1]]), default=(0, 0))
        if p == q or abs(a[p][q]) < 1e-12: break
        angle = 0.5 * math.atan2(2.0 * a[p][q], a[q][q] - a[p][p]); c, s = math.cos(angle), math.sin(angle)
        old = [row[:] for row in a]
        for k in range(len(a)):
            a[p][k], a[q][k] = c * old[p][k] - s * old[q][k], s * old[p][k] + c * old[q][k]
        old = [row[:] for row in a]
        for k in range(len(a)):
            a[k][p], a[k][q] = c * old[k][p] - s * old[k][q], s * old[k][p] + c * old[k][q]
    return sorted(a[i][i] for i in range(len(a)))


def solve_case(case: dict[str, Any]) -> dict[str, Any]:
    energies = _diagonalize(case["matrix"], int(case["sweeps"])); temperature = float(case["temperature"])
    occupations = [1.0 / (1.0 + math.exp(energy / max(temperature, 1e-9))) for energy in energies]
    payload = {"orbital_energies": energies, "occupations": occupations}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return {**payload, "checksum": f"sha256:{hashlib.sha256(raw).hexdigest()}"}
