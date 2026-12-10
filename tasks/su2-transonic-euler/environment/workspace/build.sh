#!/bin/bash
set -euo pipefail
cd /app/SU2
if [ ! -d build ]; then
  ./meson.py setup build --prefix=/app/install -Dwith-mpi=disabled -Denable-tecio=false -Denable-cgns=false -Denable-autodiff=false -Denable-directdiff=false -Denable-pywrapper=false -Dcpu-arch=native
fi
./ninja -C build -j4 SU2_CFD/src/SU2_CFD
mkdir -p /app/bin
cp build/SU2_CFD/src/SU2_CFD /app/bin/SU2_CFD
echo "Built /app/bin/SU2_CFD from the editable Common and SU2_CFD trees."
