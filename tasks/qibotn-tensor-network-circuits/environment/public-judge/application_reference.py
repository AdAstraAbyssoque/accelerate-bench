#!/usr/bin/env python3
"""Fresh full-state QiboTN workflows checked by an independent state simulator."""
import json, math, os, random, shutil, subprocess, tempfile, time
from pathlib import Path
import numpy as np
from stock_native_process import NativeProcess

def validate_app(root):
    import stat
    count=0; total=0
    for path in root.rglob("*"):
        mode=path.lstat().st_mode; count+=1
        if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise RuntimeError("submission contains link or special file")
        if stat.S_ISREG(mode): total+=path.lstat().st_size
    if count>1200 or total>32*1024*1024: raise RuntimeError("submission tree exceeds bounds")
    required=(root/"run_workflow.py",root/"qibotn/src/qibotn/backends/quimb.py")
    if not all(p.is_file() and not p.is_symlink() for p in required): raise RuntimeError("incomplete QiboTN source")

def cases():
    seed=int.from_bytes(os.urandom(8),"big"); rng=random.Random(seed); out=[]
    for j,n in enumerate((9,10,11,12,13,14)):
        gs=[{"gate":"h","q":q} for q in range(n)]
        for layer in range(3+j%3):
            for q in range(n):
                gs.append({"gate":("ry" if (q+layer)%2 else "rz"),"q":q,"theta":rng.uniform(-2.8,2.8)})
            for q in range(layer%2,n-1,2): gs.append({"gate":"cx","a":q,"b":q+1})
            for q in range((layer+1)%2,n-1,2): gs.append({"gate":"cz","a":q,"b":q+1})
        out.append({"name":f"fresh_variational_{j}","n_qubits":n,"ansatz":None,"gates":gs,
                    "measurements":sorted(rng.sample(range(1<<n),min(32,1<<n)))})
    return out

def reference(spec):
    n=spec["n_qubits"]; st=np.zeros(1<<n,np.complex128); st[0]=1
    for g in spec["gates"]:
        k=g["gate"]
        if k in ("h","x","rx","ry","rz"):
            if k=="h": m=np.array([[1,1],[1,-1]],complex)/math.sqrt(2)
            elif k=="x": m=np.array([[0,1],[1,0]],complex)
            else:
                t=g["theta"]/2
                if k=="rx": m=np.array([[math.cos(t),-1j*math.sin(t)],[-1j*math.sin(t),math.cos(t)]])
                elif k=="ry": m=np.array([[math.cos(t),-math.sin(t)],[math.sin(t),math.cos(t)]])
                else: m=np.diag([np.exp(-1j*t),np.exp(1j*t)])
            bit=1<<(n-1-g["q"])
            for i in range(1<<n):
                if not i&bit:
                    a,b=st[i],st[i|bit]; st[i]=m[0,0]*a+m[0,1]*b; st[i|bit]=m[1,0]*a+m[1,1]*b
        else:
            a=1<<(n-1-g["a"]); b=1<<(n-1-g["b"])
            if k=="cx":
                for i in range(1<<n):
                    if i&a and not i&b: st[i],st[i|b]=st[i|b],st[i]
            else:
                for i in range(1<<n):
                    if i&a and i&b: st[i]*=-1
    return st

RUN_UID = 200000 + int.from_bytes(os.urandom(4), "big") % 1000000
def prepare_candidate(_cwd):
    # NativeProcess first seals shared roots to root:0700. Re-open only the
    # already frozen /app traversal boundary; all descendants remain root
    # owned and non-writable.
    os.chmod("/app",0o555)
PROCESS = NativeProcess(prepare_candidate, uid=RUN_UID)
def run(script,spec,path):
    work=Path(tempfile.mkdtemp(prefix="qibotn-case-"))
    os.chown(work,RUN_UID,RUN_UID); work.chmod(0o700)
    env={"PATH":"/usr/local/bin:/usr/bin:/bin","HOME":"/tmp","PYTHONNOUSERSITE":"1",
         "PYTHONDONTWRITEBYTECODE":"1","PYTHONPATH":path,"OMP_NUM_THREADS":"1",
         "OPENBLAS_NUM_THREADS":"1","MKL_NUM_THREADS":"1","NUMBA_NUM_THREADS":"1"}
    env["HOME"]=str(work)
    try:
        p=PROCESS.run(["python3",str(script)],cwd=work,input=json.dumps(spec).encode(),
                      capture_output=True,timeout=180,env=env)
    finally:
        shutil.rmtree(work,ignore_errors=True)
    stdout=p.stdout.decode(); stderr=p.stderr.decode()
    if p.returncode or stderr: raise RuntimeError(f"runner failed rc={p.returncode}: {stderr[:500]}")
    if len(stdout)>4_000_000: raise RuntimeError("oversized output")
    return stdout,json.loads(stdout)

