#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JOBS="${JOBS:-4}"; THREADS="${WTDBG_THREADS:-4}"
build() {
 make -C "$ROOT/wtdbg2" clean >/dev/null
 make -C "$ROOT/wtdbg2" -j"$JOBS" all
 mkdir -p "$ROOT/build"
 cp "$ROOT/wtdbg2/wtdbg2" "$ROOT/wtdbg2/wtpoa-cns" "$ROOT/build/"
}
run_case() {
 local input="$(realpath "$1")" output="$2" genome_size
 [[ -s "$input/reads.fa" && -s "$input/genome_size.txt" ]] || { echo 'missing reads.fa or genome_size.txt' >&2; exit 3; }
 genome_size="$(tr -d '[:space:]' < "$input/genome_size.txt")"
 [[ "$genome_size" =~ ^[0-9]+$ ]] || exit 3
 mkdir -p "$output"
 "$ROOT/build/wtdbg2" -x rs -g "$genome_size" -i "$input/reads.fa" -t "$THREADS" -fo "$output/assembly" >"$output/assembler.stdout" 2>"$output/assembler.stderr"
 "$ROOT/build/wtpoa-cns" -t "$THREADS" -i "$output/assembly.ctg.lay.gz" -fo "$output/assembly.ctg.fa" >"$output/consensus.stdout" 2>"$output/consensus.stderr"
}
case "${1:-}" in
 --build-only) [[ $# == 1 ]] || exit 2; build ;;
 --run-only) [[ $# == 3 ]] || exit 2; run_case "$2" "$3" ;;
 *) [[ $# == 2 ]] || { echo "usage: $0 [--build-only | --run-only INPUT OUTPUT | INPUT OUTPUT]" >&2; exit 2; }; build; run_case "$1" "$2" ;;
esac
