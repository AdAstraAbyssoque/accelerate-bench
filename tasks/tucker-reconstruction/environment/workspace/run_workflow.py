#!/usr/bin/env python3
import json, sys
from tensor_app import run_workflow
case=json.loads(sys.stdin.buffer.readline()); result=run_workflow(case)
sys.stdout.write(json.dumps(result,separators=(",",":"),allow_nan=False)+"\n")
