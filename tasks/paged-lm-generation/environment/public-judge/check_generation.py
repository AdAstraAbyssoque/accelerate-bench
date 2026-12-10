"""Check complete generated artifacts, intermediate states and resume checkpoint."""
import json,stat,zipfile
from pathlib import Path
import numpy as np

def regular(path,limit):
 mode=path.lstat()
 if not stat.S_ISREG(mode.st_mode) or mode.st_size>limit:raise ValueError('output_not_bounded_regular_file')
 return path

def arrays(path):
 regular(path,100*1024**2)
 with zipfile.ZipFile(path) as archive:
  entries=archive.infolist()
  if len(entries)>12 or sum(x.file_size for x in entries)>100*1024**2:raise ValueError('array_archive_limit')
  if len({x.filename for x in entries})!=len(entries):raise ValueError('duplicate_array_member')
 with np.load(path,allow_pickle=False) as loaded:return {key:loaded[key] for key in loaded.files}

def compare(got,want,label,exact=False):
 if got.shape!=want.shape or got.dtype.kind!=want.dtype.kind or not np.isfinite(got).all():raise ValueError('array_structure:'+label)
 if want.dtype.kind in 'iu' or exact:passed=np.array_equal(got,want)
 else:
  probability='probabilities' in label
  absolute=3e-8 if probability else (1e-3 if label.endswith(':states') else 3e-4)
  passed=np.allclose(got,want,rtol=2e-4,atol=absolute)
  relative=float(np.linalg.norm(got.astype(np.float64)-want)/max(float(np.linalg.norm(want.astype(np.float64))),1e-30))
  passed=passed and relative<=2e-5
  if label.endswith(':states') or 'cache' in label:
   for a,b in zip(got,want,strict=True):
    block_relative=float(np.linalg.norm(a.astype(np.float64)-b)/max(float(np.linalg.norm(b.astype(np.float64))),1e-30))
    passed=passed and block_relative<=2e-5
  if probability:passed=passed and abs(float(got.sum())-1.)<=1e-8 and bool((got>=0).all())
 if not passed:raise ValueError('array_values:'+label)
 return got.size

def check(root,steps,expected):
 root=Path(root);regular(root/'generation.json',1024*1024);metadata=json.loads((root/'generation.json').read_text())
 if metadata!=expected:raise ValueError('generation_metadata')
 count=0
 if len(list(root.glob('step-*.npz')))!=len(steps):raise ValueError('generation_step_count')
 for index,want in enumerate(steps):
  got=arrays(root/f'step-{index:03d}.npz')
  if got.keys()!=want.keys():raise ValueError('step_array_set')
  for key in want:count+=compare(got[key],want[key],f'{index}:{key}')
 checkpoint=arrays(root/'checkpoint.npz');final=steps[-1]
 checkpoint_expected=dict(cache=final['cache'],logits=final['logits'],tokens=np.asarray(expected['prompt_tokens'],dtype=np.int64),generated=np.asarray(expected['generated_tokens'],dtype=np.int64),cursor=np.asarray(expected['cursor'],dtype=np.int64))
 if checkpoint.keys()!=checkpoint_expected.keys():raise ValueError('checkpoint_array_set')
 for key,want in checkpoint_expected.items():count+=compare(checkpoint[key],want,'checkpoint:'+key)
 return dict(passed=True,all_values_checked=count,steps=len(steps),layers=30,vocabulary=49152,generated_tokens=len(expected['generated_tokens']),cache_entries=int(final['cache'].size))

def replay(first,second):
 first=Path(first);second=Path(second)
 names={x.name for x in first.iterdir()}
 if names!={x.name for x in second.iterdir()}:raise ValueError('replay_file_set')
 for name in names:
  regular(first/name,100*1024**2);regular(second/name,100*1024**2)
  if name.endswith('.npz'):
   a=arrays(first/name);b=arrays(second/name)
   if a.keys()!=b.keys():raise ValueError('replay_array_set')
   for key in a:compare(a[key],b[key],'replay:'+key,exact=True)
  elif (first/name).read_bytes()!=(second/name).read_bytes():raise ValueError('replay_metadata')
 return True
