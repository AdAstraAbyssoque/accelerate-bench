"""Construct a full CSG fuel-pin transport model with upstream C5G7 MGXS.
No OpenMC Python package is needed: use the documented XML/HDF5 input formats.
"""
import json,sys
from pathlib import Path
import xml.etree.ElementTree as ET
import h5py
import numpy as np

def child(root,tag,text=None,**attrs):
 e=ET.SubElement(root,tag,{k:str(v) for k,v in attrs.items()})
 if text is not None:e.text=str(text)
 return e

def write(root,path):ET.indent(root);ET.ElementTree(root).write(path,encoding='utf-8',xml_declaration=True)

def create(out,recipe):
 out=Path(out);out.mkdir(parents=True,exist_ok=True)
 data=json.loads((Path(__file__).with_name('c5g7.json')).read_text())
 with h5py.File(out/'mgxs.h5','w') as f:
  f.attrs['filetype']=np.bytes_('mgxs');f.attrs['version']=[1,0];f.attrs['energy_groups']=7;f.attrs['group structure']=data['group_edges']
  for name,prefix,scale in [('UO2','uo2',recipe['fuel_scale']),('LWTR','h2o',recipe['water_scale'])]:
   g=f.create_group(name);g.attrs['fissionable']=prefix=='uo2';g.attrs['representation']=np.bytes_('isotropic');g.attrs['scatter_format']=np.bytes_('legendre');g.attrs['order']=0;g.attrs['scatter_shape']=np.bytes_("[G][G'][Order]")
   g.create_group('kTs').create_dataset('294K',data=294*8.617333262145e-5)
   t=g.create_group('294K')
   for key,suffix in [('total','total'),('absorption','abs')]:t.create_dataset(key,data=np.array(data[prefix+'_'+suffix])*scale)
   if prefix=='uo2':
    for key,suffix in [('fission','fission'),('nu-fission','nu_fission'),('chi','chi')]:t.create_dataset(key,data=np.array(data['uo2_'+suffix])*(1 if key=='chi' else scale))
   sc=t.create_group('scatter_data');matrix=np.array(data[prefix+'_scatter_matrix'])[0]*scale
   sc.create_dataset('g_min',data=np.ones(7,dtype='i4'));sc.create_dataset('g_max',data=np.full(7,7,dtype='i4'));sc.create_dataset('scatter_matrix',data=matrix.ravel())
 materials=ET.Element('materials');child(materials,'cross_sections','mgxs.h5')
 for i,name in [(1,'UO2'),(2,'LWTR')]:
  m=child(materials,'material',id=i,name=name);child(m,'density',units='macro',value=1.0);child(m,'macroscopic',name=name)
 write(materials,out/'materials.xml')
 n=recipe['pins'];pitch=recipe['pitch'];half=n*pitch/2;z=recipe['height']/2
 geo=ET.Element('geometry');bounds='1 -2 3 -4 5 -6'
 for sid,kind,coeff in [(1,'x-plane',-half),(2,'x-plane',half),(3,'y-plane',-half),(4,'y-plane',half),(5,'z-plane',-z),(6,'z-plane',z)]:
  child(geo,'surface',id=sid,type=kind,coeffs=coeff,boundary=recipe['boundary'])
 cylinders=[]
 for ix in range(n):
  for iy in range(n):
   sid=100+ix*n+iy;cylinders.append(sid)
   child(geo,'surface',id=sid,type='z-cylinder',coeffs=f'{(ix-(n-1)/2)*pitch:.17g} {(iy-(n-1)/2)*pitch:.17g} {recipe["radius"]:.17g}')
   child(geo,'cell',id=sid,universe=0,material=1,region=bounds+f' -{sid}')
 child(geo,'cell',id=1,universe=0,material=2,region=bounds+' '+' '.join(map(str,cylinders)))
 write(geo,out/'geometry.xml')
 settings=ET.Element('settings')
 for tag,value in [('run_mode','eigenvalue'),('energy_mode','multi-group'),('particles',recipe['particles']),('batches',recipe['batches']),('inactive',recipe['inactive']),('seed',recipe['seed'])]:child(settings,tag,value)
 child(child(settings,'tabular_legendre'),'enable','false')
 source=child(settings,'source',strength='1',type='independent');space=child(source,'space',type='box');child(space,'parameters',f'{-half} {-half} {-z} {half} {half} {z}')
 child(child(settings,'state_point'),'batches',f'{recipe["checkpoint"]} {recipe["batches"]}')
 child(child(settings,'source_point'),'batches',f'{recipe["checkpoint"]} {recipe["batches"]}')
 child(child(settings,'output'),'summary','true')
 write(settings,out/'settings.xml')
 tallies=ET.Element('tallies');mesh=child(tallies,'mesh',id=1,type='regular')
 for tag,value in [('dimension',f'{n*4} {n*4} 2'),('lower_left',f'{-half} {-half} {-z}'),('upper_right',f'{half} {half} {z}')]:child(mesh,tag,value)
 child(child(tallies,'filter',id=1,type='mesh'),'bins','1')
 child(child(tallies,'filter',id=2,type='energy'),'bins',' '.join(map(str,data['group_edges'])))
 child(child(tallies,'filter',id=3,type='cell'),'bins',' '.join(map(str,[1]+cylinders)))
 for tid,filters in [(1,'1 2'),(2,'3 2')]:
  t=child(tallies,'tally',id=tid,name='mesh-group' if tid==1 else 'cell-group');child(t,'filters',filters);child(t,'scores','flux total absorption fission nu-fission scatter');child(t,'estimator','tracklength')
 write(tallies,out/'tallies.xml');(out/'recipe.json').write_text(json.dumps(recipe,indent=2)+'\n')

if __name__=='__main__':
 recipe=dict(pins=3,pitch=1.26,radius=.54,height=10.,boundary='reflective',fuel_scale=1.,water_scale=1.,particles=3000,batches=30,inactive=10,checkpoint=20,seed=17291)
 if len(sys.argv)>2:recipe.update(json.loads(Path(sys.argv[2]).read_text()))
 create(sys.argv[1],recipe)
