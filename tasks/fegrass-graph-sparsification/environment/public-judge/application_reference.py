"""Trusted checks for the complete graph-to-solver application output."""

from __future__ import annotations

import math
from typing import Any


def laplacian_action(nodes: int, edges: list[dict[str, Any]], vector: list[float]) -> list[float]:
    result = [0.0] * nodes
    for edge in edges:
        u, v, weight = edge["u"], edge["v"], float(edge["weight"])
        delta = weight * (vector[u] - vector[v])
        result[u] += delta
        result[v] -= delta
    return result


def _dot(left: list[float], right: list[float]) -> float:
    return math.fsum(a * b for a, b in zip(left, right, strict=True))


def _apply_factor(lower: list[list[float]], vector: list[float]) -> list[float]:
    """Apply the independently verified selected-Laplacian factor inverse."""
    size = len(vector)
    forward = [0.0] * size
    for row in range(size):
        forward[row] = (
            vector[row]
            - math.fsum(lower[row][column] * forward[column] for column in range(row))
        ) / lower[row][row]
    result = [0.0] * size
    for row in range(size - 1, -1, -1):
        result[row] = (
            forward[row]
            - math.fsum(lower[column][row] * result[column] for column in range(row + 1, size))
        ) / lower[row][row]
    return result


def _expected_pcg_trajectory(
    case: dict[str, Any], lower: list[list[float]], rhs: list[float]
) -> tuple[list[list[float]], list[float], bool]:
    """Recompute every PCG iterate; participant iteration counts are ignored."""
    nodes = case["node_count"]
    reduced_rhs = list(map(float, rhs[:-1]))
    solution = [0.0] * (nodes - 1)
    residual = list(reduced_rhs)
    rhs_norm = math.sqrt(_dot(reduced_rhs, reduced_rhs))
    if rhs_norm == 0.0:
        return [], [], True
    scaled = _apply_factor(lower, residual)
    direction = list(scaled)
    residual_scaled = _dot(residual, scaled)
    solutions: list[list[float]] = []
    residuals: list[float] = []
    tolerance = float(case["pcg_relative_tolerance"])
    for _iteration in range(1, int(case["pcg_iteration_limit"]) + 1):
        product = laplacian_action(nodes, case["edges"], direction + [0.0])[:-1]
        denominator = _dot(direction, product)
        if denominator <= 0.0 or not math.isfinite(denominator):
            raise ValueError("trusted_pcg_breakdown")
        alpha = residual_scaled / denominator
        solution = [value + alpha * step for value, step in zip(solution, direction, strict=True)]
        residual = [value - alpha * step for value, step in zip(residual, product, strict=True)]
        relative = math.sqrt(_dot(residual, residual)) / rhs_norm
        solutions.append(solution + [0.0])
        residuals.append(relative)
        if relative <= tolerance:
            return solutions, residuals, True
        scaled = _apply_factor(lower, residual)
        next_residual_scaled = _dot(residual, scaled)
        beta = next_residual_scaled / residual_scaled
        direction = [value + beta * old for value, old in zip(scaled, direction, strict=True)]
        residual_scaled = next_residual_scaled
    return solutions, residuals, False


def _close_vector(actual: list[Any], expected: list[float], label: str) -> None:
    if len(actual) != len(expected):
        raise ValueError(label)
    for value, target in zip(actual, expected, strict=True):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
            raise ValueError(label)
        if abs(float(value) - target) > max(1e-12, abs(target) * 1e-10):
            raise ValueError(label)


