#!/usr/bin/env python3
from __future__ import annotations
import importlib.util,json,math,re,subprocess,sys,time
from pathlib import Path
root=Path(__file__).resolve().parent
app=root.parent
spec=importlib.util.spec_from_file_location('public_reference',root/'reference.py')
assert spec and spec.loader
ref=importlib.util.module_from_spec(spec);spec.loader.exec_module(ref)
cases=json.loads((root/'public_fixture.json').read_text())['cases']
runner=app/'build/public-legacy-runner'

def encode(case):
 lines=[f"{'S' if case['family']=='state_vector_circuits' else 'D'} {case['qubits']} {case.get('repetitions',1)} {len(case['gates'])}"]
 for gate in case['gates']:
  lines.append(f"cx {gate['controls'][0]} {gate['targets'][0]}" if gate['name']=='cx' else f"{gate['name']} {gate['targets'][0]}")
 return ('\n'.join(lines)+'\n').encode()
for index,case in enumerate(cases,1):
 started=time.perf_counter();p=subprocess.run([runner],input=encode(case),capture_output=True,timeout=900);wall=time.perf_counter()-started
 if p.returncode or p.stderr or len(p.stdout)>4096:raise SystemExit(f'public legacy case {index} process failed')
 try:
  lines=p.stdout.decode('ascii').splitlines();count=int(lines[2]);ns=int(lines[3]);norm=float(lines[4])
 except Exception as error:raise SystemExit(f'public legacy case {index} output invalid') from error
 expected_count=1<<(case['qubits'] if case['family']=='state_vector_circuits' else 2*case['qubits'])
 valid=(len(lines)==5 and lines[0]=='accelbench.quest-native-scale-result.v1' and re.fullmatch(r'sha256:[0-9a-f]{64}',lines[1]) and count==expected_count and ns>0 and math.isfinite(norm) and .999999<=norm<=1.000001 and ns/1e9<=wall*1.01+.001 and lines[1]==ref.expected_fingerprint(case))
 if not valid:raise SystemExit(f'public legacy case {index} numerical check failed')
print(f'public QuEST legacy regressions passed: {len(cases)}/8')
