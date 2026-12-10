"""Readable baseline for the independently specified feGRASS-derived v2 task.

This implementation intentionally uses parent walking for tree resistance and
bounded BFS sets for similarity marking. Participants may replace it with an
equivalent faster implementation, for example binary-lifting LCA and compact
bitsets, without changing the exact output contract.
"""

from __future__ import annotations

import json
import math
from collections import deque
from typing import Any


class _Components:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, node: int) -> int:
        if self.parent[node] != node:
            self.parent[node] = self.find(self.parent[node])
        return self.parent[node]

    def join(self, left: int, right: int) -> bool:
        left, right = self.find(left), self.find(right)
        if left == right:
            return False
        self.parent[right] = left
        return True


def _validate(case: dict[str, Any]) -> tuple[int, list[dict[str, Any]], int, int]:
    if set(case) != {'node_count', 'edges', 'recovery_count', 'similarity_hops'}:
        raise ValueError('invalid_case_shape')
    nodes, edges = case['node_count'], case['edges']
    recovery_count, similarity_hops = case['recovery_count'], case['similarity_hops']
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
    components = _Components(nodes)
    normalized = []
    for raw in edges:
        if not isinstance(raw, dict) or set(raw) != {'id', 'u', 'v', 'weight'}:
            raise ValueError('invalid_edge')
        edge_id, u, v, weight = raw['id'], raw['u'], raw['v'], raw['weight']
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
        components.join(u, v)
        normalized.append({'id': edge_id, 'u': u, 'v': v, 'weight': float(weight)})
    if len({components.find(node) for node in range(nodes)}) != 1:
        raise ValueError('graph_not_connected')
    return nodes, normalized, recovery_count, similarity_hops


def _plain_adjacency(nodes: int, edges: list[dict[str, Any]]) -> list[list[int]]:
    adjacency = [[] for _ in range(nodes)]
    for edge in edges:
        adjacency[edge['u']].append(edge['v'])
        adjacency[edge['v']].append(edge['u'])
    for row in adjacency:
        row.sort()
    return adjacency


def _distances(adjacency: list[list[int]], root: int) -> list[int]:
    distance = [-1] * len(adjacency)
    distance[root] = 0
    queue = deque([root])
    while queue:
        node = queue.popleft()
        for neighbor in adjacency[node]:
            if distance[neighbor] < 0:
                distance[neighbor] = distance[node] + 1
                queue.append(neighbor)
    return distance


def _tree_path_resistance(
    left: int,
    right: int,
    parent: list[int],
    depth: list[int],
    resistance_to_parent: list[float],
) -> float:
    total = 0.0
    while depth[left] > depth[right]:
        total += resistance_to_parent[left]
        left = parent[left]
    while depth[right] > depth[left]:
        total += resistance_to_parent[right]
        right = parent[right]
    while left != right:
        total += resistance_to_parent[left] + resistance_to_parent[right]
        left, right = parent[left], parent[right]
    return total


def _nearby(tree: list[list[tuple[int, float]]], start: int, hops: int) -> set[int]:
    distance = {start: 0}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        if distance[node] == hops:
            continue
        for neighbor, _ in tree[node]:
            if neighbor not in distance:
                distance[neighbor] = distance[node] + 1
                queue.append(neighbor)
    return set(distance)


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


def solve_case(case: dict[str, Any]) -> dict[str, Any]:
    nodes, edges, recovery_count, similarity_hops = _validate(case)
    graph = _plain_adjacency(nodes, edges)
    degree = [len(row) for row in graph]
    volume = [0.0] * nodes
    for edge in edges:
        volume[edge['u']] += edge['weight']
        volume[edge['v']] += edge['weight']
    root = min(range(nodes), key=lambda node: (-volume[node], node))
    distance = _distances(graph, root)

    def priority(edge: dict[str, Any]) -> tuple[float, int]:
        effective = (
            edge['weight']
            * math.log(max(degree[edge['u']], degree[edge['v']]))
            / (distance[edge['u']] + distance[edge['v']])
        )
        return -effective, edge['id']

    components = _Components(nodes)
    tree_edges = []
    for edge in sorted(edges, key=priority):
        if components.join(edge['u'], edge['v']):
            tree_edges.append(edge)
            if len(tree_edges) == nodes - 1:
                break
    tree_ids = {edge['id'] for edge in tree_edges}
    tree: list[list[tuple[int, float]]] = [[] for _ in range(nodes)]
    for edge in tree_edges:
        resistance = 1.0 / edge['weight']
        tree[edge['u']].append((edge['v'], resistance))
        tree[edge['v']].append((edge['u'], resistance))
    for row in tree:
        row.sort()

    parent = [-1] * nodes
    depth = [0] * nodes
    resistance_to_parent = [0.0] * nodes
    parent[root] = root
    stack = [root]
    while stack:
        node = stack.pop()
        for neighbor, resistance in reversed(tree[node]):
            if parent[neighbor] >= 0:
                continue
            parent[neighbor] = node
            depth[neighbor] = depth[node] + 1
            resistance_to_parent[neighbor] = resistance
            stack.append(neighbor)

    off_tree = [edge for edge in edges if edge['id'] not in tree_ids]
    off_tree.sort(
        key=lambda edge: (
            -edge['weight'] * _tree_path_resistance(edge['u'], edge['v'], parent, depth, resistance_to_parent),
            edge['id'],
        )
    )
    marked: set[int] = set()
    recovered: list[int] = []
    for edge in off_tree:
        if len(recovered) == recovery_count:
            break
        if edge['id'] in marked:
            continue
        recovered.append(edge['id'])
        high = _nearby(tree, edge['u'], similarity_hops)
        low = _nearby(tree, edge['v'], similarity_hops)
        for candidate in off_tree:
            if candidate['id'] == edge['id']:
                continue
            if ((candidate['u'] in high) != (candidate['v'] in high)) or (
                (candidate['u'] in low) != (candidate['v'] in low)
            ):
                marked.add(candidate['id'])

    result = {
        'root': root,
        'tree_edge_ids': sorted(tree_ids),
        'recovered_edge_ids': recovered,
        'selected_edge_ids': sorted(tree_ids | set(recovered)),
        'selected_edge_count': len(tree_ids | set(recovered)),
        'checksum': '',
    }
    result['checksum'] = _fnv1a64(_canonical(result))
    return result