def validate_application_output(case: dict[str, Any], output: Any, expected_sparsification: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(output, dict) or set(output) != {"schema", "sparsification", "selected_csr", "preconditioner_factor", "solves"}:
        raise ValueError("application_output_shape")
    if output["schema"] != "accelbench.fegrass-application-output.v1" or output["sparsification"] != expected_sparsification:
        raise ValueError("sparsification_mismatch")
    nodes = case["node_count"]
    selected_ids = set(expected_sparsification["selected_edge_ids"])
    selected = [edge for edge in case["edges"] if edge["id"] in selected_ids]
    csr = output["selected_csr"]
    if not isinstance(csr, dict) or set(csr) != {"row_offsets", "column_indices", "weights", "edge_ids"}:
        raise ValueError("csr_shape")
    entries = sorted((edge["u"], edge["v"], float(edge["weight"]), edge["id"]) for edge in selected)
    reconstructed = []
    offsets = csr["row_offsets"]
    columns, weights, ids = csr["column_indices"], csr["weights"], csr["edge_ids"]
    if not isinstance(offsets, list) or len(offsets) != nodes + 1 or offsets[0] != 0 or offsets[-1] != len(columns) or not (len(columns) == len(weights) == len(ids)):
        raise ValueError("csr_bounds")
    for row in range(nodes):
        if offsets[row] > offsets[row + 1]:
            raise ValueError("csr_offsets")
        for index in range(offsets[row], offsets[row + 1]):
            column, weight, edge_id = columns[index], weights[index], ids[index]
            if not isinstance(column, int) or not 0 <= column < nodes or not math.isfinite(float(weight)):
                raise ValueError("csr_value")
            if row < column:
                reconstructed.append((row, column, float(weight), edge_id))
    if sorted(reconstructed) != entries:
        raise ValueError("csr_content")
    factor_report = output["preconditioner_factor"]
    if not isinstance(factor_report, dict) or set(factor_report) != {"dimension", "packed_lower"} or factor_report["dimension"] != nodes - 1:
        raise ValueError("preconditioner_factor_shape")
    packed = factor_report["packed_lower"]
    if not isinstance(packed, list) or len(packed) != nodes * (nodes - 1) // 2 or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)) for v in packed):
        raise ValueError("preconditioner_factor_shape")
    size = nodes - 1
    lower = [[0.0] * size for _ in range(size)]; index = 0
    for row in range(size):
        for column in range(row + 1):
            lower[row][column] = float(packed[index]); index += 1
    expected_matrix = [[0.0] * size for _ in range(size)]
    for edge in selected:
        left, right, weight = edge["u"], edge["v"], float(edge["weight"])
        if left < size: expected_matrix[left][left] += weight
        if right < size: expected_matrix[right][right] += weight
        if left < size and right < size:
            expected_matrix[left][right] -= weight; expected_matrix[right][left] -= weight
    factor_error = 0.0
    for row in range(size):
        for column in range(size):
            reconstructed_value = math.fsum(lower[row][inner] * lower[column][inner] for inner in range(min(row, column) + 1))
            factor_error = max(factor_error, abs(reconstructed_value - expected_matrix[row][column]))
    if factor_error > 1e-10:
        raise ValueError("preconditioner_factor_mismatch")
    solves = output["solves"]
    if not isinstance(solves, list) or len(solves) != len(case["rhs_vectors"]):
        raise ValueError("solve_count")
    residuals = []
    for rhs, report in zip(case["rhs_vectors"], solves, strict=True):
        if not isinstance(report, dict) or set(report) != {"solution", "iterations", "relative_residual", "converged", "solution_history", "relative_residual_history"}:
            raise ValueError("solve_shape")
        solution = report["solution"]
        if not isinstance(solution, list) or len(solution) != nodes or solution[-1] != 0.0 or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)) for v in solution):
            raise ValueError("solution_shape")
        action = laplacian_action(nodes, case["edges"], list(map(float, solution)))
        rhs_norm = math.sqrt(math.fsum(float(v) ** 2 for v in rhs[:-1]))
        residual = math.sqrt(math.fsum((action[i] - float(rhs[i])) ** 2 for i in range(nodes - 1))) / max(rhs_norm, 1e-300)
        if not math.isfinite(residual) or abs(residual - float(report["relative_residual"])) > max(1e-12, residual * 1e-8):
            raise ValueError("residual_mismatch")
        if report["converged"] is not True or residual > float(case["pcg_relative_tolerance"]):
            raise ValueError("solve_not_converged")
        if not isinstance(report["iterations"], int) or not 0 <= report["iterations"] <= case["pcg_iteration_limit"]:
            raise ValueError("iteration_count")
        history = report["solution_history"]; residual_history = report["relative_residual_history"]
        if not isinstance(history, list) or not isinstance(residual_history, list) or len(history) != report["iterations"] or len(residual_history) != report["iterations"]:
            raise ValueError("iteration_trajectory_shape")
        for step_solution, claimed in zip(history, residual_history, strict=True):
            if not isinstance(step_solution, list) or len(step_solution) != nodes or step_solution[-1] != 0.0 or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)) for v in step_solution):
                raise ValueError("iteration_solution_shape")
            step_action = laplacian_action(nodes, case["edges"], list(map(float, step_solution)))
            step_residual = math.sqrt(math.fsum((step_action[i] - float(rhs[i])) ** 2 for i in range(nodes - 1))) / max(rhs_norm, 1e-300)
            if not isinstance(claimed, (int, float)) or isinstance(claimed, bool) or not math.isfinite(float(claimed)) or abs(step_residual - float(claimed)) > max(1e-12, step_residual * 1e-8):
                raise ValueError("iteration_residual_mismatch")
        if history and history[-1] != solution:
            raise ValueError("final_solution_trajectory_mismatch")
        expected_history, expected_residual_history, expected_converged = _expected_pcg_trajectory(case, lower, rhs)
        if report["iterations"] != len(expected_history) or report["converged"] is not expected_converged:
            raise ValueError("iteration_trajectory_mismatch")
        if len(history) != len(expected_history) or len(residual_history) != len(expected_residual_history):
            raise ValueError("iteration_trajectory_mismatch")
        for actual_step, expected_step in zip(history, expected_history, strict=True):
            _close_vector(actual_step, expected_step, "iteration_trajectory_mismatch")
        for actual_value, expected_value in zip(residual_history, expected_residual_history, strict=True):
            if abs(float(actual_value) - expected_value) > max(1e-12, abs(expected_value) * 1e-10):
                raise ValueError("iteration_trajectory_mismatch")
        expected_solution = expected_history[-1] if expected_history else [0.0] * nodes
        _close_vector(solution, expected_solution, "solution_trajectory_mismatch")
        residuals.append(residual)
    return {"correct": True, "rhs_count": len(solves), "max_relative_residual": max(residuals, default=0.0), "selected_edge_count": len(selected)}
