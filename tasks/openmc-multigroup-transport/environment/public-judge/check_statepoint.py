"""Bounded full-statepoint inspection with master-recipe physics checks."""
import os,stat,json
from pathlib import Path
import h5py
import numpy as np
MAX_BYTES=128*1024*1024

def read(path):
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 try:
  s=os.fstat(fd)
  if not stat.S_ISREG(s.st_mode) or not 0<s.st_size<MAX_BYTES:raise ValueError('statepoint_file_rejected')
  data={};entries=0;size=0;seen=set()
  with os.fdopen(os.dup(fd),'rb') as raw,h5py.File(raw,'r') as f:
   if f.attrs.get('filetype')!=b'statepoint':raise ValueError('statepoint_type_rejected')
   def visit(g,prefix='',depth=0):
    nonlocal entries,size
    if depth>12:raise ValueError('statepoint_depth_rejected')
    for key in g:
     entries+=1
     if entries>1000 or not isinstance(g.get(key,getlink=True),h5py.HardLink):raise ValueError('statepoint_link_rejected')
     x=g[key];address=h5py.h5o.get_info(x.id).addr
     if address in seen:raise ValueError('statepoint_alias_rejected')
     seen.add(address);name=prefix+key
     if isinstance(x,h5py.Group):visit(x,name+'/',depth+1)
     elif isinstance(x,h5py.Dataset):
      if x.is_virtual or x.external or x.dtype.hasobject:raise ValueError('statepoint_storage_rejected')
      size+=x.size*x.dtype.itemsize
      if size>MAX_BYTES:raise ValueError('statepoint_size_rejected')
      if not name.startswith('runtime/'):data[name]=x[()]
     else:raise ValueError('statepoint_object_rejected')
   visit(f)
  return data
 finally:os.close(fd)

def equal(a,b,exact=False):
 if a.keys()!=b.keys():raise ValueError('statepoint_dataset_set_mismatch')
 for k in a:
  x,y=np.asarray(a[k]),np.asarray(b[k])
  if x.shape!=y.shape or x.dtype!=y.dtype:raise ValueError('statepoint_schema_mismatch:'+k)
  if x.dtype.names:
   def fields(x,y):
    for name in x.dtype.names:
     if x[name].dtype.names:fields(x[name],y[name])
     elif not np.array_equal(x[name],y[name]):raise ValueError('source_bank_mismatch:'+name)
   fields(x,y)
  elif exact or x.dtype.kind not in 'fc':
   if not np.array_equal(x,y):raise ValueError('statepoint_exact_replay_mismatch:'+k)
  elif not np.allclose(x,y,rtol=2e-11,atol=1e-12,equal_nan=False):raise ValueError('statepoint_reference_mismatch:'+k)

def validate(d,recipe,batch):
 expected={'current_batch':batch,'n_batches':recipe['batches'],'n_inactive':recipe['inactive'],'n_particles':recipe['particles'],'seed':recipe['seed'],'generations_per_batch':1,'n_realizations':batch-recipe['inactive'],'energy_mode':b'multi-group','run_mode':b'eigenvalue'}
 for name,value in expected.items():
  if name not in d or d[name]!=value:raise ValueError('statepoint_contract_mismatch:'+name)
 def finite(x,name):
  if x.dtype.names:
   for field in x.dtype.names:finite(x[field],name+'/'+field)
  elif x.dtype.kind in 'fc' and not np.all(np.isfinite(x)):raise ValueError('statepoint_nonfinite:'+name)
 for name,value in d.items():finite(np.asarray(value),name)
 k=d['k_generation']
 if k.shape!=(batch,) or not np.all((k>0)&(k<3)):raise ValueError('generation_history_invalid')
 combined=d['k_combined']
 if combined.shape!=(2,) or not .01<combined[0]<3 or not 0<=combined[1]<.3:raise ValueError('keff_invalid')
 n=recipe['pins'];nm=n*n*32;nc=n*n+1;nr=batch-recipe['inactive']
 arrays=[]
 scores=np.array([b'flux',b'total',b'absorption',b'fission',b'nu-fission',b'scatter'])
 for tid,bins in [(1,nm),(2,nc)]:
  prefix=f'tallies/tally {tid}/'
  if not np.array_equal(d[prefix+'score_bins'],scores) or d[prefix+'n_realizations']!=nr:raise ValueError('tally_contract_mismatch')
  a=d[prefix+'results']
  if a.shape!=(bins*7,6,2) or np.any(a<0):raise ValueError('full_tally_shape_or_sign')
  if np.any(a[:,:,1]+1e-10<a[:,:,0]**2/nr):raise ValueError('tally_variance_invalid')
  arrays.append(a.reshape(bins,7,6,2))
 mesh,cells=arrays
 if not np.allclose(mesh[:,:,:,0].sum(axis=0),cells[:,:,:,0].sum(axis=0),rtol=3e-11,atol=1e-10):raise ValueError('mesh_cell_integral_mismatch')
 xs=json.loads(Path(__file__).with_name('c5g7.json').read_text())
 for i in range(nc):
  prefix,scale=('h2o',recipe['water_scale']) if i==0 else ('uo2',recipe['fuel_scale'])
  flux=cells[i,:,0,0]
  for index,suffix in [(1,'total'),(2,'abs'),(3,'fission'),(4,'nu_fission')]:
   coeff=np.array(xs[prefix+'_'+suffix])[::-1]*scale if prefix+'_'+suffix in xs else np.zeros(7)
   if not np.allclose(cells[i,:,index,0],flux*coeff,rtol=2e-10,atol=1e-11):raise ValueError('cell_group_reaction_rate_mismatch')
 bank=d['source_bank']
 if bank.shape!=(recipe['particles'],) or bank.dtype.names!=('r','u','E','time','wgt','delayed_group','surf_id','particle'):raise ValueError('source_bank_schema')
 r=np.stack([bank['r'][c] for c in 'xyz'],axis=1);u=np.stack([bank['u'][c] for c in 'xyz'],axis=1)
 if not np.isfinite(r).all() or not np.isfinite(u).all() or not np.allclose((u*u).sum(axis=1),1,rtol=0,atol=1e-12):raise ValueError('source_bank_direction')
 if not np.all(np.abs(r[:,:2])<=n*recipe['pitch']/2+1e-12) or not np.all(np.abs(r[:,2])<=recipe['height']/2+1e-12):raise ValueError('source_bank_geometry')
 centers=(np.arange(n)-(n-1)/2)*recipe['pitch']
 dist=np.minimum.reduce([(r[:,0]-x)**2+(r[:,1]-y)**2 for x in centers for y in centers])
 if not np.all(dist<=recipe['radius']**2+1e-11):raise ValueError('source_bank_not_in_fuel')
 if not np.all((bank['E']>=0)&(bank['E']<7)&(bank['E']==np.floor(bank['E']))) or not np.all(bank['wgt']==1) or not np.all(bank['particle']==2112):raise ValueError('source_bank_physics')
 return dict(batch=batch,source_sites=len(bank),mesh_group_bins=nm*7,cell_group_bins=nc*7,full_numeric_values=sum(np.asarray(v).size for v in d.values()),keff=float(combined[0]),keff_uncertainty=float(combined[1]),independent_reaction_rates=True,mesh_cell_integrals=True)
