#!/usr/bin/env bash
set -euo pipefail

cp /solution/solver.py /app/solver.py
cp /solution/build.sh /app/build.sh
cp /solution/tensor_app.py /app/tensor_app.py
cp /solution/run_workflow.py /app/run_workflow.py
cp -a /solution/application /app/application
cp -a /solution/tapp /app/tapp
chmod 0755 /app/build.sh /app/run_workflow.py
