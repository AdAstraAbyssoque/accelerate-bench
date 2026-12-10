"""Bounded canonical ingestion for weighted edge lists and Matrix Market."""

from __future__ import annotations

import math


def _weight(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError("invalid_graph_weight")
    return value


def parse_graph(graph_format: str, graph_text: str) -> tuple[int, list[dict]]:
    if not isinstance(graph_text, str) or not 1 <= len(graph_text.encode("utf-8")) <= 64 * 1024 * 1024:
        raise ValueError("invalid_graph_text")
    lines = [line.strip() for line in graph_text.splitlines() if line.strip()]
    if graph_format == "weighted_edge_list":
        if not lines or not lines[0].startswith("nodes "):
            raise ValueError("edge_list_header")
        nodes = int(lines[0].split()[1])
        raw = []
        for line in lines[1:]:
            fields = line.split()
            if len(fields) != 4:
                raise ValueError("edge_list_row")
            edge_id, left, right = map(int, fields[:3])
            raw.append((edge_id, left, right, _weight(fields[3])))
    elif graph_format == "matrix_market":
        if not lines or lines[0].lower() != "%%matrixmarket matrix coordinate real symmetric":
            raise ValueError("matrix_market_header")
        content = [line for line in lines[1:] if not line.startswith("%")]
        if not content:
            raise ValueError("matrix_market_size")
        shape = content[0].split()
        if len(shape) != 3:
            raise ValueError("matrix_market_size")
        rows, columns, declared = map(int, shape)
        if rows != columns or declared != len(content) - 1:
            raise ValueError("matrix_market_size")
        nodes = rows
        raw = []
        for edge_id, line in enumerate(content[1:]):
            fields = line.split()
            if len(fields) != 3:
                raise ValueError("matrix_market_row")
            left, right = int(fields[0]) - 1, int(fields[1]) - 1
            raw.append((edge_id, left, right, _weight(fields[2])))
    else:
        raise ValueError("unsupported_graph_format")
    if not 4 <= nodes <= 200_000 or not nodes <= len(raw) <= 1_000_000:
        raise ValueError("graph_bounds")
    edges = []
    ids, pairs = set(), set()
    for edge_id, left, right, weight in raw:
        if left > right:
            left, right = right, left
        if edge_id < 0 or edge_id in ids or not 0 <= left < right < nodes or (left, right) in pairs:
            raise ValueError("invalid_graph_edge")
        ids.add(edge_id); pairs.add((left, right))
        edges.append({"id": edge_id, "u": left, "v": right, "weight": weight})
    return nodes, edges
