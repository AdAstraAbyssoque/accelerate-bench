"""Original6 public, complete72 D2 variants and6 supplementary cases, unscaled."""
import importlib.util,json,random,shutil,struct
from pathlib import Path
import numpy as np
from stock_quest_judge import permissions

def evaluate(root,app,source,private):
 spec=importlib.util.spec_from_file_location('original_nufft_numeric',root/'submit_public.py');old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
 directory=app.work/'legacy-build';directory.mkdir()
 for name in ['driver.cpp','include/nufft_preprocess.h']:
  target=directory/Path(name).name;shutil.copyfile(root/name,target)
 shutil.copyfile(source/'src/nufft_preprocess.cpp',directory/'nufft_preprocess.cpp')
 app.run(['g++','-std=c++20','-O2','-DNDEBUG','-Wall','-Wextra','-Werror','-I.','driver.cpp','nufft_preprocess.cpp','-o','runner'],directory,'legacy-build',timeout=180)
 permissions(directory,0,False);directory.chmod(0o700);records=[]
 public=json.loads((root/'public_fixture.json').read_text())['cases'];assert len(public)==6
 rows=[('public',c,1) for c in public]
 if private:
  d2=json.loads((root/'original_d2.json').read_text())['cases'];assert len(d2)==9 and sum(c['rounds'] for c in d2)==72
  for c in d2:
   for j in range(c['rounds']):
    variant={k:c[k] for k in ['family','seed','ndim','npoints','bins_per_dimension']};variant['seed']=(c['seed']+j*c['round_seed_stride'])&((1<<64)-1);rows.append(('original-d2',variant,3))
  rng=random.SystemRandom()
  for c in public:
   variant=dict(c,seed=rng.getrandbits(64),npoints=rng.randrange(100000,200001),bins_per_dimension=rng.randrange(8,25) if c['ndim']==3 else rng.randrange(16,129));rows.append(('supplementary',variant,3))
 for index,(profile,c,rounds) in enumerate(rows):
  coordinates=old._coordinates(c);indices,offsets=old._expected(c,coordinates);request=old._input(c,coordinates);del coordinates
  expected_indices=np.asarray(indices,dtype='<u8');expected_offsets=np.asarray(offsets,dtype='<u8');del indices,offsets
  previous=None
  for j in range(rounds*2):
   case=app.work/f'legacy-{index}-{j}';case.mkdir();inp=case/'inputs';inp.mkdir();(inp/'input.bin').write_bytes(request)
   label=f'legacy-{index}-{j}';app.run(['bash','-c','exec "$1" < inputs/input.bin','original-nufft',directory/'runner'],case,label,directory,timeout=old.CASE_TIMEOUT_SECONDS)
   logs=app.work/'diagnostics';raw=(logs/(label+'.stdout')).read_bytes()
   if (logs/(label+'.stderr')).stat().st_size:raise ValueError('legacy_stderr')
   bins=c['bins_per_dimension']**c['ndim'];n=c['npoints']
   if len(raw)!=24+8*(n+bins+1) or struct.unpack_from('<8sQQ',raw)!=(b'IAOUT001',n,bins):raise ValueError('legacy_complete_output_format')
   array=np.frombuffer(raw,dtype='<u8',offset=24)
   if not np.array_equal(array[:n],expected_indices) or not np.array_equal(array[n:],expected_offsets):raise ValueError('legacy_full_permutation_mismatch')
   if previous is not None and raw!=previous:raise ValueError('legacy_replay_mismatch')
   previous=raw;shutil.rmtree(case)
   # Complete binary verified before deleting transient output; the command and
   # numerical checks are retained as receipts without retaining gigabytes.
   (logs/(label+'.stdout')).unlink()
  records.append(dict(profile=profile,index=index,npoints=n,ndim=c['ndim'],bins=c['bins_per_dimension'],rounds=rounds,executions=rounds*2,correct=True))
 return dict(correct=True,public_cases=6,private_blueprints=9 if private else 0,private_variants=72 if private else 0,supplementary_cases=6 if private else 0,private_original_points=sum(r['npoints'] for r in records if r['profile']=='original-d2'),full_output_checked=True,records=records)
