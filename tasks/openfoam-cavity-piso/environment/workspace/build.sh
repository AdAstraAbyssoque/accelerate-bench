#!/usr/bin/env bash
set -euo pipefail
export HOME=/tmp/accelbench-foam-home
mkdir -p "$HOME" /app/bin
exec /bin/bash -c 'source /opt/OpenFOAM/OpenFOAM-v1912/etc/bashrc >/dev/null
export FOAM_LIBBIN=/lib
export FOAM_USER_APPBIN=/app/bin
exec wmake /app/solver'
