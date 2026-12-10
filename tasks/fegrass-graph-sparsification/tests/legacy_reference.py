"""Trusted reference for the independently specified feGRASS-derived v2 task."""

from __future__ import annotations

import json
import math
from collections import deque
from typing import Any

OUTPUT_KEYS = {
    'root',
    'tree_edge_ids',
    'recovered_edge_ids',
    'selected_edge_ids',
    'selected_edge_count',
    'checksum',
}
PARTICIPANT_CASE_KEYS = {'node_count', 'edges', 'recovery_count', 'similarity_hops'}


class _DSU:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, node: int) -> int:
        while self.parent[node] != node:
            self.parent[node] = self.parent[self.parent[node]]
            node = self.parent[node]
        return node

    def union(self, left: int, right: int) -> bool:
        left_root, right_root = self.find(left), self.find(right)
        if left_root == right_root:
            return False
        if self.rank[left_root] < self.rank[right_root]:
            left_root, right_root = right_root, left_root
        self.parent[right_root] = left_root
        if self.rank[left_root] == self.rank[right_root]:
            self.rank[left_root] += 1
        return True


def participant_case(case: dict[str, Any]) -> dict[str, Any]:
    """Project a fixture onto the only fields mounted in participant runtime."""

    return {key: case[key] for key in PARTICIPANT_CASE_KEYS}


def _validate(case: dict[str, Any]) -> tuple[int, list[dict[str, Any]], int, int]:
    nodes = case.get('node_count')
    edges = case.get('edges')
    recovery_count = case.get('recovery_count')
    similarity_hops = case.get('similarity_hops')
    if not isinstance(nodes, int) or isinstance(nodes, bool) or not 4 <= nodes <= 200_000:
        raise ValueError('invalid_node_count')
    if not isinstance(edges, list) or not nodes <= len(edges) <= 1_000_000:
        raise ValueError('invalid_edges')
    if (
        not isinstance(recovery_count, int)
        or isinstance(recovery_count, bool)
        or not 1 <= recovery_count <= len(edges) - nodes + 1
    ):
        raise ValueError('invalid_recovery_count')
    if not isinstance(similarity_hops, int) or isinstance(similarity_hops, bool) or not 0 <= similarity_hops <= 8:
        raise ValueError('invalid_similarity_hops')

    ids: set[int] = set()
    pairs: set[tuple[int, int]] = set()
    connectivity = _DSU(nodes)
    normalized: list[dict[str, Any]] = []
    for edge in edges:
        if not isinstance(edge, dict) or set(edge) != {'id', 'u', 'v', 'weight'}:
            raise ValueError('invalid_edge')
        edge_id, u, v, weight = edge['id'], edge['u'], edge['v'], edge['weight']
        if (
            not isinstance(edge_id, int)
            or isinstance(edge_id, bool)
            or edge_id < 0
            or edge_id in ids
            or not isinstance(u, int)
            or isinstance(u, bool)
            or not isinstance(v, int)
            or isinstance(v, bool)
            or not 0 <= u < v < nodes
            or (u, v) in pairs
            or not isinstance(weight, (int, float))
            or isinstance(weight, bool)
            or not math.isfinite(float(weight))
            or float(weight) <= 0.0
        ):
            raise ValueError('invalid_edge')
        ids.add(edge_id)
        pairs.add((u, v))
        connectivity.union(u, v)
        normalized.append({'id': edge_id, 'u': u, 'v': v, 'weight': float(weight)})
    if len({connectivity.find(node) for node in range(nodes)}) != 1:
        raise ValueError('graph_not_connected')
    return nodes, normalized, recovery_count, similarity_hops


def _graph_adjacency(nodes: int, edges: list[dict[str, Any]]) -> list[list[int]]:
    adjacency: list[list[int]] = [[] for _ in range(nodes)]
    for edge in edges:
        adjacency[edge['u']].append(edge['v'])
        adjacency[edge['v']].append(edge['u'])
    for neighbors in adjacency:
        neighbors.sort()
    return adjacency


def _bfs_distances(adjacency: list[list[int]], root: int) -> list[int]:
    distances = [-1] * len(adjacency)
    distances[root] = 0
    queue = deque([root])
    while queue:
        node = queue.popleft()
        for neighbor in adjacency[node]:
            if distances[neighbor] == -1:
                distances[neighbor] = distances[node] + 1
                queue.append(neighbor)
    if any(distance < 0 for distance in distances):
        raise ValueError('graph_not_connected')
    return distances


