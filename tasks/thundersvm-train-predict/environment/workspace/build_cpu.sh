#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
build_dir="${1:-${root}/build}"
jobs="${BUILD_JOBS:-4}"

cmake -S "${root}" -B "${build_dir}" \
  -DUSE_CUDA=OFF \
  -DBUILD_TESTS=OFF \
  -DCMAKE_BUILD_TYPE=Release
cmake --build "${build_dir}" --parallel "${jobs}"
