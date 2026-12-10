"""Independent Python reference for the MPAS standard tracer-advection seam."""

from __future__ import annotations

import math
from typing import Any


def _vflux4(q_im2: float, q_im1: float, q_i: float, q_ip1: float, w: float) -> float:
    return w * (7.0 * (q_i + q_im1) - (q_ip1 + q_im2)) / 12.0


def _vflux3(
    q_im2: float,
    q_im1: float,
    q_i: float,
    q_ip1: float,
    w: float,
    coefficient: float,
) -> float:
    return (
        w * (7.0 * (q_i + q_im1) - (q_ip1 + q_im2)) - coefficient * abs(w) * ((q_ip1 - q_im2) - 3.0 * (q_i - q_im1))
    ) / 12.0


def _validate_case(case: dict[str, Any]) -> tuple[int, int, int, int, int, int, int]:
    fields = (
        'n_cells',
        'n_vert_levels',
        'n_tracers',
        'repetitions',
        'horizontal_order',
        'vertical_order',
        'seed',
    )
    values: list[int] = []
    for field in fields:
        value = case.get(field)
        if type(value) is not int:
            raise ValueError('native_case_invalid')
        values.append(value)
    n_cells, n_vert, n_tracers, repetitions, horizontal_order, vertical_order, seed = values
    if not 4 <= n_cells <= 4096 or not 4 <= n_vert <= 64 or not 1 <= n_tracers <= 16:
        raise ValueError('native_case_invalid')
    if not 1 <= repetitions <= 2_000_000:
        raise ValueError('native_case_invalid')
    if horizontal_order not in {2, 3, 4} or vertical_order not in {2, 3, 4}:
        raise ValueError('native_case_invalid')
    if type(case.get('explicit_options')) is not bool:
        raise ValueError('native_case_invalid')
    return n_cells, n_vert, n_tracers, repetitions, horizontal_order, vertical_order, seed