def _mewst(nodes: int, edges: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
    adjacency = _graph_adjacency(nodes, edges)
    degree = [len(neighbors) for neighbors in adjacency]
    volume = [0.0] * nodes
    for edge in edges:
        volume[edge['u']] += edge['weight']
        volume[edge['v']] += edge['weight']
    root = min(range(nodes), key=lambda node: (-volume[node], node))
    distance = _bfs_distances(adjacency, root)

    def effective_weight(edge: dict[str, Any]) -> float:
        denominator = distance[edge['u']] + distance[edge['v']]
        if denominator <= 0:
            raise ValueError('effective_weight_distance_invalid')
        return edge['weight'] * math.log(max(degree[edge['u']], degree[edge['v']])) / denominator

    dsu = _DSU(nodes)
    tree: list[dict[str, Any]] = []
    for edge in sorted(edges, key=lambda item: (-effective_weight(item), item['id'])):
        if dsu.union(edge['u'], edge['v']):
            tree.append(edge)
            if len(tree) == nodes - 1:
                break
    if len(tree) != nodes - 1:
        raise ValueError('mewst_construction_failed')
    return root, tree


def _rooted_tree(
    nodes: int, tree: list[dict[str, Any]], root: int
) -> tuple[list[list[tuple[int, float]]], list[int], list[int], list[float]]:
    adjacency: list[list[tuple[int, float]]] = [[] for _ in range(nodes)]
    for edge in tree:
        resistance = 1.0 / edge['weight']
        adjacency[edge['u']].append((edge['v'], resistance))
        adjacency[edge['v']].append((edge['u'], resistance))
    for neighbors in adjacency:
        neighbors.sort()
    parent = [-1] * nodes
    depth = [0] * nodes
    root_resistance = [0.0] * nodes
    parent[root] = root
    stack = [root]
    while stack:
        node = stack.pop()
        for neighbor, resistance in reversed(adjacency[node]):
            if parent[neighbor] != -1:
                continue
            parent[neighbor] = node
            depth[neighbor] = depth[node] + 1
            root_resistance[neighbor] = root_resistance[node] + resistance
            stack.append(neighbor)
    return adjacency, parent, depth, root_resistance


def _lca(left: int, right: int, parent: list[int], depth: list[int]) -> int:
    while depth[left] > depth[right]:
        left = parent[left]
    while depth[right] > depth[left]:
        right = parent[right]
    while left != right:
        left, right = parent[left], parent[right]
    return left


def _tree_resistance(
    left: int,
    right: int,
    parent: list[int],
    depth: list[int],
    root_resistance: list[float],
) -> float:
    ancestor = _lca(left, right, parent, depth)
    return root_resistance[left] + root_resistance[right] - 2.0 * root_resistance[ancestor]


def _neighborhood(adjacency: list[list[tuple[int, float]]], start: int, hops: int) -> set[int]:
    reached = {start}
    frontier = {start}
    for _ in range(hops):
        following = {neighbor for node in frontier for neighbor, _ in adjacency[node] if neighbor not in reached}
        reached.update(following)
        frontier = following
        if not frontier:
            break
    return reached


def _crosses(edge: dict[str, Any], vertices: set[int]) -> bool:
    return (edge['u'] in vertices) != (edge['v'] in vertices)


def _canonical(result: dict[str, Any]) -> bytes:
    payload = {
        'recovered_edge_ids': result['recovered_edge_ids'],
        'root': result['root'],
        'selected_edge_ids': result['selected_edge_ids'],
        'tree_edge_ids': result['tree_edge_ids'],
    }
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _fnv1a64(data: bytes) -> str:
    value = 0xCBF29CE484222325
    for byte in data:
        value ^= byte
        value = (value * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f'fnv1a64:{value:016x}'


def expected_output(case: dict[str, Any]) -> dict[str, Any]:
    nodes, edges, recovery_count, similarity_hops = _validate(case)
    root, tree = _mewst(nodes, edges)
    tree_ids = {edge['id'] for edge in tree}
    adjacency, parent, depth, root_resistance = _rooted_tree(nodes, tree, root)
    off_tree = [edge for edge in edges if edge['id'] not in tree_ids]
    ranked = sorted(
        off_tree,
        key=lambda edge: (
            -edge['weight'] * _tree_resistance(edge['u'], edge['v'], parent, depth, root_resistance),
            edge['id'],
        ),
    )
    marked: set[int] = set()
    recovered: list[int] = []
    for edge in ranked:
        if len(recovered) == recovery_count:
            break
        if edge['id'] in marked:
            continue
        recovered.append(edge['id'])
        high = _neighborhood(adjacency, edge['u'], similarity_hops)
        low = _neighborhood(adjacency, edge['v'], similarity_hops)
        marked.update(
            candidate['id']
            for candidate in off_tree
            if candidate['id'] != edge['id'] and (_crosses(candidate, high) or _crosses(candidate, low))
        )
    tree_edge_ids = sorted(tree_ids)
    selected_edge_ids = sorted(tree_ids | set(recovered))
    result = {
        'root': root,
        'tree_edge_ids': tree_edge_ids,
        'recovered_edge_ids': recovered,
        'selected_edge_ids': selected_edge_ids,
        'selected_edge_count': len(selected_edge_ids),
        'checksum': '',
    }
    result['checksum'] = _fnv1a64(_canonical(result))
    return result


def _energy(edges: list[dict[str, Any]], vector: list[float]) -> float:
    return sum(edge['weight'] * (vector[edge['u']] - vector[edge['v']]) ** 2 for edge in edges)


def _reduced_laplacian(nodes: int, edges: list[dict[str, Any]]) -> list[list[float]]:
    size = nodes - 1
    matrix = [[0.0] * size for _ in range(size)]
    for edge in edges:
        left, right, weight = edge['u'], edge['v'], edge['weight']
        if left < size:
            matrix[left][left] += weight
        if right < size:
            matrix[right][right] += weight
        if left < size and right < size:
            matrix[left][right] -= weight
            matrix[right][left] -= weight
    return matrix


def _cholesky(matrix: list[list[float]]) -> list[list[float]]:
    size = len(matrix)
    lower = [[0.0] * size for _ in range(size)]
    for row in range(size):
        for column in range(row + 1):
            value = matrix[row][column] - sum(lower[row][inner] * lower[column][inner] for inner in range(column))
            if row == column:
                if value <= 0.0 or not math.isfinite(value):
                    raise ValueError('preconditioner_not_spd')
                lower[row][column] = math.sqrt(value)
            else:
                lower[row][column] = value / lower[column][column]
    return lower


def _precondition(lower: list[list[float]], vector: list[float]) -> list[float]:
    size = len(vector)
    forward = [0.0] * size
    for row in range(size):
        forward[row] = (vector[row] - sum(lower[row][column] * forward[column] for column in range(row))) / lower[row][
            row
        ]
    result = [0.0] * size
    for row in range(size - 1, -1, -1):
        result[row] = (
            forward[row] - sum(lower[column][row] * result[column] for column in range(row + 1, size))
        ) / lower[row][row]
    return result


def _matvec(matrix: list[list[float]], vector: list[float]) -> list[float]:
    return [sum(value * component for value, component in zip(row, vector, strict=True)) for row in matrix]


def _dot(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _pcg_iterations(
    matrix: list[list[float]],
    preconditioner: list[list[float]],
    rhs: list[float],
    relative_tolerance: float,
    iteration_limit: int,
) -> tuple[int, float]:
    solution = [0.0] * len(rhs)
    residual = list(rhs)
    rhs_norm = math.sqrt(_dot(rhs, rhs))
    if rhs_norm == 0.0:
        return 0, 0.0
    lower = _cholesky(preconditioner)
    z = _precondition(lower, residual)
    direction = list(z)
    residual_z = _dot(residual, z)
    for iteration in range(1, iteration_limit + 1):
        product = _matvec(matrix, direction)
        denominator = _dot(direction, product)
        if denominator <= 0.0 or not math.isfinite(denominator):
            raise ValueError('pcg_breakdown')
        alpha = residual_z / denominator
        solution = [value + alpha * step for value, step in zip(solution, direction, strict=True)]
        residual = [value - alpha * step for value, step in zip(residual, product, strict=True)]
        relative_residual = math.sqrt(_dot(residual, residual)) / rhs_norm
        if relative_residual <= relative_tolerance:
            return iteration, relative_residual
        z = _precondition(lower, residual)
        next_residual_z = _dot(residual, z)
        beta = next_residual_z / residual_z
        direction = [value + beta * old for value, old in zip(z, direction, strict=True)]
        residual_z = next_residual_z
    return iteration_limit, math.sqrt(_dot(residual, residual)) / rhs_norm


def host_diagnostics(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Compute host-owned scientific diagnostics; participants cannot report them."""

    nodes, edges, _, _ = _validate(case)
    selected_ids = set(result['selected_edge_ids'])
    selected = [edge for edge in edges if edge['id'] in selected_ids]
    probes = case.get('diagnostic_probes')
    if (
        not isinstance(probes, list)
        or len(probes) < 2
        or any(
            not isinstance(probe, list)
            or len(probe) != nodes
            or any(
                not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value))
                for value in probe
            )
            for probe in probes
        )
    ):
        raise ValueError('diagnostic_probes_invalid')
    errors = []
    for raw_probe in probes:
        probe = [float(value) for value in raw_probe]
        original = _energy(edges, probe)
        reduced = _energy(selected, probe)
        errors.append(abs(reduced - original) / max(abs(original), 1e-12))
    max_probe_error = max(errors)
    tolerance = case.get('spectral_tolerance')
    if (
        not isinstance(tolerance, (int, float))
        or isinstance(tolerance, bool)
        or not math.isfinite(float(tolerance))
        or float(tolerance) <= 0.0
    ):
        raise ValueError('spectral_tolerance_invalid')
    raw_rhs = case.get('pcg_rhs')
    relative_tolerance = case.get('pcg_relative_tolerance')
    iteration_limit = case.get('pcg_iteration_limit')
    if (
        not isinstance(raw_rhs, list)
        or len(raw_rhs) != nodes
        or any(
            not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value))
            for value in raw_rhs
        )
        or abs(sum(float(value) for value in raw_rhs)) > 1e-10
        or not isinstance(relative_tolerance, (int, float))
        or isinstance(relative_tolerance, bool)
        or not 0.0 < float(relative_tolerance) < 1.0
        or not isinstance(iteration_limit, int)
        or isinstance(iteration_limit, bool)
        or not 1 <= iteration_limit <= 10_000
    ):
        raise ValueError('pcg_contract_invalid')
    matrix = _reduced_laplacian(nodes, edges)
    preconditioner = _reduced_laplacian(nodes, selected)
    iterations, relative_residual = _pcg_iterations(
        matrix,
        preconditioner,
        [float(value) for value in raw_rhs[:-1]],
        float(relative_tolerance),
        iteration_limit,
    )
    return {
        'max_probe_error': max_probe_error,
        'spectral_tolerance': float(tolerance),
        'spectral_gate_passed': max_probe_error <= float(tolerance),
        'connected_spanning_subgraph': len(result['tree_edge_ids']) == nodes - 1,
        'pcg_iterations': iterations,
        'pcg_relative_residual': relative_residual,
        'pcg_iteration_limit': iteration_limit,
        'pcg_gate_passed': relative_residual <= float(relative_tolerance),
    }


def close_output(actual: Any, expected: dict[str, Any]) -> bool:
    if not isinstance(actual, dict) or set(actual) != OUTPUT_KEYS:
        return False
    for key in ('tree_edge_ids', 'selected_edge_ids'):
        values = actual.get(key)
        if (
            not isinstance(values, list)
            or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values)
            or values != sorted(set(values))
        ):
            return False
    recovered = actual.get('recovered_edge_ids')
    if (
        not isinstance(recovered, list)
        or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in recovered)
        or len(recovered) != len(set(recovered))
    ):
        return False
    if not isinstance(actual.get('root'), int) or isinstance(actual.get('root'), bool) or actual['root'] < 0:
        return False
    if (
        not isinstance(actual.get('selected_edge_count'), int)
        or isinstance(actual.get('selected_edge_count'), bool)
        or actual['selected_edge_count'] != len(actual['selected_edge_ids'])
    ):
        return False
    if actual.get('checksum') != _fnv1a64(_canonical(actual)):
        return False
    return actual == expected
