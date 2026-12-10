"""Compare every supported SCF/geometry/restart numerical output."""
import io
import math
import os
from pathlib import Path
import stat
import zipfile

import numpy as np

FIELDS = {'positions', 'numbers', 'cell', 'pbc', 'energy', 'forces', 'density',
          'eigenvalues', 'occupations', 'fermi', 'kpoints', 'kweights'}


def regular_bytes(path, maximum=128 * 1024**2):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            raise ValueError('output_file_rejected:' + path.name)
        data = stream.read(maximum + 1)
    if len(data) != info.st_size:
        raise ValueError('output_file_changed')
    return data


def read_frame(path, recipe):
    raw = regular_bytes(path)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        if (len(members) != len(FIELDS) or
                {member.filename for member in members} != {key + '.npy' for key in FIELDS} or
                sum(member.file_size for member in members) > 128 * 1024**2):
            raise ValueError('frame_archive_schema')
        for member in members:
            with archive.open(member) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2, 0):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise ValueError('frame_array_version')
                if (dtype.kind not in 'fibu' or len(shape) > 3 or
                        any(type(size) is not int or size < 0 for size in shape) or
                        stream.tell()+math.prod(shape)*dtype.itemsize != member.file_size):
                    raise ValueError('frame_array_header')
    with np.load(io.BytesIO(raw), allow_pickle=False) as archive:
        data = {key: archive[key] for key in archive.files}
    for key, values in data.items():
        if values.dtype.kind not in 'fibu' or not np.isfinite(values).all():
            raise ValueError('frame_nonfinite_or_type:' + key)
    count = len(recipe['numbers'])
    shapes = {'positions': (count, 3), 'numbers': (count,), 'cell': (3, 3),
              'pbc': (3,), 'energy': (), 'forces': (count, 3), 'fermi': ()}
    for key, shape in shapes.items():
        if data[key].shape != shape:
            raise ValueError('frame_shape:' + key)
    for key in ['numbers', 'cell', 'pbc']:
        if not np.array_equal(data[key], recipe[key]):
            raise ValueError('frame_input_binding:' + key)
    bands = data['eigenvalues']
    points = data['kpoints']
    if (bands.ndim != 2 or not 1 <= bands.shape[1] <= 64 or
            points.shape != (bands.shape[0], 3) or
            data['occupations'].shape != bands.shape or
            data['kweights'].shape != (bands.shape[0],) or
            bands.shape[0] != int(np.prod(recipe['kpts']))):
        raise ValueError('frame_band_or_kpoint_shape')
    if not np.isclose(data['kweights'].sum(), 1., atol=1e-12, rtol=0):
        raise ValueError('frame_kpoint_weights')
    density = data['density']
    if density.ndim != 3 or any(size < 8 or size > 256 for size in density.shape):
        raise ValueError('frame_density_shape')
    electrons = density.sum() * abs(np.linalg.det(data['cell'])) / density.size
    if not np.isclose(electrons, sum(recipe['numbers']), atol=1e-5, rtol=0):
        raise ValueError('frame_electron_conservation')
    return data


def equivalent(actual, expected, exact=False):
    if actual.keys() != expected.keys():
        raise ValueError('full_output_keys')
    for key, value in actual.items():
        reference = expected[key]
        if value.shape != reference.shape:
            raise ValueError('full_output_shape:' + key)
        if exact or key in {'numbers', 'cell', 'pbc', 'kpoints', 'kweights'}:
            good = np.array_equal(value, reference)
        else:
            good = np.allclose(value, reference, rtol=1e-6, atol=1e-7)
        if not good:
            raise ValueError(('full_replay:' if exact else 'full_output_value:') + key)


def read_workflow(root, recipe):
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError('output_directory_required')
    frames = {name: read_frame(root / (name + '.npz'), recipe)
              for name in ['initial', 'geometry-step1', 'geometry']}
    if not np.array_equal(frames['initial']['positions'], recipe['positions']):
        raise ValueError('initial_positions_binding')
    return frames
