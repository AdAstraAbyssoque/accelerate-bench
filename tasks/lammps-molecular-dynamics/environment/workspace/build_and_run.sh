#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JOBS="${JOBS:-4}"

build_application() {
  mkdir -p "$APP_ROOT/build"
  local build_log="$APP_ROOT/build/build.log"
  make -C "$APP_ROOT/lammps/src" clean-all >"$build_log" 2>&1
  if ! make -C "$APP_ROOT/lammps/src" -j"$JOBS" serial >>"$build_log" 2>&1; then
    tail -n 200 "$build_log" >&2
    exit 4
  fi
  cp "$APP_ROOT/lammps/src/lmp_serial" "$APP_ROOT/build/lmp_serial"
}

run_inputs() {
  local input_dir output_dir
  input_dir="$(realpath "$1")"
  output_dir="$2"
  mkdir -p "$output_dir"
  if [[ ! -x "$APP_ROOT/build/lmp_serial" ]]; then
    echo "build/lmp_serial is missing; run --build-only first" >&2
    exit 5
  fi
  shopt -s nullglob
  local inputs=("$input_dir"/*.lmp)
  if [[ ${#inputs[@]} -eq 0 ]]; then
    echo "no .lmp inputs in $input_dir" >&2
    exit 3
  fi
  local input case_name case_dir
  for input in "${inputs[@]}"; do
    case_name="$(basename "$input" .lmp)"
    case_dir="$output_dir/$case_name"
    mkdir -p "$case_dir"
    (
      cd "$case_dir"
      "$APP_ROOT/build/lmp_serial" -log none -in "$input" > run.log
    )
  done
}

case "${1:-}" in
  --build-only)
    [[ $# -eq 1 ]] || { echo "usage: $0 --build-only" >&2; exit 2; }
    build_application
    ;;
  --run-only)
    [[ $# -eq 3 ]] || { echo "usage: $0 --run-only INPUT_DIR OUTPUT_DIR" >&2; exit 2; }
    run_inputs "$2" "$3"
    ;;
  *)
    [[ $# -eq 2 ]] || { echo "usage: $0 INPUT_DIR OUTPUT_DIR" >&2; exit 2; }
    build_application
    run_inputs "$1" "$2"
    ;;
esac
