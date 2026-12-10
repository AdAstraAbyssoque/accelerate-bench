"""Complete feGRASS-derived sparsification and downstream PCG workflow.

The legacy edge-selection contract remains in ``legacy_solver``.  This module
adds the application stage that consumes the selected graph as a Laplacian
preconditioner and solves the original graph for every supplied right-hand
side.  The last vertex is pinned to remove the Laplacian null space.
"""

from __future__ import annotations

import math
from typing import Any

from legacy_solver import solve_case


CASE_KEYS = {
    "node_count", "edges", "recovery_count", "similarity_hops",
    "rhs_vectors", "pcg_relative_tolerance", "pcg_iteration_limit",
}


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _matvec(node_count: int, edges: list[dict[str, Any]], vector: list[float]) -> list[float]:
    result = [0.0] * (node_count - 1)
    for edge in edges:
        left, right, weight = edge["u"], edge["v"], float(edge["weight"])
        left_value = vector[left] if left < node_count - 1 else 0.0
        right_value = vector[right] if right < node_count - 1 else 0.0
        delta = weight * (left_value - right_value)
        if left < node_count - 1:
            result[left] += delta
        if right < node_count - 1:
            result[right] -= delta
    return result


def _dot(left: list[float], right: list[float]) -> float:
    return math.fsum(a * b for a, b in zip(left, right, strict=True))


def _selected_csr(node_count: int, edges: list[dict[str, Any]]) -> dict[str, list[Any]]:
    rows: list[list[tuple[int, float, int]]] = [[] for _ in range(node_count)]
    for edge in edges:
        u, v, weight, edge_id = edge["u"], edge["v"], float(edge["weight"]), edge["id"]
        rows[u].append((v, weight, edge_id))
        rows[v].append((u, weight, edge_id))
    row_offsets = [0]
    column_indices: list[int] = []
    weights: list[float] = []
    edge_ids: list[int] = []
    for row in rows:
        for column, weight, edge_id in sorted(row):
            column_indices.append(column)
            weights.append(weight)
            edge_ids.append(edge_id)
        row_offsets.append(len(column_indices))
    return {"row_offsets": row_offsets, "column_indices": column_indices, "weights": weights, "edge_ids": edge_ids}


def _factor_selected(node_count: int, selected: list[dict[str, Any]]) -> list[list[float]]:
    size = node_count - 1
    matrix = [[0.0] * size for _ in range(size)]
    for edge in selected:
        left, right, weight = edge["u"], edge["v"], float(edge["weight"])
        if left < size:
            matrix[left][left] += weight
        if right < size:
            matrix[right][right] += weight
        if left < size and right < size:
            matrix[left][right] -= weight
            matrix[right][left] -= weight
    lower = [[0.0] * size for _ in range(size)]
    for row in range(size):
        for column in range(row + 1):
            value = matrix[row][column] - math.fsum(lower[row][inner] * lower[column][inner] for inner in range(column))
            if row == column:
                if value <= 0.0 or not math.isfinite(value):
                    raise ValueError("invalid_sparse_preconditioner")
                lower[row][column] = math.sqrt(value)
            else:
                lower[row][column] = value / lower[column][column]
    return lower


def _apply_factor(lower: list[list[float]], vector: list[float]) -> list[float]:
    size = len(vector)
    forward = [0.0] * size
    for row in range(size):
        forward[row] = (vector[row] - math.fsum(lower[row][column] * forward[column] for column in range(row))) / lower[row][row]
    result = [0.0] * size
    for row in range(size - 1, -1, -1):
        result[row] = (forward[row] - math.fsum(lower[column][row] * result[column] for column in range(row + 1, size))) / lower[row][row]
    return result


def _pcg(node_count: int, edges: list[dict[str, Any]], factor: list[list[float]], rhs: list[float], tolerance: float, limit: int) -> dict[str, Any]:
    reduced_rhs = rhs[:-1]
    solution = [0.0] * (node_count - 1)
    residual = list(reduced_rhs)
    rhs_norm = math.sqrt(_dot(reduced_rhs, reduced_rhs))
    if rhs_norm == 0.0:
        return {"solution": solution + [0.0], "iterations": 0, "relative_residual": 0.0, "converged": True, "solution_history": [], "relative_residual_history": []}
    scaled = _apply_factor(factor, residual)
    direction = list(scaled)
    residual_scaled = _dot(residual, scaled)
    relative = 1.0
    iterations = 0
    solution_history = []
    relative_residual_history = []
    for iterations in range(1, limit + 1):
        product = _matvec(node_count, edges, direction)
        denominator = _dot(direction, product)
        if denominator <= 0.0 or not math.isfinite(denominator):
            raise ValueError("pcg_breakdown")
        alpha = residual_scaled / denominator
        solution = [value + alpha * step for value, step in zip(solution, direction, strict=True)]
        residual = [value - alpha * step for value, step in zip(residual, product, strict=True)]
        relative = math.sqrt(_dot(residual, residual)) / rhs_norm
        solution_history.append(solution + [0.0])
        relative_residual_history.append(relative)
        if relative <= tolerance:
            break
        scaled = _apply_factor(factor, residual)
        next_residual_scaled = _dot(residual, scaled)
        beta = next_residual_scaled / residual_scaled
        direction = [value + beta * old for value, old in zip(scaled, direction, strict=True)]
        residual_scaled = next_residual_scaled
    return {
        "solution": solution + [0.0],
        "iterations": iterations,
        "relative_residual": relative,
        "converged": relative <= tolerance,
        "solution_history": solution_history,
        "relative_residual_history": relative_residual_history,
    }


def run_workflow(case: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(case, dict) or set(case) != CASE_KEYS:
        raise ValueError("invalid_application_case_shape")
    nodes = case["node_count"]
    rhs_vectors = case["rhs_vectors"]
    tolerance = case["pcg_relative_tolerance"]
    limit = case["pcg_iteration_limit"]
    if (
        not isinstance(nodes, int) or isinstance(nodes, bool)
        or not isinstance(rhs_vectors, list) or not 2 <= len(rhs_vectors) <= 16
        or any(not isinstance(rhs, list) or len(rhs) != nodes or any(not _finite_number(v) for v in rhs) or abs(math.fsum(map(float, rhs))) > 1e-10 for rhs in rhs_vectors)
        or not _finite_number(tolerance) or not 0.0 < float(tolerance) < 1.0
        or not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 10000
    ):
        raise ValueError("invalid_application_solver_contract")
    legacy_case = {key: case[key] for key in ("node_count", "edges", "recovery_count", "similarity_hops")}
    sparsification = solve_case(legacy_case)
    selected_ids = set(sparsification["selected_edge_ids"])
    selected = [edge for edge in case["edges"] if edge["id"] in selected_ids]
    factor = _factor_selected(nodes, selected)
    solves = [_pcg(nodes, case["edges"], factor, [float(v) for v in rhs], float(tolerance), limit) for rhs in rhs_vectors]
    return {
        "schema": "accelbench.fegrass-application-output.v1",
        "sparsification": sparsification,
        "selected_csr": _selected_csr(nodes, selected),
        "preconditioner_factor": {"dimension": nodes - 1, "packed_lower": [factor[row][column] for row in range(nodes - 1) for column in range(row + 1)]},
        "solves": solves,
    }
