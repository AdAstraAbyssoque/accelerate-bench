#!/usr/bin/env bash
set -euo pipefail
[[ "$#" -ge 1 && "$#" -le 2 ]] || { echo 'usage: run_public.sh solution.tar[.gz] [result.json]' >&2; exit 2; }
if [[ "$#" -eq 2 ]]; then exec python3 "$(dirname -- "${BASH_SOURCE[0]}")/submit_public.py" "$1" >"$2"; fi
exec python3 "$(dirname -- "${BASH_SOURCE[0]}")/submit_public.py" "$1"
