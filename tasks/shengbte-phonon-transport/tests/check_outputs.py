"""Complete numeric output comparison plus independent bulk-BTE identities."""
import re
import stat
import numpy as np

ROOT_FILES = '''KappaTensorVsT_CONV KappaTensorVsT_RTA KappaTensorVsT_sg P3 P3_minus P3_minus_total P3_plus P3_plus_total P3_total ReciprocalLatticeVectors cvVsT dos gruneisen gruneisenVsT_total omega pdos qpoints qpoints_full v v_full w_boundary w_isotopic'''.split()
TEMP_FILES = '''WP3 WP3_minus WP3_plus cumulative_kappaVsOmega_tensor cumulative_kappa_scalar cumulative_kappa_tensor cv gruneisen_total kappa kappa_scalar kappa_sg kappa_tensor w w_anharmonic w_anharmonic_minus w_anharmonic_plus w_final'''.split()


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size < 64*1024**2:
        raise ValueError('output_not_regular_or_size:'+str(path.name))
    return path.read_text()


def numeric(path):
    lines = regular(path).splitlines()
    rows = []
    for line in lines:
        fields = line.split("#", 1)[0].split()
        if not fields:
            raise ValueError('empty_numeric_row:'+path.name)
        rows.append([float(re.sub(r'(?<=[\d.])([+-]\d{3})$', r'E\1', x.replace('D','E'))) for x in fields])
    array = np.asarray(rows, dtype=float)
    if array.ndim != 2 or not array.size or np.isinf(array).any():
        raise ValueError('numeric_array_invalid:'+path.name)
    return array


def close(a, b, label, atol=1e-8, rtol=2e-6):
    if a.shape != b.shape or not np.allclose(a, b, atol=atol, rtol=rtol, equal_nan=False):
        raise ValueError('physical_identity:'+label)


def printed_summary(summary, full, label):
    # Upstream writes E14.5: five significant decimal digits. Compare with the
    # half-unit rounding interval implied by that format, not a fitted tolerance.
    unit=np.power(10.,np.floor(np.log10(np.maximum(abs(full),1e-300)))-4)
    if summary.shape!=full.shape or np.any(abs(summary-full)>.501*unit+1e-30):
        raise ValueError('printed_summary:'+label)


