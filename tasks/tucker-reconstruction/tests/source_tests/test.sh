#!/usr/bin/env bash
set -euo pipefail

log_dir="${LOG_DIR:-/tmp/pac-tensor-candidate-test}"
mkdir -p "$log_dir"
cat >"$log_dir/metrics.json" <<'JSON'
{"schema":"accelbench.hidden-result.v2","formal_status":"not_formal","correct":false,"failure_reason":"candidate_not_formal"}
JSON
printf '%s\n' 'candidate_not_formal: hidden runner is intentionally absent' >&2
exit 125
