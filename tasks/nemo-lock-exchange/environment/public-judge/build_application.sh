#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
./makenemo -n ACCELBENCH -a LOCK_EXCHANGE -m accelbench_gfortran -j 1 --del_key key_xios -y
test -x tests/ACCELBENCH/BLD/bin/nemo.exe
mkdir -p application-bin
cp tests/ACCELBENCH/BLD/bin/nemo.exe application-bin/nemo
