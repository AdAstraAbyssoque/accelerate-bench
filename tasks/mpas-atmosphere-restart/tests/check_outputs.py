"""Complete native NetCDF arrays plus independent atmospheric consistency gates."""
import math
import stat
from datetime import datetime, timedelta
from pathlib import Path

import netCDF4
import numpy as np

MAX_FILE = 128 * 1024 * 1024
MAX_VALUES = 40_000_000
STATIC_GEOMETRY = {'latCell', 'lonCell', 'xCell', 'yCell', 'zCell', 'latEdge', 'lonEdge', 'xEdge', 'yEdge', 'zEdge', 'latVertex', 'lonVertex', 'xVertex', 'yVertex', 'zVertex', 'cellsOnEdge', 'nEdgesOnCell', 'nEdgesOnEdge', 'edgesOnCell', 'edgesOnEdge', 'weightsOnEdge', 'dvEdge', 'dcEdge', 'angleEdge', 'areaCell', 'areaTriangle', 'cellsOnCell', 'verticesOnCell', 'verticesOnEdge', 'edgesOnVertex', 'cellsOnVertex', 'kiteAreasOnVertex', 'meshDensity', 'indexToCellID', 'indexToEdgeID', 'indexToVertexID'}


def read_dataset(path, times):
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= MAX_FILE:
        raise ValueError('netcdf_output_file')
    with path.open('rb') as stream:
        if stream.read(4) not in (b'CDF\x01', b'CDF\x02', b'CDF\x05'):
            raise ValueError('native_classic_netcdf_required')
    arrays = {}
    variable_dimensions = {}
    count = 0
    with netCDF4.Dataset(path) as dataset:
        dataset.set_auto_mask(False)
        dimensions = {name: len(value) for name, value in dataset.dimensions.items()}
        required = {'nCells': 10242, 'nEdges': 30720, 'nVertices': 20480, 'nVertLevels': 26, 'nVertLevelsP1': 27, 'Time': len(times)}
        if any(dimensions.get(k) != v for k, v in required.items()):
            raise ValueError('atmosphere_dimensions')
        if not 60 <= len(dataset.variables) <= 300 or len(dimensions) > 32:
            raise ValueError('atmosphere_variable_schema')
        for name, variable in dataset.variables.items():
            if variable.dtype.kind not in 'iufS' or len(variable.shape) > 5:
                raise ValueError('atmosphere_variable_type')
            size = math.prod(variable.shape)
            count += size
            if count > MAX_VALUES:
                raise ValueError('atmosphere_array_budget')
            array = np.asarray(variable[:]).copy()
            if array.dtype.kind != 'S' and not np.isfinite(array).all():
                raise ValueError('atmosphere_nonfinite_array')
            arrays[name] = array
            variable_dimensions[name] = tuple(variable.dimensions)
    if not {'xtime', 'rho', 'theta', 'u', 'w', 'zgrid', 'areaCell'} <= arrays.keys():
        raise ValueError('atmosphere_required_fields')
    layouts = {'rho': ('Time','nCells','nVertLevels'), 'theta': ('Time','nCells','nVertLevels'), 'u': ('Time','nEdges','nVertLevels'), 'w': ('Time','nCells','nVertLevelsP1'), 'zgrid': ('nCells','nVertLevelsP1'), 'areaCell': ('nCells',), 'xtime': ('Time','StrLen')}
    if 'pressure' in arrays: layouts['pressure'] = ('Time','nCells','nVertLevels')
    if any(variable_dimensions[name] != layout for name,layout in layouts.items()):
        raise ValueError('atmosphere_required_field_layout')
    actual_times = [b''.join(row).decode('ascii').strip(' \x00') for row in arrays['xtime']]
    if actual_times != times:
        raise ValueError('atmosphere_time_sequence')
    rho = arrays['rho'].astype(np.float64)
    theta = arrays['theta']
    if not ((rho > 0).all() and (rho < 3).all() and (theta > 150).all() and (theta < 2000).all()):
        raise ValueError('atmosphere_thermodynamics')
    if np.max(np.abs(arrays['u'])) >= 200 or np.max(np.abs(arrays['w'])) >= 20:
        raise ValueError('atmosphere_velocity_bound')
    if 'pressure' in arrays and not ((arrays['pressure'] > 100).all() and (arrays['pressure'] < 120000).all()):
        raise ValueError('atmosphere_pressure_bound')
    area = arrays['areaCell'].astype(np.float64)
    zgrid = arrays['zgrid'].astype(np.float64)
    thickness = np.diff(zgrid, axis=-1)
    if not (area > 0).all() or not (thickness > 0).all():
        raise ValueError('atmosphere_grid_measure')
    expected_area = 4 * math.pi * 6371229.0 ** 2
    if not math.isclose(float(area.sum()), expected_area, rel_tol=2e-6):
        raise ValueError('atmosphere_spherical_area')
    masses = (rho * thickness[None, :, :] * area[None, :, None]).sum(axis=(1, 2))
    if not ((masses > 4e18).all() and (masses < 6e18).all()):
        raise ValueError('atmosphere_mass_bound')
    drift = float(np.max(np.abs(masses / masses[0] - 1)))
    if drift > 1e-6:
        raise ValueError('atmosphere_mass_conservation')
    return dict(dimensions=dimensions, variable_dimensions=variable_dimensions, arrays=arrays, checks=dict(variables=len(arrays),values=count,times=times,mass_kg=masses.tolist(),mass_relative_drift=drift))


def times(start, offsets):
    base = datetime.strptime(start, '%Y-%m-%d_%H:%M:%S')
    return [(base + timedelta(seconds=offset)).strftime('%Y-%m-%d_%H:%M:%S') for offset in offsets]


def equivalent(actual, expected, exact=False):
    if actual['dimensions'] != expected['dimensions'] or actual['variable_dimensions'] != expected['variable_dimensions'] or actual['arrays'].keys() != expected['arrays'].keys():
        raise ValueError('atmosphere_output_schema_mismatch')
    for name, left in actual['arrays'].items():
        right = expected['arrays'][name]
        if left.shape != right.shape or left.dtype.kind != right.dtype.kind:
            raise ValueError('atmosphere_array_schema_mismatch')
        equal = np.array_equal(left, right) if exact or left.dtype.kind != 'f' or name in STATIC_GEOMETRY else np.allclose(left, right, rtol=1e-6, atol=2e-6)
        if not equal:
            raise ValueError('atmosphere_complete_array_mismatch:' + name)
    return True
