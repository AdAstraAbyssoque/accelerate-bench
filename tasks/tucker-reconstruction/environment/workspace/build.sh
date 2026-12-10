#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
build="$root/.build"
cmake -S "$root/tapp" -B "$build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build "$build" --parallel "${BUILD_THREADS:-4}" --target tapp-reference
cc -O3 -std=c99 -fPIC -shared -I"$root/tapp/api/include" "$root/application/tucker_bridge.c" \
  -L"$build/reference_implementation" -ltapp-reference -Wl,-rpath,'$ORIGIN/reference_implementation' \
  -o "$build/libtensor_app.so"
python3 -m py_compile "$root/solver.py" "$root/tensor_app.py" "$root/run_workflow.py"
