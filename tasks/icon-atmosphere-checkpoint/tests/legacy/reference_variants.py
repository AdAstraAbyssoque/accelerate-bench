"""Exact retained ICON supplementary-input generator, without identity fields."""
from __future__ import annotations

import json
import random


def reference_variants(slug: str, case: dict, count: int, seed: int) -> list[dict]:
    if slug != "icon_cpu" or not 1 <= count <= 512:
        raise ValueError("unsupported_variant_request")
    random_source = random.Random(seed)
    variants = []
    for _ in range(count):
        value = json.loads(json.dumps(case))
        value["field"] = [
            [entry + random_source.uniform(0.0, 0.02) for entry in row]
            for row in value["field"]
        ]
        variants.append(value)
    return variants
