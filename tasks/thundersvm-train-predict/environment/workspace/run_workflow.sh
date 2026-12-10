#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: $0 TRAIN_LIBSVM TEST_LIBSVM OUTPUT_DIR" >&2
  exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
train_data="$1"
test_data="$2"
output_dir="$3"
build_dir="${output_dir}/build"
mkdir -p "${output_dir}"
"${root}/build_cpu.sh" "${build_dir}"
"${build_dir}/bin/thundersvm-train" -s 0 -t 0 -c 1 -o "${OMP_NUM_THREADS:-4}" \
  "${train_data}" "${output_dir}/model.svm"
"${build_dir}/bin/thundersvm-predict" "${test_data}" \
  "${output_dir}/model.svm" "${output_dir}/predictions.txt"

