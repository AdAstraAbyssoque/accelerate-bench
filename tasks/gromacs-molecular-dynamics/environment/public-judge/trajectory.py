"""Bounded TRR reader for the double-precision application contract.

Format follows GROMACS 2020.4 src/gromacs/fileio/trrio.cpp and gmxfio_xdr.cpp.
All stored positions, velocities and forces are compared, not sampled atoms.
"""
import math
import os
from pathlib import Path
import stat
import struct


def read_regular(path,maximum=128*1024**2):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=maximum:raise ValueError('invalid_output_file')
        data=stream.read(maximum+1)
    if len(data)!=info.st_size:raise ValueError('output_changed_during_read')
    return data


def frames(path,natoms,steps,stride=50):
    data=read_regular(path);offset=0;rows=[]
    def take(fmt):
        nonlocal offset
        size=struct.calcsize(fmt)
        if offset+size>len(data):raise ValueError('truncated_trajectory')
        value=struct.unpack_from(fmt,data,offset);offset+=size;return value
    while offset<len(data):
        magic,maximum,length=take('>3i')
        if (magic,maximum,length)!=(1993,13,12):raise ValueError('trajectory_header_invalid')
        if data[offset:offset+12]!=b'GMX_trn_file':raise ValueError('trajectory_version_invalid')
        offset+=12
        ir,e,box,vir,pres,top,sym,x,v,f,count,step,nre=take('>13i')
        if (ir,e,vir,pres,top,sym,nre)!=(0,0,0,0,0,0,0):raise ValueError('unexpected_trajectory_section')
        if count!=natoms or box!=72 or (x,v,f)!=(24*natoms,)*3:raise ValueError('trajectory_shape_invalid')
        timestamp,lam=take('>2d')
        if not math.isfinite(timestamp) or not math.isfinite(lam):raise ValueError('nonfinite_trajectory')
        arrays={'box':take('>9d')}
        for name in ('x','v','f'):arrays[name]=take('>'+str(3*natoms)+'d')
        if any(not math.isfinite(value) for values in arrays.values() for value in values):raise ValueError('nonfinite_trajectory')
        rows.append(dict(step=step,time=timestamp,lam=lam,**arrays))
        if len(rows)>steps//stride+1:raise ValueError('extra_trajectory_frames')
    if [r['step'] for r in rows]!=list(range(0,steps+1,stride)):raise ValueError('missing_or_reordered_trajectory_frames')
    return rows


def compare(actual,expected,tolerances):
    if len(actual)!=len(expected):raise ValueError('trajectory_frame_count_mismatch')
    maxima={key:0.0 for key in ('box','x','v','f')}
    for observed,target in zip(actual,expected,strict=True):
        if observed['step']!=target['step'] or abs(observed['time']-target['time'])>1e-12 or observed['lam']!=target['lam']:
            raise ValueError('trajectory_step_or_time_mismatch')
        for key in maxima:
            if len(observed[key])!=len(target[key]):raise ValueError('trajectory_shape_mismatch')
            absolute,relative=tolerances[key]
            for index,(value,reference) in enumerate(zip(observed[key],target[key],strict=True)):
                error=abs(value-reference)
                if key=='x':
                    # The selected upstream fixtures have orthorhombic boxes.
                    period=target['box'][(index%3)*4]
                    if period<=0:raise ValueError('invalid_periodic_box')
                    error=abs((value-reference+period/2)%period-period/2)
                maxima[key]=max(maxima[key],error)
                if error>absolute+relative*abs(reference):raise ValueError('trajectory_'+key+'_mismatch')
    return maxima
