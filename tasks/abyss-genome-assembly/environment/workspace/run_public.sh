#!/usr/bin/env bash
set -euo pipefail
R="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$R/submit.py" >/dev/null
exec python3 "$R/submit_public.py" "$R/submission.tar.gz"
