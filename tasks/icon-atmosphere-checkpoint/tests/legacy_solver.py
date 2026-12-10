"""Digest-free pristine solver for the retained ICON transport regressions."""
from __future__ import annotations

import json
from typing import Any


def _canonical(field: list[list[float]]) -> str:
    return "canonical-json:" + json.dumps(
        field, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def solve_case(case: dict[str, Any]) -> dict[str, Any]:
    field = [[float(value) for value in row] for row in case["field"]]
    height, width = len(field), len(field[0])
    vx, vy = (int(value) for value in case["velocity"])
    dt, diffusivity = float(case["dt"]), float(case["diffusivity"])
    for _ in range(int(case["steps"])):
        following = [[0.0] * width for _ in range(height)]
        for y in range(height):
            for x in range(width):
                center = field[y][x]
                advection = (
                    field[y][(x - vx) % width] - center
                ) * 0.5 * dt + (
                    field[(y - vy) % height][x] - center
                ) * 0.5 * dt
                laplacian = (
                    field[y][(x - 1) % width]
                    + field[y][(x + 1) % width]
                    + field[(y - 1) % height][x]
                    + field[(y + 1) % height][x]
                    - 4.0 * center
                )
                following[y][x] = center + advection + diffusivity * dt * laplacian
        field = following
    return {"field": field, "checksum": _canonical(field)}
