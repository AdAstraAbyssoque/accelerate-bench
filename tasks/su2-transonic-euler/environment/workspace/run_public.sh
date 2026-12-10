#!/bin/bash
set -euo pipefail
exec python3 /app/public_eval.py --submission /app