def expected_output(case: dict[str, Any]) -> tuple[float, float, float]:
    """Compute the three driver aggregates without calling participant code."""

    n_cells, n_vert, n_tracers, repetitions, horizontal_order, vertical_order, seed = _validate_case(case)
    area = [0.0] + [1.0 + 0.025 * ((cell + seed) % 9) for cell in range(1, n_cells + 1)]
    dv_edge = [0.0] + [1.0 + 0.015 * ((edge + seed) % 7) for edge in range(1, n_cells + 1)]
    vertical_size = [[0.0] * (n_cells + 1) for _ in range(n_vert + 1)]
    for level in range(1, n_vert + 1):
        for cell in range(1, n_cells + 1):
            vertical_size[level][cell] = 0.8 + 0.02 * ((level + cell) % 11)

    tracers = [[[0.0] * (n_cells + 1) for _ in range(n_vert + 1)] for _ in range(n_tracers + 1)]
    for tracer in range(1, n_tracers + 1):
        for level in range(1, n_vert + 1):
            for cell in range(1, n_cells + 1):
                tracers[tracer][level][cell] = 0.55 + 0.23 * math.sin(
                    0.017 * (seed + 13 * tracer + 17 * level + 19 * cell)
                )

    normal_flux = [[0.0] * (n_cells + 1) for _ in range(n_vert + 1)]
    for level in range(1, n_vert + 1):
        for edge in range(1, n_cells + 1):
            normal_flux[level][edge] = 0.035 * math.cos(0.013 * (seed + 11 * level + 7 * edge))
    vertical_velocity = [[0.0] * (n_cells + 1) for _ in range(n_vert + 2)]
    for level in range(2, n_vert + 1):
        for cell in range(1, n_cells + 1):
            vertical_velocity[level][cell] = 0.018 * math.sin(0.019 * (seed + 5 * level + 3 * cell))

    tendency = [[[0.0] * (n_cells + 1) for _ in range(n_vert + 1)] for _ in range(n_tracers + 1)]
    horizontal_mask = 0 if horizontal_order == 2 else 1
    for tracer in range(1, n_tracers + 1):
        vertical_flux = [[0.0] * (n_cells + 1) for _ in range(n_vert + 2)]
        for cell in range(1, n_cells + 1):
            level = 2
            weight_k = vertical_size[level - 1][cell] / (vertical_size[level][cell] + vertical_size[level - 1][cell])
            weight_km1 = vertical_size[level][cell] / (vertical_size[level][cell] + vertical_size[level - 1][cell])
            vertical_flux[level][cell] = vertical_velocity[level][cell] * (
                weight_k * tracers[tracer][level][cell] + weight_km1 * tracers[tracer][level - 1][cell]
            )
            for level in range(3, n_vert):
                values = (
                    tracers[tracer][level - 2][cell],
                    tracers[tracer][level - 1][cell],
                    tracers[tracer][level][cell],
                    tracers[tracer][level + 1][cell],
                    vertical_velocity[level][cell],
                )
                if vertical_order == 4:
                    vertical_flux[level][cell] = _vflux4(*values)
                elif vertical_order == 3:
                    coefficient = 0.25 if horizontal_order == 3 else 0.0
                    vertical_flux[level][cell] = _vflux3(*values, coefficient)
                else:
                    weight_k = vertical_size[level - 1][cell] / (
                        vertical_size[level][cell] + vertical_size[level - 1][cell]
                    )
                    weight_km1 = vertical_size[level][cell] / (
                        vertical_size[level][cell] + vertical_size[level - 1][cell]
                    )
                    vertical_flux[level][cell] = vertical_velocity[level][cell] * (
                        weight_k * tracers[tracer][level][cell] + weight_km1 * tracers[tracer][level - 1][cell]
                    )
            level = n_vert
            weight_k = vertical_size[level - 1][cell] / (vertical_size[level][cell] + vertical_size[level - 1][cell])
            weight_km1 = vertical_size[level][cell] / (vertical_size[level][cell] + vertical_size[level - 1][cell])
            vertical_flux[level][cell] = vertical_velocity[level][cell] * (
                weight_k * tracers[tracer][level][cell] + weight_km1 * tracers[tracer][level - 1][cell]
            )

        horizontal_flux = [[0.0] * (n_cells + 1) for _ in range(n_vert + 1)]
        for edge in range(1, n_cells + 1):
            cell1 = edge
            cell2 = edge % n_cells + 1
            previous = (edge - 2) % n_cells + 1
            next_cell = (edge + 1) % n_cells + 1
            cells = (cell1, cell2, previous, next_cell)
            coefficients = tuple(dv_edge[edge] * value for value in (0.31, 0.29, 0.21, 0.19))
            third_coefficients = tuple(dv_edge[edge] * value for value in (0.11, -0.09, 0.07, -0.05))
            for level in range(1, n_vert + 1):
                flux = (
                    ((horizontal_mask + 1) & 1)
                    * (dv_edge[edge] * 0.5)
                    * normal_flux[level][edge]
                    * (tracers[tracer][level][cell1] + tracers[tracer][level][cell2])
                )
                if horizontal_order != 2:
                    direction = 1.0 if normal_flux[level][edge] >= 0.0 else -1.0
                    for index, cell in enumerate(cells):
                        third_order_coefficient = 0.25 if horizontal_order == 3 else 0.0
                        tracer_weight = normal_flux[level][edge] * (
                            coefficients[index] + third_order_coefficient * direction * third_coefficients[index]
                        )
                        flux += tracer_weight * tracers[tracer][level][cell]
                horizontal_flux[level][edge] = flux

        for cell in range(1, n_cells + 1):
            outgoing = cell
            incoming = (cell - 2) % n_cells + 1
            for level in range(1, n_vert + 1):
                value = 0.0
                value += -horizontal_flux[level][outgoing] / area[cell]
                value += horizontal_flux[level][incoming] / area[cell]
                value += vertical_flux[level + 1][cell] - vertical_flux[level][cell]
                tendency[tracer][level][cell] = value

    base_checksum = 0.0
    base_squares = 0.0
    base_sum = 0.0
    for cell in range(1, n_cells + 1):
        for level in range(1, n_vert + 1):
            for tracer in range(1, n_tracers + 1):
                value = tendency[tracer][level][cell]
                weight = (1 + ((3 * tracer + 5 * level + 7 * cell) % 17)) / 17.0
                base_checksum += value * weight
                base_squares += value * value
                base_sum += value

    factor_sum = 0.0
    factor_square_sum = 0.0
    final_factor = 0.0
    for repetition in range(1, repetitions + 1):
        final_factor = 1.0 + 1.0e-6 * ((repetition + seed) % 17)
        factor_sum += final_factor
        factor_square_sum += final_factor * final_factor
    return (
        base_checksum * factor_sum,
        base_squares * factor_square_sum,
        base_sum * final_factor,
    )


def close_output(actual: tuple[float, float, float], expected: tuple[float, float, float]) -> bool:
    if len(actual) != 3 or any(not math.isfinite(value) for value in actual):
        return False
    return all(
        math.isclose(observed, target, rel_tol=2.0e-9, abs_tol=2.0e-10)
        for observed, target in zip(actual, expected, strict=True)
    )
