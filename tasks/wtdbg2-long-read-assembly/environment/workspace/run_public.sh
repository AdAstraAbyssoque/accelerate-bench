#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CASE="$ROOT/workloads/public/case"
python3 "$ROOT/prepare_dataset.py" "$ROOT/workloads/public/config.json" "$CASE" --seed 2026090701
"$ROOT/build_and_run.sh" "$CASE" "$ROOT/public-output"
python3 "$ROOT/validate_assembly.py" "$CASE/reference.fa" "$ROOT/public-output/assembly.ctg.fa" --reads "$CASE/reads.fa" --output-dir "$ROOT/public-output"
