#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/app}"
TESTS_DIR="${TESTS_DIR:-/tests}"
LOG_DIR="${LOG_DIR:-/logs/verifier}"

mkdir -p "${LOG_DIR}"
rm -f "${LOG_DIR}/reward.txt" "${LOG_DIR}/reward.json" "${LOG_DIR}/metrics.json" "${LOG_DIR}/ctrf.json"
export CUDA_VISIBLE_DEVICES=""
ASC26_SOLVER_THREADS="${ASC26_SOLVER_THREADS:-$(nproc 2>/dev/null || echo 4)}"
export ASC26_SOLVER_THREADS
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-${ASC26_SOLVER_THREADS}}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-${ASC26_SOLVER_THREADS}}"
export RAYON_NUM_THREADS="${RAYON_NUM_THREADS:-${ASC26_SOLVER_THREADS}}"

if [ -n "${PUBLIC_JUDGE_REQUEST_ID:-}" ]; then
  # This checkout script is retained for local/legacy migration smoke only.
  # Formal v2 requests are routed through environment/public_oj/run_public.sh;
  # the provider's host-only judge owns hidden evaluation and never
  # reinterprets a public request as a hidden profile/seed invocation.
  python3 - "${LOG_DIR}" <<'PY'
import json
import sys
from pathlib import Path

log_dir = Path(sys.argv[1])
payload = {
    'correct': False,
    'reward': 0.0,
    'failure_reason': 'public_harness_unavailable',
}
(log_dir / 'reward.txt').write_text('0.0\n', encoding='utf-8')
(log_dir / 'reward.json').write_text(json.dumps({'reward': 0.0}) + '\n', encoding='utf-8')
(log_dir / 'metrics.json').write_text(json.dumps(payload) + '\n', encoding='utf-8')
PY
  exit 125
fi

if [ -f "${APP_DIR}/build.sh" ]; then
  chmod +x "${APP_DIR}/build.sh"
  build_start="$(python3 -c 'import time; print(time.perf_counter())')"
  set +e
  (cd "${APP_DIR}" && timeout "${ASC26_BUILD_TIMEOUT_SECONDS:-180}" bash ./build.sh) \
    >"${LOG_DIR}/build_stdout.txt" \
    2>"${LOG_DIR}/build_stderr.txt"
  build_rc="$?"
  set -e
  build_end="$(python3 -c 'import time; print(time.perf_counter())')"
  export ASC26_BUILD_RUNTIME_SECONDS="$(
    BUILD_START="${build_start}" BUILD_END="${build_end}" \
      python3 -c 'import os; print(float(os.environ["BUILD_END"]) - float(os.environ["BUILD_START"]))'
  )"
  if [ "${build_rc}" -ne 0 ]; then
    BUILD_RC="${build_rc}" LOG_DIR="${LOG_DIR}" python3 - <<'PY'
import json
import os
from pathlib import Path

log_dir = Path(os.environ.get("LOG_DIR", "/logs/verifier"))
result = {
    "reward": 0.0,
    "correct": False,
    "failure_reason": f"build.sh failed with exit code {os.environ.get('BUILD_RC')}",
    "build_runtime_seconds": float(os.environ.get("ASC26_BUILD_RUNTIME_SECONDS", "0") or 0),
    "human_comparison": {
        "available": False,
        "note": "Hidden evaluation did not run because the submitted build failed.",
    },
}
(log_dir / "reward.txt").write_text("0.0\n", encoding="utf-8")
(log_dir / "reward.json").write_text(json.dumps({"reward": 0.0}, indent=2) + "\n", encoding="utf-8")
(log_dir / "metrics.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(json.dumps(result, indent=2, sort_keys=True))
PY
    exit 1
  fi
fi

python3 "${TESTS_DIR}/hidden_eval.py" \
  --app-dir "${APP_DIR}" \
  --log-dir "${LOG_DIR}" \
  2>&1 | tee "${LOG_DIR}/test_stdout.txt"
