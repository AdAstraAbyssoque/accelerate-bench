#!/usr/bin/env python3
import json, sys, time
import numpy as np
from qibo import gates
from qibo.models import Circuit
from qibotn.backends import MetaBackend
def main():
    spec=json.load(sys.stdin); n=int(spec["n_qubits"]); c=Circuit(n)
    gm={"h":gates.H,"x":gates.X,"rx":gates.RX,"ry":gates.RY,"rz":gates.RZ}
    for g in spec["gates"]:
        k=g["gate"]
        if k in ("h","x"): c.add(gm[k](int(g["q"])))
        elif k in ("rx","ry","rz"): c.add(gm[k](int(g["q"]),theta=float(g["theta"])))
        elif k=="cx": c.add(gates.CNOT(int(g["a"]),int(g["b"])))
        elif k=="cz": c.add(gates.CZ(int(g["a"]),int(g["b"])))
        else: raise ValueError(k)
    b=MetaBackend.load("quimb",quimb_backend="numpy",contraction_optimizer="greedy")
    b.configure_tn_simulation(ansatz=spec.get("ansatz","mps"),max_bond_dimension=None,svd_cutoff=0.0)
    t=time.perf_counter(); state=np.asarray(b.execute_circuit(c,return_array=True).state()).reshape(-1); elapsed=time.perf_counter()-t
    probs=np.abs(state)**2; z=[]
    for q in range(n):
        bit=1 << (n-1-q); z.append(float(sum(p if not i&bit else -p for i,p in enumerate(probs))))
    tn_observable=float(b.exp_value_observable_symbolic(
        c,["z","zz"],[(0,),(0,n-1)],[0.75,-0.25],n))
    print(json.dumps({"marker":"qibotn-full-state-v1","backend":"qibotn/quimb/numpy","n_qubits":n,
      "gate_count":len(spec["gates"]),"elapsed_seconds":elapsed,"norm":float(probs.sum()),
      "state":[[float(x.real),float(x.imag)] for x in state],"z_expectations":z,
      "tensor_network_observable":tn_observable,
      "selected_probabilities":[float(probs[int(i)]) for i in spec["measurements"]]}))
if __name__=="__main__": main()
