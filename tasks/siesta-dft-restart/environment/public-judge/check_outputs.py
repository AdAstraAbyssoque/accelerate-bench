"""Read and compare every value in Siesta physical output and restart state."""
import math
import re
import stat
import struct
from pathlib import Path
import numpy as np

FLOAT=r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][-+]?\d+)?'

def regular(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<64*1024**2:raise ValueError('missing_or_invalid_output:'+path.name)
    return path

def numbers(path):
    tokens=regular(path).read_text().split()
    try:values=np.array([float(x.replace('D','E').replace('d','e')) for x in tokens])
    except ValueError:raise ValueError('invalid_numeric_output:'+path.name)
    if not len(values) or not np.isfinite(values).all():raise ValueError('nonfinite_output:'+path.name)
    return values

def records(path):
    raw=regular(path).read_bytes();offset=0;out=[]
    while offset<len(raw):
        if offset+8>len(raw):raise ValueError('truncated_fortran_record')
        count=struct.unpack_from('<i',raw,offset)[0];offset+=4
        if count<0 or offset+count+4>len(raw):raise ValueError('invalid_fortran_record')
        out.append(raw[offset:offset+count]);offset+=count
        if struct.unpack_from('<i',raw,offset)[0]!=count:raise ValueError('fortran_record_marker_mismatch')
        offset+=4
    return out

def grid(path):
    rows=records(path)
    if len(rows)<3 or len(rows[0])!=72 or len(rows[1])!=16:raise ValueError('grid_header_invalid')
    cell=np.frombuffer(rows[0],dtype='<f8').copy().reshape(3,3)
    nx,ny,nz,spin=struct.unpack('<4i',rows[1]);shape=(nx,ny,nz,spin)
    if min(shape)<1 or max(shape)>512 or spin!=1 or len(rows)!=2+ny*nz*spin:raise ValueError('grid_shape_invalid')
    if any(len(r)!=4*nx for r in rows[2:]):raise ValueError('grid_row_incomplete')
    values=np.frombuffer(b''.join(rows[2:]),dtype='<f4').astype(float)
    if not np.isfinite(values).all() or not np.isfinite(cell).all():raise ValueError('grid_nonfinite')
    return cell,np.array(shape),values

def read(cwd,recipe,stdout):
    atoms=3 if recipe['kind']=='water' else 2
    out={}
    eig=numbers(cwd/'result.EIG');nb,spin,nk=map(int,eig[1:4]);stride=1+nb*spin
    if nb<8 or spin!=1 or nk<1 or len(eig)!=4+nk*stride:raise ValueError('eigenvalue_coverage')
    if not np.array_equal(eig[4::stride],np.arange(1,nk+1)):raise ValueError('eigenvalue_kpoint_indices')
    out['EIG']=eig
    force=numbers(cwd/'result.FA')
    if len(force)!=1+4*atoms or force[0]!=atoms or not np.array_equal(force[1::4],np.arange(1,atoms+1)):raise ValueError('force_coverage')
    out['FA']=force
    xv=numbers(cwd/'result.XV')
    if len(xv)!=19+8*atoms or xv[18]!=atoms:raise ValueError('geometry_coverage')
    out['XV']=xv
    lines=regular(cwd/'FORCE_STRESS').read_text().splitlines()
    if len(lines)!=5+atoms:raise ValueError('stress_coverage')
    expected_symbols=['O','H','H'] if atoms==3 else ['Si','Si']
    if [line.split()[-1] for line in lines[5:]]!=expected_symbols:raise ValueError('stress_species')
    stress=np.array([float(x) for line in lines[:5] for x in line.split()]+[float(x) for line in lines[5:] for x in line.split()[:-1]])
    if len(stress)!=11+5*atoms or stress[10]!=atoms or not np.isfinite(stress).all():raise ValueError('stress_coverage')
    out['FORCE_STRESS']=stress
    rows=records(cwd/'result.DM')
    if len(rows)<3 or len(rows[0])!=20:raise ValueError('density_matrix_header')
    header=np.frombuffer(rows[0],dtype='<i4').copy();orbitals,nspin=header[:2]
    if orbitals!=nb or nspin!=1 or min(header[2:])<1 or len(rows[1])!=4*orbitals:raise ValueError('density_matrix_header')
    counts=np.frombuffer(rows[1],dtype='<i4').copy();nnz=int(sum(counts))
    if min(counts)<1 or len(rows)!=2+orbitals*(1+nspin):raise ValueError('density_matrix_coverage')
    if any(len(rows[2+i])!=4*counts[i] for i in range(orbitals)):raise ValueError('density_matrix_indices')
    indices=np.frombuffer(b''.join(rows[2:2+orbitals]),dtype='<i4').copy()
    if np.any(indices<1) or np.any(indices>orbitals*np.prod(header[2:])):raise ValueError('density_matrix_indices')
    if any(len(rows[2+orbitals+i])!=8*counts[i] for i in range(orbitals)):raise ValueError('density_matrix_data')
    dm=np.frombuffer(b''.join(rows[2+orbitals:]),dtype='<f8').copy()
    if len(dm)!=nnz or not np.isfinite(dm).all():raise ValueError('density_matrix_data')
    out['DM.header']=header;out['DM.counts']=counts;out['DM.indices']=indices;out['DM']=dm
    points=0;charge=None
    for suffix in ['RHO','DRHO','VT','VH']:
        cell,shape,values=grid(cwd/f'result.{suffix}')
        out[suffix+'.cell']=cell;out[suffix+'.shape']=shape;out[suffix]=values;points+=len(values)
        if suffix=='RHO':
            charge=float(np.mean(values)*abs(np.linalg.det(cell)))
            if abs(charge-8)>0.15:raise ValueError('electron_density_integral')
    text=stdout.read_text(errors='replace')
    if 'SCF Convergence' not in text and 'SCF cycle converged' not in text:raise ValueError('scf_convergence_missing')
    if 'SCF_NOT_CONV' in text or 'SCF did not converge' in text:raise ValueError('scf_unconverged')
    energy=re.findall(r'siesta:\s+E_KS\(eV\)\s*=\s*('+FLOAT+')',text)
    if not energy:raise ValueError('total_energy_missing')
    out['energy']=np.array([float(energy[-1].replace('D','E'))])
    if not np.isfinite(out['energy']).all():raise ValueError('nonfinite_energy')
    return out,dict(atoms=atoms,orbitals=nb,kpoints=nk,grid_values=points,density_matrix_nonzeros=nnz,electron_integral=charge,physical_arrays=len(out))

def equivalent(actual,expected,exact=False):
    if set(actual)!=set(expected):raise ValueError('output_set_mismatch')
    for key,a in actual.items():
        b=expected[key]
        if a.shape!=b.shape or not np.isfinite(a).all():raise ValueError('output_shape_or_finite:'+key)
        if key.endswith(('.header','.counts','.indices','.shape')):
            if not np.array_equal(a,b):raise ValueError('integer_metadata_mismatch:'+key)
            continue
        atol=0 if exact else (2e-5 if key.rsplit('.',1)[-1] in {'RHO','DRHO','VT','VH','DM'} else 1e-5)
        if not np.allclose(a,b,rtol=0 if exact else 1e-6,atol=atol):raise ValueError('full_numeric_mismatch:'+key)
