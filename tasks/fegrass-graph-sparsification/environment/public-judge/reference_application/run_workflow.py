#!/usr/bin/env python3
"""JSON stdin entry point for the complete application workflow."""

from __future__ import annotations

import json
import sys

from application_solver import run_workflow
from graph_io import parse_graph


def main() -> int:
    request = json.load(sys.stdin)
    if not isinstance(request, dict) or set(request) != {
        "graph_format", "graph_text", "recovery_count", "similarity_hops",
        "rhs_vectors", "pcg_relative_tolerance", "pcg_iteration_limit",
    }:
        raise ValueError("invalid_workflow_request")
    nodes, edges = parse_graph(request.pop("graph_format"), request.pop("graph_text"))
    request["node_count"] = nodes
    request["edges"] = edges
    json.dump(run_workflow(request), sys.stdout, sort_keys=True, separators=(",", ":"), allow_nan=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
