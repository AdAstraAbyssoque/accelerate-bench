"""Retain original paged-attention public/private inputs and measurement variants."""
import importlib.util,json
from pathlib import Path
from stock_python_judge import run_case,reference_variants

def evaluate(candidate,root,work,private):
 root=Path(root);work=Path(work);spec=importlib.util.spec_from_file_location('mqa_legacy_reference',root/'reference.py');reference=importlib.util.module_from_spec(spec);spec.loader.exec_module(reference)
 baseline=(root/'original_solver.py').read_bytes();candidate=Path(candidate).read_bytes();records=[]
 project=lambda c:{k:v for k,v in c.items() if k not in {'case_id','case_digest'}}
 def execute(source,cases,label):
  actual,elapsed=run_case(source,'solve_case',[project(x) for x in cases] if len(cases)>1 else project(cases[0]),work/label,repeats=len(cases))
  outputs=actual if len(cases)>1 else [actual]
  for case,output in zip(cases,outputs,strict=True):
   if not reference.close_output(output,reference.expected_output(case)):raise ValueError('legacy_complete_output_mismatch')
  return outputs,elapsed
 public=json.loads((root/'public_fixture.json').read_text())['cases']
 for index,case in enumerate(public):
  a,_=execute(candidate,[case],f'public-{index}-0');b,_=execute(candidate,[case],f'public-{index}-1')
  if a!=b:raise ValueError('legacy_public_replay')
  records.append(dict(profile='public',index=index,candidate_executions=2,baseline_executions=0,correct=True))
 if private:
  cases=json.loads((root/'supplementary_fixture.json').read_text())['cases'];original=json.loads((root/'original_d2_fixture.json').read_text())['cases']
  if len(cases)!=16 or len(original)!=8 or any(project(x)!=project(y) for x,y in zip(original,cases[:8],strict=True)):raise ValueError('legacy_original_mapping')
  for index,case in enumerate(cases):
   a,_=execute(candidate,[case],f'private-{index}-correct');b,_=execute(candidate,[case],f'private-{index}-replay')
   if a!=b:raise ValueError('legacy_private_replay')
   count=1 if index<8 else 512;variants=[case] if count==1 else reference_variants('pac_mqa_cpu',case,count,917003+index)
   previous=None;samples={'candidate':[],'baseline':[]}
   for repetition in range(3):
    order=['baseline','candidate'] if repetition%2==0 else ['candidate','baseline']
    for label in order:
     got,elapsed=execute(candidate if label=='candidate' else baseline,variants,f'private-{index}-{label}-{repetition}');samples[label].append(elapsed)
     if label=='candidate':
      if previous is not None and got!=previous:raise ValueError('legacy_variant_replay')
      previous=got
   records.append(dict(profile='original-d2' if index<8 else 'supplementary',index=index,distinct_measurement_inputs=count,candidate_executions=2+3*count,baseline_executions=3*count,correct=True,samples=samples))
 return dict(correct=True,public_cases=6,private_cases=16 if private else 0,original_d2_cases=8 if private else 0,supplementary_cases=8 if private else 0,supplementary_variants=4096 if private else 0,all_original_repetitions_preserved=True,full_output_and_row_sums_checked=True,records=records)
