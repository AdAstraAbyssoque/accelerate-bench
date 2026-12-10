#!/bin/bash
set -euo pipefail
source_root=$(pwd)
if [ "$#" -eq 1 ]; then
  # Participant convenience: keep the submitted source tree free of generated
  # autotools symlinks and compiler outputs. The verifier builds in its own cwd.
  build_destination=$1
  mkdir -p "$build_destination"
  cp -a "$source_root/." "$build_destination/"
  cd "$build_destination"
  source_root=$(pwd)
elif [ "$#" -ne 0 ]; then
  exit 2
fi
cd build/ior
./bootstrap
./configure --prefix="$source_root"
make -j4
make install
cd "$source_root/build/pfind"
bash compile.sh
cd "$source_root"
make -j4 VERSION_GIT=io500-sc20 VERSION_TREE=
