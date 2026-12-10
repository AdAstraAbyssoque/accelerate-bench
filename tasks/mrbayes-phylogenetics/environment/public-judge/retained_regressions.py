"""Original DNA/protein runs with complete pristine-platform numerical gold."""
import importlib.util,json,shutil,sys

def load(path,name):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module);return module

def evaluate(root,app,source,reference,private):
 old=load(root/'native_runtime.py','mrbayes_original_numerics');render=load(root/'render_private.py','mrbayes_original_generator')._render_alignment if private else None
 # The old helper's digest callback represents complete output files. Use
 # the bytes directly, retaining exact comparison while permitting a pristine
 # rebuild on a different CPU/compiler. No new hash checks are introduced.
 old.digest=lambda path:path.read_bytes()
 records=[];times={'candidate':[],'baseline':[]}
 for profile in (['public','private'] if private else ['public']):
  cases=json.loads((root/('public_fixture.json' if profile=='public' else 'private_d2_manifest.json')).read_text())['cases']
  if len(cases)!=8:raise ValueError('retained_case_coverage')
  for i,case in enumerate(cases):
   data=(root/case['nexus_file']).read_bytes() if profile=='public' else render(case)
   previous=None
   for repeat in range(2):
    pair={}
    for role in (('baseline','candidate') if repeat==0 else ('candidate','baseline')):
     path=app.work/f'legacy-{profile}-{i}-{repeat}-{role}';path.mkdir();(path/'case.nex').write_bytes(data);(path/'control.nex').write_text(old._control(case))
     tree=source if role=='candidate' else reference
     seconds=app.run([tree/'src/mb','control.nex'],path,path.name,tree,timeout=600);times[role].append(seconds)
     semantic,numerical=old._semantic_outputs(path,case.get('ngen',60))
     # Same original eight complete files, finite-value and generation
     # checks; the pristine full application supplies platform-local gold.
     if not semantic:raise ValueError('retained_numerical_outputs_invalid:'+profile)
     pair[role]=numerical;shutil.rmtree(path)
    if pair['candidate']!=pair['baseline'] or (previous is not None and pair['candidate']!=previous):raise ValueError('retained_full_output_replay_failed')
    previous=pair['candidate']
   records.append(dict(profile=profile,case_index=i,correct=True,replays=2,ntax=case['ntax'],nchar=case['nchar'],generations=case.get('ngen',60)))
 return dict(correct=True,public_cases=8,private_cases=8 if private else 0,original_test_semantics_preserved=True,gold_source='pristine_full_application_same_platform',full_output_exact_comparison=True,records=records,timing_samples=times)
