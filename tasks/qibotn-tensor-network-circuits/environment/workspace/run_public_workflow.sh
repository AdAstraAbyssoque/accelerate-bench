#!/bin/sh
set -eu
python3 /app/bench.py
python3 /app/public_workflow.py
