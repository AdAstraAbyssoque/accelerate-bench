"""Official JW atmosphere workflows on the complete 240-km spherical mesh."""
import math
import shutil
from pathlib import Path

import netCDF4
import numpy as np

MESH = 'x1.10242'
START = '2000-01-01_00:00:00'
DURATION = 3600
DT = 450
OUTPUT_INTERVAL = '00:30:00'


def rotate_grid(original, destination, angle):
    """Rotate the official mesh about Earth's polar axis; metric arrays persist."""
    shutil.copyfile(original, destination)
    if angle == 0.0:
        return
    if not math.isfinite(angle) or not 0 <= angle < 2 * math.pi:
        raise ValueError('grid_rotation_invalid')
    cosine, sine = math.cos(angle), math.sin(angle)
    with netCDF4.Dataset(destination, 'r+') as grid:
        grid.set_auto_mask(False)
        for suffix in ['Cell', 'Edge', 'Vertex']:
            x = np.asarray(grid['x' + suffix][:], dtype=np.float64)
            y = np.asarray(grid['y' + suffix][:], dtype=np.float64)
            grid['x' + suffix][:] = cosine * x - sine * y
            grid['y' + suffix][:] = sine * x + cosine * y
            lon = np.asarray(grid['lon' + suffix][:], dtype=np.float64)
            grid['lon' + suffix][:] = (lon + angle) % (2 * math.pi)


def create_initializer(data_root, destination, recipe):
    destination.mkdir()
    templates = data_root / 'jw-config'
    rotate_grid(data_root / (MESH + '.grid.nc'), destination / (MESH + '.grid.nc'), recipe['rotation'])
    for name in ['namelist.init_atmosphere', 'streams.init_atmosphere']:
        text = (templates / name).read_text().replace('x1.40962', MESH).replace('0000-01-01_00:00:00', START)
        if name == 'namelist.init_atmosphere':
            text = text.replace('config_init_case = 2', 'config_init_case = ' + str(recipe['init_case']))
        (destination / name).write_text(text)


def create_forecast(data_root, destination, *, recovery=False):
    destination.mkdir()
    templates = data_root / 'jw-config'
    for name in ['namelist.atmosphere', 'streams.atmosphere', 'stream_list.atmosphere.output']:
        text = (templates / name).read_text().replace('x1.40962', MESH)
        text = text.replace('0000-01-01_00:00:00', '2000-01-01_01:00:00' if recovery else START)
        text = text.replace("'16_00:00:00'", "'01:00:00'").replace('120000.', '240000.')
        text = text.replace('5_00:00:00', '01:00:00').replace('24:00:00', OUTPUT_INTERVAL)
        if recovery:
            text = text.replace('config_do_restart = false', 'config_do_restart = true')
        (destination / name).write_text(text)


def restart_name(recovery=False):
    return 'restart.2000-01-01_' + ('02' if recovery else '01') + '.00.00.nc'
