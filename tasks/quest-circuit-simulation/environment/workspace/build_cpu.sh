#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cmake -S "$root/quest" -B "$root/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON -DBUILD_EXAMPLES=OFF -DENABLE_TESTING=OFF -DDOWNLOAD_CATCH2=OFF -DENABLE_MULTITHREADING=ON -DENABLE_DISTRIBUTION=OFF -DENABLE_CUDA=OFF -DENABLE_HIP=OFF -DENABLE_CUQUANTUM=OFF
cmake --build "$root/build" --target QuEST --parallel 4
