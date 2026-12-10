#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$ROOT/submit.py" >/dev/null
exec python3 "$ROOT/submit_public.py" "$ROOT/submission.tar.gz"
