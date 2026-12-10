#!/usr/bin/env python3
import json, math, subprocess
spec={"n_qubits":6,"ansatz":None,"gates":[{"gate":"ry","q":0,"theta":0.47},{"gate":"cx","a":0,"b":1}] +
 [{"gate":"ry","q":q,"theta":0.13*(q+1)} for q in range(1,6)] +
 [{"gate":"cz","a":q,"b":q+1} for q in range(1,5)],"measurements":[0,3,17,63]}
p=subprocess.run(["python3","/app/run_workflow.py"],input=json.dumps(spec),text=True,capture_output=True)
if p.returncode: raise RuntimeError(p.stderr[:2000])
r=json.loads(p.stdout)
assert r["marker"]=="qibotn-full-state-v1" and len(r["state"])==64
assert abs(r["norm"]-1)<1e-10 and all(math.isfinite(v) for a in r["state"] for v in a)
print("public QiboTN circuit/full-state/observable workflow passed")
print(json.dumps({k:r[k] for k in ("backend","n_qubits","gate_count","norm","z_expectations")},sort_keys=True))
