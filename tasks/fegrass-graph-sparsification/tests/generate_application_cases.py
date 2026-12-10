"""Generate reproducible development cases; final private seeds stay verifier-owned."""

from __future__ import annotations

import math
import random


def generate_case(seed: int, nodes: int, family: str) -> dict:
    rng = random.Random(seed)
    pairs = {(i, i + 1) for i in range(nodes - 1)}
    target = nodes * (4 if family == "mesh_chords" else 3)
    while len(pairs) < target:
        if family == "mesh_chords":
            left = rng.randrange(nodes)
            span = rng.randint(2, max(2, min(12, nodes - 1)))
            right = min(nodes - 1, left + span)
        else:
            left, right = rng.sample(range(nodes), 2)
            if left > right:
                left, right = right, left
        if left != right:
            pairs.add((left, right))
    edges = [{"id": index, "u": u, "v": v, "weight": round(rng.uniform(0.2, 3.0), 9)} for index, (u, v) in enumerate(sorted(pairs))]
    rng.shuffle(edges)
    rhs_vectors = []
    for _ in range(3):
        rhs = [rng.randint(-9, 9) for _ in range(nodes - 1)]
        rhs.append(-sum(rhs))
        rhs_vectors.append(rhs)
    return {
        "node_count": nodes,
        "edges": edges,
        "recovery_count": min(nodes // 2, len(edges) - nodes + 1),
        "similarity_hops": 2 if family == "mesh_chords" else 3,
        "rhs_vectors": rhs_vectors,
        "pcg_relative_tolerance": 1e-9,
        "pcg_iteration_limit": max(80, nodes * 2),
    }
