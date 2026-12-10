#!/usr/bin/env bash
set -euo pipefail

# Harbor mounts the participant's one-file workspace at APP_DIR.  The public
# API intentionally has no profile/seed/baseline selectors; those are host
# decisions and are never accepted from the participant process.
if [[ "$#" -ne 0 ]]; then
  echo 'usage: run_public.sh' >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-/app}"
LOG_DIR="${LOG_DIR:-/logs/verifier}"
exec python3 "${SCRIPT_DIR}/submit_oj.py" \
  --submission-dir "${APP_DIR}" \
  --log-dir "${LOG_DIR}"
