"""Trusted public judge kernel for the Palabos D2Q9 reconstruction.

This module is deliberately kept on the judge side.  It does not import the
participant starter, and it never loads a hidden fixture or a participant
reported metric.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

VELOCITIES = (
    (0, 0),
    (1, 0),
    (0, 1),
    (-1, 0),
    (0, -1),
    (1, 1),
    (-1, 1),
    (-1, -1),
    (1, -1),
)
WEIGHTS = (4.0 / 9.0, 1.0 / 9.0, 1.0 / 9.0, 1.0 / 9.0, 1.0 / 9.0, 1.0 / 36.0, 1.0 / 36.0, 1.0 / 36.0, 1.0 / 36.0)
OPPOSITE = (0, 3, 4, 1, 2, 7, 8, 5, 6)
TAU_PI = 2.0 * math.pi


def _finite_number(case: dict[str, Any], key: str, fallback: float) -> float:
    value = case.get(key, fallback)
    if isinstance(value, bool):
        raise ValueError(f'{key}_invalid')
    converted = float(value)
    if not math.isfinite(converted):
        raise ValueError(f'{key}_invalid')
    return converted


def _seed(case: dict[str, Any], width: int, height: int) -> list[list[float]]:
    family = str(case.get('family', 'shear_wave'))
    base = _finite_number(case, 'density', 1.0)
    phase = _finite_number(case, 'phase', 0.0)
    amplitude = _finite_number(case, 'amplitude', 0.018)
    drive = _finite_number(case, 'drive', 0.006 if family == 'poiseuille_flow' else 0.0)
    distributions = [[0.0] * (width * height) for _ in VELOCITIES]
    for y in range(height):
        wall_coordinate = 0.0 if height <= 1 else 2.0 * y / (height - 1.0) - 1.0
        for x in range(width):
            index = y * width + x
            if family == 'poiseuille_flow':
                ux = drive + 0.035 * max(0.0, 1.0 - wall_coordinate * wall_coordinate)
                uy = amplitude * 0.35 * math.sin(TAU_PI * (x + phase) / width)
                rho = base * (1.0 + 0.012 * math.cos(TAU_PI * (x + phase) / width))
            else:
                ux = amplitude * math.sin(TAU_PI * (y + phase) / height)
                uy = 0.5 * amplitude * math.cos(TAU_PI * (x + 2.0 * phase) / width)
                rho = base * (1.0 + 0.018 * math.cos(TAU_PI * (y + phase) / height))
            velocity_sq = ux * ux + uy * uy
            for direction, ((cx, cy), weight) in enumerate(zip(VELOCITIES, WEIGHTS, strict=True)):
                dot = cx * ux + cy * uy
                distributions[direction][index] = weight * rho * (1.0 + 3.0 * dot + 4.5 * dot * dot - 1.5 * velocity_sq)
    return distributions


def _step(
    distributions: list[list[float]],
    width: int,
    height: int,
    relaxation: float,
    boundary: str,
    wall_speed: float,
) -> list[list[float]]:
    cells = width * height
    collision = [[0.0] * cells for _ in VELOCITIES]
    for index in range(cells):
        rho = sum(row[index] for row in distributions)
        if not math.isfinite(rho) or rho <= 0.0:
            raise ValueError('nonpositive_density')
        ux = (
            distributions[1][index]
            - distributions[3][index]
            + distributions[5][index]
            - distributions[6][index]
            - distributions[7][index]
            + distributions[8][index]
        ) / rho
        uy = (
            distributions[2][index]
            - distributions[4][index]
            + distributions[5][index]
            + distributions[6][index]
            - distributions[7][index]
            - distributions[8][index]
        ) / rho
        speed_sq = ux * ux + uy * uy
        for direction, ((cx, cy), weight) in enumerate(zip(VELOCITIES, WEIGHTS, strict=True)):
            dot = cx * ux + cy * uy
            equilibrium = weight * rho * (1.0 + 3.0 * dot + 4.5 * dot * dot - 1.5 * speed_sq)
            collision[direction][index] = distributions[direction][index] + relaxation * (
                equilibrium - distributions[direction][index]
            )

    streamed = [[0.0] * cells for _ in VELOCITIES]
    for y in range(height):
        for x in range(width):
            index = y * width + x
            for direction, (cx, cy) in enumerate(VELOCITIES):
                nx = (x + cx) % width
                ny = y + cy
                if ny < 0 or ny >= height:
                    if boundary == 'periodic_xy':
                        ny %= height
                    else:
                        reflected = collision[direction][index]
                        if boundary == 'bounce_back_y' and cx:
                            reflected += 6.0 * WEIGHTS[direction] * cx * wall_speed * reflected
                        streamed[OPPOSITE[direction]][index] += reflected
                        continue
                streamed[direction][ny * width + nx] += collision[direction][index]
    return streamed


def _canonical_checksum(
    density: list[list[float]], mass: float, mean_velocity: list[float], kinetic_energy: float
) -> str:
    payload = {
        'density': density,
        'kinetic_energy': kinetic_energy,
        'mass': mass,
        'mean_velocity': mean_velocity,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return f'sha256:{hashlib.sha256(encoded).hexdigest()}'


def expected_output(case: dict[str, Any]) -> dict[str, Any]:
    width, height, steps = int(case['width']), int(case['height']), int(case['steps'])
    relaxation = _finite_number(case, 'relaxation', 0.8)
    boundary = str(case['boundary'])
    wall_speed = _finite_number(case, 'wall_speed', 0.002 if boundary == 'bounce_back_y' else 0.0)
    if not 2 <= width <= 512 or not 2 <= height <= 512 or not 1 <= steps <= 4096:
        raise ValueError('lattice_shape_or_steps_invalid')
    if not 0.05 <= relaxation < 2.0 or boundary not in {'periodic_x', 'periodic_xy', 'bounce_back_y'}:
        raise ValueError('lattice_parameters_invalid')
    distributions = _seed(case, width, height)
    for _ in range(steps):
        distributions = _step(distributions, width, height, relaxation, boundary, wall_speed)
    density: list[list[float]] = []
    mass = 0.0
    momentum_x = 0.0
    momentum_y = 0.0
    kinetic_energy = 0.0
    for y in range(height):
        row: list[float] = []
        for x in range(width):
            index = y * width + x
            rho = sum(population[index] for population in distributions)
            if not math.isfinite(rho) or rho <= 0.0:
                raise ValueError('nonfinite_output')
            ux = (
                distributions[1][index]
                - distributions[3][index]
                + distributions[5][index]
                - distributions[6][index]
                - distributions[7][index]
                + distributions[8][index]
            ) / rho
            uy = (
                distributions[2][index]
                - distributions[4][index]
                + distributions[5][index]
                + distributions[6][index]
                - distributions[7][index]
                - distributions[8][index]
            ) / rho
            row.append(rho)
            mass += rho
            momentum_x += rho * ux
            momentum_y += rho * uy
            kinetic_energy += 0.5 * rho * (ux * ux + uy * uy)
        density.append(row)
    mean_velocity = [momentum_x / float(width * height), momentum_y / float(width * height)]
    return {
        'density': density,
        'mass': mass,
        'mean_velocity': mean_velocity,
        'kinetic_energy': kinetic_energy,
        'checksum': _canonical_checksum(density, mass, mean_velocity, kinetic_energy),
    }


def close_output(actual: Any, expected: dict[str, Any], tolerance: float = 1e-9) -> bool:
    if not isinstance(actual, dict) or set(actual) != set(expected):
        return False
    target = expected['density']
    field = actual.get('density')

    def finite(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))

    if not isinstance(field, list) or len(field) != len(target):
        return False
    if any(
        not isinstance(row, list) or len(row) != len(target_row) for row, target_row in zip(field, target, strict=True)
    ):
        return False
    if not all(finite(value) for row in field for value in row):
        return False
    if actual.get('checksum') != _canonical_checksum(
        field, actual.get('mass'), actual.get('mean_velocity'), actual.get('kinetic_energy')
    ):
        return False
    if not finite(actual.get('mass')) or not finite(actual.get('kinetic_energy')):
        return False
    velocity = actual.get('mean_velocity')
    if not isinstance(velocity, list) or len(velocity) != 2 or not all(finite(value) for value in velocity):
        return False
    if any(
        abs(float(left) - float(right)) > tolerance
        for row, target_row in zip(field, target, strict=True)
        for left, right in zip(row, target_row, strict=True)
    ):
        return False
    if abs(float(actual['mass']) - float(expected['mass'])) > tolerance:
        return False
    if abs(float(actual['kinetic_energy']) - float(expected['kinetic_energy'])) > tolerance:
        return False
    return all(
        abs(float(left) - float(right)) <= tolerance
        for left, right in zip(velocity, expected['mean_velocity'], strict=True)
    )