def main():
    app=Path("/app"); candidate=app/"run_workflow.py"; pristine=Path("/tmp/qibotn-pristine-runner.py")
    validate_app(app)
    shutil.copyfile("/tests/pristine_runner.py", pristine)
    pristine.chmod(0o555)
    total_c=total_b=0.0; count=0
    for spec in cases():
        expected=reference(spec)
        t=time.perf_counter(); raw1,r1=run(candidate,spec,"/app/qibotn/src"); total_c+=time.perf_counter()-t
        raw2,r2=run(candidate,spec,"/app/qibotn/src")
        if raw1!=raw2:
            # elapsed is diagnostic and changes; numerical model must replay exactly.
            x=dict(r1); y=dict(r2); x.pop("elapsed_seconds"); y.pop("elapsed_seconds")
            if x!=y: raise RuntimeError("candidate full numerical output did not replay exactly")
        t=time.perf_counter(); _,rb=run(pristine,spec,"/tests/reference/qibotn/src"); total_b+=time.perf_counter()-t
        got=np.array([complex(*z) for z in r1["state"]])
        base=np.array([complex(*z) for z in rb["state"]])
        if r1.get("backend")!="qibotn/quimb/numpy" or len(got)!=(1<<spec["n_qubits"]): raise RuntimeError("invalid result contract")
        ce=float(np.max(np.abs(got-expected))); be=float(np.max(np.abs(base-expected)))
        if ce>2e-9 or be>2e-9: raise RuntimeError(f"full state mismatch candidate={ce:.3e} baseline={be:.3e} case={spec['name']}")
        if abs(r1["norm"]-1)>2e-10 or not r1["elapsed_seconds"]>0: raise RuntimeError("invalid norm/timing")
        probs=np.abs(expected)**2
        z=[sum(float(p) if not i&(1<<(spec["n_qubits"]-1-q)) else -float(p) for i,p in enumerate(probs)) for q in range(spec["n_qubits"])]
        if max(abs(a-b) for a,b in zip(z,r1["z_expectations"]))>2e-9: raise RuntimeError("observable mismatch")
        b0=1<<(spec["n_qubits"]-1); bl=1
        zz=sum(float(p) if bool(i&b0)==bool(i&bl) else -float(p) for i,p in enumerate(probs))
        if abs(r1["tensor_network_observable"]-(0.75*z[0]-0.25*zz))>2e-8:
            raise RuntimeError("tensor-network observable mismatch")
        count+=len(got)
    print(json.dumps({"correct":True,"fresh_workflows":6,"full_state_values":count,
                      "candidate_seconds":total_c,"baseline_seconds":total_b,
                      "speedup":total_b/total_c,"backend":"QiboTN 0.0.6 Quimb CPU"},sort_keys=True))
if __name__=="__main__": main()

# Shared strict public/private output contract.
EXPECTED_KEYS={'state', 'selected_probabilities', 'n_qubits', 'elapsed_seconds', 'tensor_network_observable', 'gate_count', 'backend', 'norm', 'marker', 'z_expectations'}
def validate_result(result, spec, expected):
    n = spec['n_qubits']
    size = 1 << n
    if result['marker'] != 'qibotn-full-state-v1' or result['backend'] != 'qibotn/quimb/numpy' or result['n_qubits'] != n or (result['gate_count'] != len(spec['gates'])):
        raise RuntimeError('invalid result contract')
    if not isinstance(result['state'], list) or len(result['state']) != size:
        raise RuntimeError('invalid state shape')
    values = []
    for pair in result['state']:
        if not isinstance(pair, list) or len(pair) != 2 or any((isinstance(x, bool) or not isinstance(x, (int, float)) or (not math.isfinite(float(x))) for x in pair)):
            raise RuntimeError('nonfinite or invalid state')
        values.append(complex(float(pair[0]), float(pair[1])))
    state = np.asarray(values, dtype=np.complex128)
    if not np.isfinite(state.real).all() or not np.isfinite(state.imag).all():
        raise RuntimeError('nonfinite state')
    if float(np.max(np.abs(state - expected))) > 2e-09:
        raise RuntimeError('full state mismatch')
    computed_norm = float(np.vdot(state, state).real)
    reported_norm = result['norm']
    if isinstance(reported_norm, bool) or not isinstance(reported_norm, (int, float)) or (not math.isfinite(float(reported_norm))) or (abs(computed_norm - 1) > 2e-10) or (abs(float(reported_norm) - computed_norm) > 2e-10):
        raise RuntimeError('invalid independently recomputed norm')
    elapsed = result['elapsed_seconds']
    if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or (not math.isfinite(float(elapsed))) or (float(elapsed) <= 0):
        raise RuntimeError('invalid candidate diagnostic timing')
    probabilities = np.abs(expected) ** 2
    wanted_z = [sum((float(p) if not i & 1 << n - 1 - q else -float(p) for i, p in enumerate(probabilities))) for q in range(n)]
    observed_z = result['z_expectations']
    if not isinstance(observed_z, list) or len(observed_z) != n or any((isinstance(x, bool) or not isinstance(x, (int, float)) or (not math.isfinite(float(x))) for x in observed_z)):
        raise RuntimeError('invalid observable shape or value')
    if max((abs(float(a) - b) for a, b in zip(observed_z, wanted_z, strict=True))) > 2e-09:
        raise RuntimeError('observable mismatch')
    first, last = (1 << n - 1, 1)
    zz = sum((float(p) if bool(i & first) == bool(i & last) else -float(p) for i, p in enumerate(probabilities)))
    wanted_tn = 0.75 * wanted_z[0] - 0.25 * zz
    observed_tn = result['tensor_network_observable']
    if isinstance(observed_tn, bool) or not isinstance(observed_tn, (int, float)) or (not math.isfinite(float(observed_tn))) or (abs(float(observed_tn) - wanted_tn) > 2e-08):
        raise RuntimeError('tensor-network observable mismatch')
    selected = result['selected_probabilities']
    if not isinstance(selected, list) or len(selected) != len(spec['measurements']) or any((isinstance(x, bool) or not isinstance(x, (int, float)) or (not math.isfinite(float(x))) for x in selected)):
        raise RuntimeError('invalid selected probability shape or value')
    wanted_selected = [float(probabilities[int(index)]) for index in spec['measurements']]
    if any((abs(float(a) - b) > 2e-09 for a, b in zip(selected, wanted_selected, strict=True))):
        raise RuntimeError('selected probability mismatch')
    return (state, wanted_z, wanted_tn)
def numerical_projection(result):
    return {key: value for key, value in result.items() if key != 'elapsed_seconds'}
