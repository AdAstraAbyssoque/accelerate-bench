"""Dependency-free D2Q9 collide/stream starter for the Palabos task.

The task deliberately exposes only a small macroscopic contract.  A
participant may change this file (and optionally add a build script), while
the host owns the case specification, reference implementation, timing and
all score fields.  The implementation below is a readable baseline rather
than a claim of source-level equivalence with Palabos.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

# Rest, axial and diagonal lattice velocities of D2Q9.
_DIRECTIONS = (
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
_WEIGHTS = (4.0 / 9.0, 1.0 / 9.0, 1.0 / 9.0, 1.0 / 9.0, 1.0 / 9.0, 1.0 / 36.0, 1.0 / 36.0, 1.0 / 36.0, 1.0 / 36.0)
_OPPOSITE = (0, 3, 4, 1, 2, 7, 8, 5, 6)
_TWO_PI = 2.0 * math.pi


def _number(case: dict[str, Any], name: str, default: float) -> float:
    value = case.get(name, default)
    if isinstance(value, bool):
        raise ValueError(f'{name}_invalid')
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f'{name}_invalid')
    return result


def _initial_distributions(case: dict[str, Any], width: int, height: int) -> list[list[float]]:
    family = str(case.get('family', 'shear_wave'))
    base_density = _number(case, 'density', 1.0)
    phase = _number(case, 'phase', 0.0)
    amplitude = _number(case, 'amplitude', 0.018)
    drive = _number(case, 'drive', 0.006 if family == 'poiseuille_flow' else 0.0)
    populations = [[0.0] * (width * height) for _ in _DIRECTIONS]

    for y in range(height):
        transverse = 0.0 if height <= 1 else (2.0 * y / (height - 1.0) - 1.0)
        for x in range(width):
            index = y * width + x
            if family == 'poiseuille_flow':
                # A parabolic channel profile plus a weak transverse wave.
                ux = drive + 0.035 * max(0.0, 1.0 - transverse * transverse)
                uy = amplitude * 0.35 * math.sin(_TWO_PI * (x + phase) / width)
                rho = base_density * (1.0 + 0.012 * math.cos(_TWO_PI * (x + phase) / width))
            else:
                # A shear wave exercises periodic transport and non-zero
                # diagonal populations without exposing a golden field.
                ux = amplitude * math.sin(_TWO_PI * (y + phase) / height)
                uy = 0.5 * amplitude * math.cos(_TWO_PI * (x + 2.0 * phase) / width)
                rho = base_density * (1.0 + 0.018 * math.cos(_TWO_PI * (y + phase) / height))
            speed_sq = ux * ux + uy * uy
            for direction, ((cx, cy), weight) in enumerate(zip(_DIRECTIONS, _WEIGHTS, strict=True)):
                cu = cx * ux + cy * uy
                populations[direction][index] = weight * rho * (1.0 + 3.0 * cu + 4.5 * cu * cu - 1.5 * speed_sq)
    return populations


def _collide_and_stream(
    populations: list[list[float]],
    width: int,
    height: int,
    relaxation: float,
    boundary: str,
    wall_speed: float,
) -> list[list[float]]:
    cell_count = width * height
    post_collision = [[0.0] * cell_count for _ in _DIRECTIONS]
    for index in range(cell_count):
        rho = sum(population[index] for population in populations)
        # The bounded host fixture keeps rho positive.  Fail closed for a
        # malformed participant-side call instead of creating NaNs.
        if not math.isfinite(rho) or rho <= 0.0:
            raise ValueError('nonpositive_density')
        ux = (
            populations[1][index]
            - populations[3][index]
            + populations[5][index]
            - populations[6][index]
            - populations[7][index]
            + populations[8][index]
        ) / rho
        uy = (
            populations[2][index]
            - populations[4][index]
            + populations[5][index]
            + populations[6][index]
            - populations[7][index]
            - populations[8][index]
        ) / rho
        speed_sq = ux * ux + uy * uy
        for direction, ((cx, cy), weight) in enumerate(zip(_DIRECTIONS, _WEIGHTS, strict=True)):
            cu = cx * ux + cy * uy
            equilibrium = weight * rho * (1.0 + 3.0 * cu + 4.5 * cu * cu - 1.5 * speed_sq)
            post_collision[direction][index] = populations[direction][index] + relaxation * (
                equilibrium - populations[direction][index]
            )

    streamed = [[0.0] * cell_count for _ in _DIRECTIONS]
    for y in range(height):
        for x in range(width):
            index = y * width + x
            for direction, (cx, cy) in enumerate(_DIRECTIONS):
                nx = (x + cx) % width
                ny = y + cy
                if ny < 0 or ny >= height:
                    if boundary == 'periodic_xy':
                        ny %= height
                    else:
                        # Half-way bounce back at the y walls.  The
                        # bounce_back_y mode additionally models a tiny moving
                        # wall correction; periodic_x uses stationary walls.
                        reflected = post_collision[direction][index]
                        if boundary == 'bounce_back_y' and cx:
                            reflected += 6.0 * _WEIGHTS[direction] * cx * wall_speed * reflected
                        streamed[_OPPOSITE[direction]][index] += reflected
                        continue
                streamed[direction][ny * width + nx] += post_collision[direction][index]
    return streamed


def _checksum(
    density: list[list[float]],
    mass: float,
    mean_velocity: list[float],
    kinetic_energy: float,
) -> str:
    canonical = {
        'density': density,
        'kinetic_energy': kinetic_energy,
        'mass': mass,
        'mean_velocity': mean_velocity,
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return f'sha256:{hashlib.sha256(raw).hexdigest()}'


def solve_case(case: dict[str, Any]) -> dict[str, Any]:
    width, height = int(case['width']), int(case['height'])
    steps = int(case['steps'])
    relaxation = _number(case, 'relaxation', 0.8)
    boundary = str(case['boundary'])
    if not 2 <= width <= 512 or not 2 <= height <= 512 or not 1 <= steps <= 4096:
        raise ValueError('lattice_shape_or_steps_invalid')
    if not 0.05 <= relaxation < 2.0 or boundary not in {'periodic_x', 'periodic_xy', 'bounce_back_y'}:
        raise ValueError('lattice_parameters_invalid')
    wall_speed = _number(case, 'wall_speed', 0.002 if boundary == 'bounce_back_y' else 0.0)
    populations = _initial_distributions(case, width, height)
    for _ in range(steps):
        populations = _collide_and_stream(populations, width, height, relaxation, boundary, wall_speed)

    density: list[list[float]] = []
    mass = 0.0
    momentum_x = 0.0
    momentum_y = 0.0
    kinetic_energy = 0.0
    for y in range(height):
        row: list[float] = []
        for x in range(width):
            index = y * width + x
            rho = sum(population[index] for population in populations)
            if not math.isfinite(rho) or rho <= 0.0:
                raise ValueError('nonfinite_output')
            ux = (
                populations[1][index]
                - populations[3][index]
                + populations[5][index]
                - populations[6][index]
                - populations[7][index]
                + populations[8][index]
            ) / rho
            uy = (
                populations[2][index]
                - populations[4][index]
                + populations[5][index]
                + populations[6][index]
                - populations[7][index]
                - populations[8][index]
            ) / rho
            row.append(rho)
            mass += rho
            momentum_x += rho * ux
            momentum_y += rho * uy
            kinetic_energy += 0.5 * rho * (ux * ux + uy * uy)
        density.append(row)
    cell_count = float(width * height)
    mean_velocity = [momentum_x / cell_count, momentum_y / cell_count]
    return {
        'density': density,
        'mass': mass,
        'mean_velocity': mean_velocity,
        'kinetic_energy': kinetic_energy,
        'checksum': _checksum(density, mass, mean_velocity, kinetic_energy),
    }
