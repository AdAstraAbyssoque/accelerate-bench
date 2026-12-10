#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -lt 1 || "$#" -gt 2 ]]; then
  echo 'usage: submit_public.py solution.tar[.gz] [result.json]' >&2
  exit 2
fi

exec python3 "$(dirname -- "${BASH_SOURCE[0]}")/submit_public.py" "$@"