def read(directory, recipe):
    expected = {'BTE.'+name for name in ROOT_FILES}
    for temperature in recipe['temperatures']:
        expected.update(f'T{temperature}K/BTE.'+name for name in TEMP_FILES)
    actual = {str(p.relative_to(directory)) for p in directory.rglob('BTE.*')}
    if actual != expected:
        raise ValueError('full_output_inventory')
    entries=total=0
    for p in directory.rglob('*'):
        entries+=1;total+=p.lstat().st_size
        if entries>500 or total>256*1024**2:raise ValueError('output_tree_limits')
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError('output_tree_special_member')
    data = {name:numeric(directory/name) for name in sorted(expected)}
    omega=data['BTE.omega'];q=data['BTE.qpoints'];nq=recipe['grid']**3
    if omega.ndim!=2 or omega.shape[1]!=6 or q.shape!=(len(omega),6):
        raise ValueError('phonon_shape')
    for name,shape in [('BTE.qpoints_full',(nq,5)),('BTE.v',(omega.size,3)),('BTE.v_full',(nq*6,3)),('BTE.ReciprocalLatticeVectors',(3,3)),('BTE.dos',(100,2)),('BTE.pdos',(100,3))]:
        if data[name].shape!=shape:raise ValueError('shape:'+name)
    close(q[:,0],np.arange(1,len(q)+1),'irreducible_q_ids',0,0)
    close(data['BTE.qpoints_full'][:,0],np.arange(1,nq+1),'full_q_ids',0,0)
    if np.any(q[:,2]<=0) or int(q[:,2].sum())!=nq or np.any(omega < -1e-7):
        raise ValueError('phonon_symmetry_or_stability')
    rates_frequency=omega.T.ravel()
    stationary=(omega.T.ravel()==0) | np.all(data['BTE.v']==0,axis=1)
    undefined_count=0
    for name,value in data.items():
        nonfinite=~np.isfinite(value)
        if nonfinite.any():
            allowed=np.zeros(value.shape,dtype=bool)
            if name.endswith('/BTE.w_final') and value.shape==(omega.size,2):
                allowed[:,1]=stationary
            if np.any(nonfinite & ~allowed):raise ValueError('nonfinite:'+name)
            undefined_count+=int(nonfinite.sum())
    for index,temperature in enumerate(recipe['temperatures']):
        prefix=f'T{temperature}K/BTE.'
        get=lambda key:data[prefix+key]
        for key in ['w','w_anharmonic','w_anharmonic_plus','w_anharmonic_minus','w_final','WP3','WP3_plus','WP3_minus']:
            if get(key).shape!=(omega.size,2):raise ValueError('mode_shape:'+key)
            close(get(key)[:,0],rates_frequency,'mode_frequency:'+key,atol=1e-3,rtol=2e-5)
        tensor=get('kappa_tensor');scalar=get('kappa_scalar');bands=get('kappa')
        if tensor.shape[1]!=10 or not 2<=len(tensor)<=1000 or scalar.shape!=(len(tensor),2) or bands.shape!=(len(tensor),55):
            raise ValueError('complete_iteration_shape')
        for value in [tensor,scalar,bands]:close(value[:,0],np.arange(len(tensor)),'iteration_index',0,0)
        close(bands[:,1:].reshape(-1,6,9).sum(axis=1),tensor[:,1:],'band_tensor_sum')
        close(tensor[:,[1,5,9]].sum(axis=1)/3,scalar[:,1],'tensor_trace')
        if scalar[-1,1]<=0 or abs((scalar[-1,1]-scalar[-2,1])/scalar[-2,1])>=1.01e-5:
            raise ValueError('bulk_iteration_not_converged')
        summary=data['BTE.KappaTensorVsT_CONV']
        if summary.shape!=(2,11) or summary[index,0]!=temperature or summary[index,-1]!=len(tensor)-1:
            raise ValueError('temperature_convergence_summary')
        printed_summary(summary[index,1:10],tensor[-1,1:],'converged_summary')
        rta=data['BTE.KappaTensorVsT_RTA']
        if rta.shape!=(2,10) or rta[index,0]!=temperature:raise ValueError('rta_summary')
        printed_summary(rta[index,1:],tensor[0,1:],'rta_initial')
        for key in ['cumulative_kappa_tensor','cumulative_kappaVsOmega_tensor']:
            a=get(key)
            if a.shape!=(100,10) or not np.all(np.diff(a[:,0])>0):raise ValueError('cumulative_shape_or_axis')
            close(a[-1,1:],tensor[-1,1:],'cumulative_endpoint')
        cumulative=get('cumulative_kappa_scalar')
        if cumulative.shape!=(100,2):raise ValueError('cumulative_scalar_shape')
        close(cumulative[:,0],get('cumulative_kappa_tensor')[:,0],'cumulative_axis',0,0)
        close(cumulative[:,1],get('cumulative_kappa_tensor')[:,[1,5,9]].sum(axis=1)/3,'cumulative_trace')
        close(get('w')[:,1],get('w_anharmonic')[:,1]+data['BTE.w_isotopic'][:,1],'scattering_sum')
    return data,dict(files=len(data),numeric_values=sum(v.size for v in data.values()),grid_points=nq,irreducible_points=len(omega),temperatures=recipe['temperatures'],documented_stationary_mode_undefined_rates=undefined_count)


def equivalent(candidate,reference,exact=False):
    if candidate.keys()!=reference.keys():raise ValueError('output_set_mismatch')
    for name,a in candidate.items():
        b=reference[name]
        if a.shape!=b.shape or not np.array_equal(np.isnan(a),np.isnan(b)):
            raise ValueError('output_shape_or_undefined_mask:'+name)
        valid=np.isfinite(a)
        if exact:
            if not np.array_equal(a[valid],b[valid]):raise ValueError('complete_replay:'+name)
        elif not np.allclose(a[valid],b[valid],rtol=2e-6,atol=1e-8):
            raise ValueError('complete_output_numeric:'+name)
    return dict(correct=True,all_numeric_values_compared=True,undefined_masks_exact=True)
