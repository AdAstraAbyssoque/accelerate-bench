#!/usr/bin/env python3
import json,re,subprocess,sys,tempfile
from pathlib import Path

here=Path(__file__).resolve().parent
source=Path(sys.argv[1]).resolve();destination=Path(sys.argv[2])
fixture=json.loads((here/'public_fixture.json').read_text())
expected=json.loads((here/'expected.json').read_text())
cases=fixture.get('cases')
if not isinstance(cases,list) or len(cases)!=8 or len(expected)!=8:
 raise SystemExit('legacy_public_fixture_invalid')
with tempfile.TemporaryDirectory(prefix='abyss-public-legacy-') as temporary:
 executable=Path(temporary)/'runner'
 command=['g++','-O2','-std=c++11','-I'+str(here),'-I'+str(source),'-I'+str(source/'Common'),str(here/'driver.cpp'),str(source/'Common/Kmer.cpp'),str(source/'Common/Sequence.cpp'),str(source/'Common/city.cc'),'-o',str(executable)]
 built=subprocess.run(command,capture_output=True,text=True)
 if built.returncode or built.stdout or built.stderr:
  raise SystemExit('legacy_public_build_failed')
 receipts=[]
 for case in cases:
  args=[str(case[key]) for key in ('family_mode','kmer_length','batch_size','rounds','seed')]
  samples=[]
  for _ in range(2):
   run=subprocess.run([str(executable),*args],capture_output=True,text=True,timeout=240)
   value=run.stdout.strip()
   if run.returncode or run.stderr or not re.fullmatch(r'\d+ \d+ \d+ \d+ \d+',value):
    raise SystemExit('legacy_public_run_failed')
   samples.append(value)
  case_id=case.get('case_id')
  if samples[0]!=samples[1] or samples[0]!=expected.get(case_id):
   raise SystemExit('legacy_public_mismatch')
  receipts.append({'case_id':case_id,'result':samples[0]})
result={'schema':'accelbench.abyss-public-legacy-result.v1','correct':True,'case_count':len(receipts),'replay_count':2,'cases':receipts}
destination.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
print(json.dumps({'legacy_public_correct':True,'legacy_public_case_count':len(receipts)},sort_keys=True))
