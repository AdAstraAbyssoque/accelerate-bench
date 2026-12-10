"""Complete XML, reciprocal-density, wavefunction, cube and DOS validation."""
import re
import stat
import struct
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np

INT_TAGS={'nbnd','nks','npw','npwx','ngm','ngms','num_of_atomic_wfc','nsym','nrot','space_group','equivalent_atoms'}
INT_ATTRS={'size','rank','dims','nat','ntyp','index','bravais_index','nr1','nr2','nr3','nk1','nk2','nk3','k1','k2','k3'}
BLOCKS={'algorithmic_info','atomic_species','atomic_structure','symmetries','basis_set','dft','magnetization','total_energy','band_structure','forces','stress'}

def regular(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<64*1024**2:raise ValueError('output_missing_or_nonregular:'+path.name)
    return path

def values(text):
    a=np.array([float(x.replace('D','E').replace('d','e')) for x in text.split()])
    if not a.size or not np.isfinite(a).all():raise ValueError('nonfinite_or_empty_numeric_output')
    return a

def records(path):
    raw=regular(path).read_bytes();out=[];p=0
    while p<len(raw):
        if p+8>len(raw):raise ValueError('truncated_fortran_record')
        n=struct.unpack_from('<i',raw,p)[0];p+=4
        if n<0 or p+n+4>len(raw):raise ValueError('fortran_record_size')
        out.append(raw[p:p+n]);p+=n
        if struct.unpack_from('<i',raw,p)[0]!=n:raise ValueError('fortran_record_marker')
        p+=4
    return out

def miller(data,count):
    if len(data)!=12*count:raise ValueError('miller_coverage')
    a=np.frombuffer(data,dtype='<i4').copy().reshape(count,3)
    order=np.lexsort((a[:,2],a[:,1],a[:,0]));a=a[order]
    if count>1 and np.any(np.all(a[1:]==a[:-1],axis=1)):raise ValueError('miller_duplicate')
    return a,order

def wavefunction(path,ik,npw):
    rows=records(path)
    if len(rows)!=12 or len(rows[0])!=44 or len(rows[1])!=16 or len(rows[2])!=72:raise ValueError('wavefunction_record_coverage')
    index,x,y,z,spin,gamma,scale=struct.unpack('<i3diid',rows[0]);header=np.array(struct.unpack('<4i',rows[1]));ngw,ng,npol,bands=header
    if index!=ik or spin!=1 or gamma!=0 or ng!=npw or ngw<ng or npol!=1 or bands!=8:raise ValueError('wavefunction_header')
    if any(len(r)!=16*ng for r in rows[4:]):raise ValueError('wavefunction_coeff_coverage')
    indices,order=miller(rows[3],ng)
    coeff=np.vstack([np.frombuffer(r,dtype='<c16') for r in rows[4:]])[:,order]
    if not np.isfinite(coeff).all():raise ValueError('wavefunction_nonfinite')
    if not np.allclose(coeff@coeff.conj().T,np.eye(8),atol=2e-6,rtol=0):raise ValueError('wavefunction_orthonormality')
    return dict(header=header,miller=indices,coordinates=np.array([x,y,z,scale]),reciprocal=np.frombuffer(rows[2],dtype='<f8').copy(),coeff=coeff)

def density(path):
    rows=records(path)
    if len(rows)!=4 or len(rows[0])!=12 or len(rows[1])!=72:raise ValueError('reciprocal_density_records')
    header=np.array(struct.unpack('<3i',rows[0]));gamma,ng,spin=header
    if gamma!=0 or spin!=1 or not 1<ng<1000000 or len(rows[3])!=16*ng:raise ValueError('reciprocal_density_header')
    indices,order=miller(rows[2],ng);coeff=np.frombuffer(rows[3],dtype='<c16').copy()[order]
    cell=np.frombuffer(rows[1],dtype='<f8').copy()
    if not np.isfinite(coeff).all() or not np.isfinite(cell).all():raise ValueError('reciprocal_density_nonfinite')
    return dict(header=header,miller=indices,reciprocal=cell,coeff=coeff)

def read_state(cwd,stage):
    for directory in [cwd/'state',cwd/'state/sample.save']:
        if not stat.S_ISDIR(directory.lstat().st_mode):raise ValueError('output_state_directory_rejected')
    saved=cwd/'state/sample.save';raw=regular(saved/'data-file-schema.xml').read_bytes()
    if len(raw)>2*1024**2:raise ValueError('xml_size_rejected')
    doc=ET.fromstring(raw);output=doc.find('output')
    if output is None:raise ValueError('xml_output_missing')
    if stage!='nscf':
        conv=output.find('convergence_info/scf_conv')
        if conv is None or conv.findtext('convergence_achieved')!='true' or not 0<=float(conv.findtext('scf_error'))<=5e-11:raise ValueError('scf_not_converged')
    bands=output.find('band_structure');nks=int(bands.findtext('nks'));expected=64 if stage=='nscf' else 8
    if nks!=expected or int(bands.findtext('nbnd'))!=8 or abs(float(bands.findtext('nelec'))-8)>1e-10:raise ValueError('band_electron_coverage')
    atomic=output.find('atomic_structure')
    if atomic is None or int(atomic.get('nat'))!=2 or len(atomic.findall('atomic_positions/atom'))!=2:raise ValueError('atomic_coverage')
    if stage!='nscf' and (output.find('forces') is None or output.find('stress') is None):raise ValueError('force_stress_missing')
    out={};integer=set();strings={}
    def retain(key,text,is_integer=False):
        try:a=values(text)
        except ValueError:
            if text.strip().lower() in {'nan','inf','infinity','-inf','+inf'}:raise
            strings[key]=text.strip();return
        if is_integer:
            if not np.array_equal(a,a.astype(np.int64)):raise ValueError('xml_integer_metadata')
            a=a.astype(np.int64);integer.add(key)
        out[key]=a
    def walk(node,key):
        for attr,value in sorted(node.attrib.items()):
            if attr=='pseudo_dir':continue
            retain(key+'/@'+attr,value,attr in INT_ATTRS)
        if node.text and node.text.strip():retain(key,node.text,node.tag in INT_TAGS)
        counters={}
        for child in node:
            i=counters.get(child.tag,0);counters[child.tag]=i+1;walk(child,key+'/'+child.tag+f'[{i}]')
    for child in output:
        if child.tag in BLOCKS:walk(child,'xml/'+child.tag)
    energies=[];occupations=[];weights=[];waves=[]
    nodes=bands.findall('ks_energies')
    if len(nodes)!=nks:raise ValueError('kpoint_coverage')
    for i,node in enumerate(nodes,1):
        eig=values(node.findtext('eigenvalues'));occ=values(node.findtext('occupations'))
        if len(eig)!=8 or len(occ)!=8 or np.any(np.diff(eig)<-1e-9) or np.any(occ<0) or np.any(occ>1+1e-9):raise ValueError('orbital_coverage')
        energies.append(eig);occupations.append(occ);weights.append(float(node.find('k_point').get('weight')))
        waves.append(wavefunction(saved/f'wfc{i}.dat',i,int(node.findtext('npw'))))
    if abs(sum(weights)-2)>1e-8 or abs(sum(w*sum(o) for w,o in zip(weights,occupations))-8)>1e-6:raise ValueError('occupation_electron_integral')
    allowed={'data-file-schema.xml','charge-density.dat','Si.UPF' if atomic.find('atomic_positions/atom').get('name')=='Si' else 'C.UPF'}|{f'wfc{i}.dat' for i in range(1,nks+1)}
    if {p.name for p in saved.iterdir()}!=allowed:raise ValueError('checkpoint_file_coverage')
    rho=density(saved/'charge-density.dat')
    cell=np.array([values(atomic.find('cell/'+name).text) for name in ['a1','a2','a3']]);volume=abs(np.linalg.det(cell));zero=np.all(rho['miller']==0,axis=1)
    if zero.sum()!=1 or abs(rho['coeff'][zero][0]*volume-8)>1e-6:raise ValueError('reciprocal_density_electron_integral')
    for key,a in rho.items():out['rho/'+key]=a
    integer.update({'rho/header','rho/miller'})
    for i,wave in enumerate(waves):
        for key,a in wave.items():out[f'wfc/{i}/{key}']=a
        integer.update({f'wfc/{i}/header',f'wfc/{i}/miller'})
    out['eigenvalues']=np.array(energies)
    return dict(arrays=out,integer=integer,strings=strings),dict(kpoints=nks,bands=8,all_wavefunction_coefficients=sum(w['coeff'].size for w in waves),density_G_count=len(rho['coeff']),electron_integral=float((rho['coeff'][zero][0]*volume).real),numeric_arrays=len(out))

def read_cube(path):
    lines=regular(path).read_text().splitlines()
    if len(lines)<9:raise ValueError('cube_incomplete')
    origin=values(lines[2]);axes=np.vstack([values(x) for x in lines[3:6]]);nat=int(origin[0]);shape=axes[:,0]
    if len(origin)!=4 or origin[0]!=2 or nat!=2 or axes.shape!=(3,4) or not np.array_equal(shape,shape.astype(int)) or np.any(shape<1):raise ValueError('cube_header')
    atoms=np.vstack([values(x) for x in lines[6:6+nat]]);rho=values(' '.join(lines[6+nat:]))
    if atoms.shape!=(2,5) or not np.array_equal(atoms[:,0],atoms[:,0].astype(int)) or len(rho)!=int(np.prod(shape)):raise ValueError('cube_coverage')
    charge=float(sum(rho)*abs(np.linalg.det(axes[:,1:])))
    if abs(charge-8)>.003:raise ValueError('cube_electron_integral')
    return dict(arrays={'cube/origin':origin,'cube/axes':axes,'cube/atoms':atoms,'cube/density':rho,'cube/shape':shape.astype(int),'cube/species':atoms[:,0].astype(int),'cube/nat':np.array([nat])},integer={'cube/shape','cube/species','cube/nat'},strings={}),dict(grid_points=len(rho),electron_integral=charge)

def read_dos(path):
    lines=[line for line in regular(path).read_text().splitlines() if line.strip() and not line.lstrip().startswith('#')]
    a=np.vstack([values(line) for line in lines])
    if a.shape!=(2001,3) or not np.allclose(a[:,0],np.linspace(-40,60,2001),atol=1e-7,rtol=0):raise ValueError('dos_grid_coverage')
    if np.min(a[:,1]) < -1e-8 or np.min(np.diff(a[:,2])) < -1e-7 or abs(a[-1,2]-16)>.02:raise ValueError('dos_integral_or_sign')
    return dict(arrays={'dos':a},integer=set(),strings={}),dict(rows=len(a),integrated_states=float(a[-1,2]))

def equivalent(actual,expected,exact=False):
    a,b=actual['arrays'],expected['arrays']
    if set(a)!=set(b) or actual['integer']!=expected['integer'] or actual['strings']!=expected['strings']:raise ValueError('physical_output_schema_mismatch')
    for key,x in a.items():
        y=b[key]
        if x.shape!=y.shape or not np.isfinite(x).all():raise ValueError('physical_output_shape_or_finite:'+key)
        if key in actual['integer']:
            if not np.array_equal(x,y):raise ValueError('integer_metadata_mismatch:'+key)
        elif key.endswith('/coeff') and key.startswith('wfc/') and not exact:continue
        elif not np.allclose(x,y,atol=0 if exact else (2e-5 if key.startswith('cube/') or key=='dos' else 1e-6),rtol=0 if exact else 1e-6):raise ValueError('full_numeric_mismatch:'+key)
    if not exact and 'eigenvalues' in a:
        for ik,eig in enumerate(b['eigenvalues']):
            x=a[f'wfc/{ik}/coeff'];y=b[f'wfc/{ik}/coeff'];begin=0
            while begin<len(eig):
                end=begin+1
                while end<len(eig) and abs(eig[end]-eig[begin])<1e-7:end+=1
                u,singular,vh=np.linalg.svd(x[begin:end]@y[begin:end].conj().T)
                aligned=(u@vh)@y[begin:end]
                if np.max(np.linalg.norm(x[begin:end]-aligned,axis=1))>2e-5:raise ValueError('wavefunction_subspace_mismatch')
                begin=end
