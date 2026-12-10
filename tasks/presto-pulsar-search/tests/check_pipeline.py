"""Independent checks of all Fourier bins and complete PRESTO fold state."""
import io,struct,re
from pathlib import Path
import numpy as np


def parse_pfd(raw):
    f=io.BytesIO(raw)
    def take(fmt):
        n=struct.calcsize('<'+fmt);data=f.read(n)
        if len(data)!=n:raise ValueError('pfd_truncated')
        return struct.unpack('<'+fmt,data)
    ndm,npd,npdot,nsub,npart=take('5i')
    bins,nchan,pstep,pdstep,dmstep,ndmf,npf=take('7i')
    if not (ndm==0 and npd==513 and npdot==513 and nsub==1 and npart==8 and bins==128 and nchan==1):raise ValueError('pfd_work_reduced')
    strings=[]
    for _ in range(4):
        size=take('i')[0]
        if not 0<=size<=4096:raise ValueError('pfd_string_invalid')
        data=f.read(size)
        if len(data)!=size:raise ValueError('pfd_truncated')
        strings.append(data.decode('ascii'))
    coords=f.read(32)
    if len(coords)!=32 or b':' not in coords[:16] or b':' not in coords[16:]:raise ValueError('pfd_coordinates_invalid')
    header=take('9d')
    periods=[]
    for _ in range(3):
        power,padding=take('2f');periods.append((power,*take('3d')))
    orbit=take('7d')
    grids=take('d'*(ndm+npd+npdot))
    profiles=np.asarray(take('d'*(npart*nsub*bins))).reshape(npart,nsub,bins)
    stats=np.asarray(take('d'*(npart*nsub*7))).reshape(npart,nsub,7)
    if f.read(1):raise ValueError('pfd_trailing_bytes')
    numeric=np.concatenate([np.asarray(header),np.ravel(periods),orbit,grids,profiles.ravel(),stats.ravel()])
    if not np.isfinite(numeric).all():raise ValueError('pfd_nonfinite')
    return dict(strings=strings,header=header,periods=periods,orbit=orbit,grids=grids,profiles=profiles,stats=stats)


def check(path,signal,recipe):
    data=(path/'signal.fft').read_bytes()
    if len(data)!=signal.size*4:raise ValueError('fft_incomplete')
    actual=np.frombuffer(data,dtype='<c8').astype(np.complex128)
    expected=np.fft.rfft(signal.astype(np.float64))
    unpacked=np.concatenate([[actual[0].real],actual[1:],[actual[0].imag]])
    if not np.isfinite(unpacked).all() or not np.allclose(unpacked,expected,rtol=2e-4,atol=.02):raise ValueError('fft_full_bin_mismatch')
    pfd=parse_pfd((path/'signal_ACCEL_Cand_1.pfd').read_bytes())
    dt,start,end,tepoch,bepoch,v,lo,width,dm=pfd['header']
    stats=pfd['stats'];profiles=pfd['profiles']
    if dt!=recipe['dt'] or start!=0 or end!=1 or dm!=0:raise ValueError('fold_metadata_mismatch')
    if stats[:,:,0].sum()!=signal.size or not (stats[:,:,3]==128).all():raise ValueError('fold_input_coverage')
    for i in range(8):
        chunk=signal[i*signal.size//8:(i+1)*signal.size//8].astype(np.float64)
        if not np.isclose(stats[i,0,1],chunk.mean(),atol=1e-7,rtol=1e-7):raise ValueError('fold_data_mean')
        if not np.isclose(stats[i,0,2],chunk.var(ddof=1),atol=1e-6,rtol=1e-6):raise ValueError('fold_data_variance')
        # PRESTO accumulates complete phase cycles and retains a partial-cycle
        # buffer: per-subintegration profile flux is not the raw sample sum.
        # Full profiles are compared with pristine outputs separately.
        if not np.isclose(stats[i,0,4],profiles[i].mean(),atol=1e-10,rtol=1e-10):raise ValueError('fold_profile_mean')
    period,pdot=pfd['periods'][0][1:3]
    T=signal.size*dt
    if abs(1/period-recipe['frequency'])>.2/T:raise ValueError('injected_frequency_not_recovered')
    if abs(-pdot/period**2-recipe['fdot'])>1/T**2:raise ValueError('injected_acceleration_not_recovered')
    best=(path/'signal_ACCEL_Cand_1.pfd.bestprof').read_text()
    pairs=[line.split() for line in best.splitlines() if line and not line.startswith('#')]
    if len(pairs)!=128 or [int(x[0]) for x in pairs]!=list(range(128)):raise ValueError('best_profile_incomplete')
    y=np.array([float(x[1]) for x in pairs])
    if not np.isfinite(y).all() or y.max()-np.median(y)<100:raise ValueError('pulse_profile_missing')
    return dict(all_fft_bins=int(expected.size),folded_samples=int(stats[:,:,0].sum()),subintegrations=8,profile_bins=128,period_grid=513,pdot_grid=513,independent_moments=True,profile_moment_binding=True,recovered_frequency=1/period,recovered_fdot=-pdot/period**2,max_fft_error=float(np.max(np.abs(unpacked-expected))))


def canonical_candidates(raw):
    # Upstream fwrite(fourierprops) includes two four-byte ABI alignment holes.
    # Preserve every one of the 17 numeric members, ignoring only those holes.
    layout=struct.Struct('<df4xdf4xd12f')
    if len(raw)%layout.size or not 1<=len(raw)//layout.size<=10000:raise ValueError('candidate_record_count')
    canonical=bytearray(raw)
    for offset in range(0,len(raw),layout.size):
        values=layout.unpack_from(raw,offset)
        if not np.isfinite(values).all() or values[0]<=0:raise ValueError('candidate_record_invalid')
        canonical[offset+12:offset+16]=b'\0'*4
        canonical[offset+28:offset+32]=b'\0'*4
    return bytes(canonical)
