"""Complete binary/histories checks against independent dense Fourier evaluation."""
import os,stat
import numpy as np
NAMES=['permutation.bin','offsets.bin','rhs.bin','iterates.bin','history.txt','image.bin','predictions.bin','residual.bin']

def read_regular(path):
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 with os.fdopen(fd,'rb') as f:
  s=os.fstat(f.fileno())
  if not stat.S_ISREG(s.st_mode) or s.st_size>32*1024**2:raise ValueError('output_not_regular')
  data=f.read(32*1024**2+1)
  if len(data)!=s.st_size:raise ValueError('output_changed')
  return data

def outputs(path):
 if set(p.name for p in path.iterdir())!=set(NAMES):raise ValueError('output_members_invalid')
 return {n:read_regular(path/n) for n in NAMES}

def decode(raw,r):
 n=r['n1']*r['n2'];m=r['m'];out={}
 try:
  h=np.array([[float(x) for x in line.split()] for line in raw['history.txt'].decode('ascii').splitlines()])
  if h.ndim!=2 or h.shape[1]!=6 or not 1<=len(h)<=64:raise ValueError('history_shape')
  shapes={'permutation':(m,),'offsets':(r['bins']**2+1,),'rhs':(n,),'iterates':(len(h),n),'image':(n,),'predictions':(m,),'residual':(n,)}
  for key,shape in shapes.items():
   dtype='<u8' if key in ['permutation','offsets'] else '<c16';a=np.frombuffer(raw[key+'.bin'],dtype=dtype)
   if a.size!=np.prod(shape):raise ValueError('complete_array_shape:'+key)
   out[key]=a.reshape(shape)
  out['history']=h
  if not all(np.isfinite(a).all() for a in out.values()):raise ValueError('nonfinite_output')
 except (UnicodeError,KeyError) as e:raise ValueError('output_format') from e
 return out

def close(a,b,name,atol=2e-8,rtol=2e-7):
 if a.shape!=b.shape or not np.allclose(a,b,atol=atol,rtol=rtol):raise ValueError('independent_fourier_mismatch:'+name)

def check(raw,gold,r):
 a=decode(raw,r);h=a['history'];n=r['n1']*r['n2']
 for key in ['permutation','offsets']:
  if not np.array_equal(a[key],gold[key]):raise ValueError('preprocessing_mismatch:'+key)
 if not np.array_equal(h[:,0],np.arange(1,len(h)+1)):raise ValueError('iteration_sequence')
 for key in ['rhs','image','predictions','iterates','history','residual']:close(a[key],gold[key],key)
 close(a['image'],a['iterates'][-1],'final_iterate',atol=0,rtol=0)
 matrix=gold['matrix'];measured=gold['measured'];lam=r['regularization'];pred=matrix@a['image'];normal=matrix.conj().T@(pred-measured)/r['m']+lam*a['image']
 if np.linalg.norm(normal)>np.linalg.norm(gold['rhs'])*5e-9:raise ValueError('normal_system_not_solved')
 close(a['residual'],-normal,'residual_binding');close(a['predictions'],pred,'measurement_binding')
 for i,state in enumerate(a['iterates']):
  d=matrix@state-measured;error=float(np.vdot(d,d).real/r['m']);obj=error+lam*float(np.vdot(state,state).real)
  close(h[i,4:],np.array([error,obj]),'objective_binding')
 reconstruction_error=float(np.linalg.norm(a['image']-gold['phantom'])/np.linalg.norm(gold['phantom']))
 if reconstruction_error>.12:raise ValueError('phantom_reconstruction_failed')
 return dict(all_pixels=n,all_measurements=r['m'],all_iterates=len(h),all_history_fields=int(h.size),independent_dense_fourier=True,normal_system_verified=True,relative_reconstruction_error=reconstruction_error,all_preprocessing_indices=r['m'],all_bin_offsets=r['bins']**2+1)

def equivalent(a,b,r,exact=False):
 if exact:
  if a!=b:raise ValueError('complete_replay_mismatch')
  return
 aa,bb=decode(a,r),decode(b,r)
 for k in aa:
  if k in ['permutation','offsets']:
   if not np.array_equal(aa[k],bb[k]):raise ValueError('baseline_preprocessing_mismatch')
  else:close(aa[k],bb[k],'pristine_'+k)
