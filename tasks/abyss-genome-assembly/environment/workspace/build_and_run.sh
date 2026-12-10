#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; JOBS="${JOBS:-4}"
build() {
 cd "$ROOT/abyss"; bash ./autogen.sh >/dev/null; ./configure >/dev/null
 make -C Common -j"$JOBS" >/dev/null
 make -C DataLayer -j"$JOBS" >/dev/null
 make -C DataBase -j"$JOBS" libdb.a >/dev/null
 make -C Assembly -j"$JOBS" libassembly.a >/dev/null
 make -C ABYSS -j"$JOBS" >/dev/null
 mkdir -p "$ROOT/build"; cp ABYSS/ABYSS DataLayer/abyss-fac "$ROOT/build/"
}
run_case() {
 local input="$(realpath "$1")" output="$2" k cutoff
 k="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["k"])' "$input/params.json")"
 cutoff="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["coverage_cutoff"])' "$input/params.json")"
 mkdir -p "$output"
 "$ROOT/build/ABYSS" -k"$k" -c"$cutoff" -e0 -E0 -t0 -b0 --coverage-hist="$output/coverage.hist" -g"$output/graph.dot" -o"$output/contigs.fa" "$input/reads.fa" >"$output/assembler.stdout" 2>"$output/assembler.stderr"
 "$ROOT/build/abyss-fac" -s0 "$output/contigs.fa" >"$output/fac.tsv" 2>"$output/fac.stderr"
}
case "${1:-}" in
 --build-only) build;;
 --run-only) [[ $# == 3 ]]; run_case "$2" "$3";;
 *) [[ $# == 2 ]]; build; run_case "$1" "$2";;
esac
