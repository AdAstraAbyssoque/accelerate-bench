"""Parse and compare complete VPIC energy, field, hydro and particle dumps."""
from pathlib import Path
import math
import re
import stat
import struct

KINDS = {'fields': (1, 80, 3), 'ehydro': (2, 64, 3), 'ihydro': (2, 64, 3),
         'eparticle': (3, 32, 1), 'iparticle': (3, 32, 1)}


def _tree(root):
    metadata = root.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or root.is_symlink():
        raise ValueError('output_root_directory_rejected')
    entries = total = 0
    for path in root.iterdir():
        info = path.lstat(); entries += 1; total += info.st_size
        if not stat.S_ISREG(info.st_mode) or path.is_symlink():
            raise ValueError('output_special_file_rejected')
    if entries > 100 or total > 256 * 1024**2:
        raise ValueError('output_tree_limits_exceeded')


def energies(path, steps):
    lines = path.read_text().splitlines()
    rows = []
    for line in lines:
        if not line or line.startswith('%'):
            continue
        fields = line.split()
        if len(fields) != 9:
            raise ValueError('energy_layout_invalid')
        step = int(fields[0]); values = tuple(float(x) for x in fields[1:])
        if any(not math.isfinite(x) or x < 0 for x in values):
            raise ValueError('energy_value_invalid')
        rows.append((step, values))
    if [row[0] for row in rows] != steps:
        raise ValueError('energy_steps_mismatch')
    return rows


def binary_dump(path, kind, step, rank, grid):
    data = path.read_bytes()
    if len(data) < 115:
        raise ValueError('dump_truncated')
    if tuple(data[:5]) != (8, 2, 4, 4, 8):
        raise ValueError('dump_abi_mismatch')
    values = struct.unpack_from('<hifd6i10f3if', data, 5)
    if values[0] != -13570 or values[1] != -559038737 or values[2] != 1.0 or values[3] != 1.0:
        raise ValueError('dump_sentinel_mismatch')
    version, dump_type, got_step, nx, ny, nz = values[4:10]
    got_rank, nproc = values[-4:-2]
    expected_type, item_size, ndim = KINDS[kind]
    local_grid = (grid[0], grid[1] // 2, grid[2])
    if (version, dump_type, got_step, nx, ny, nz, got_rank, nproc) != (
            0, expected_type, step, *local_grid, rank, 2):
        raise ValueError('dump_header_mismatch')
    offset = 103
    got_size, got_ndim = struct.unpack_from('<ii', data, offset); offset += 8
    if got_size != item_size or got_ndim != ndim:
        raise ValueError('dump_array_header_mismatch')
    if len(data) < offset + 4 * got_ndim:
        raise ValueError('dump_truncated')
    dims = struct.unpack_from('<' + 'i' * got_ndim, data, offset); offset += 4 * got_ndim
    if any(value <= 0 or value > 10_000_000 for value in dims):
        raise ValueError('dump_dimension_invalid')
    expected_dims = (grid[0] + 2, grid[1] // 2 + 2, grid[2] + 2) if ndim == 3 else None
    if expected_dims and dims != expected_dims:
        raise ValueError('dump_array_header_mismatch')
    if ndim == 1 and (len(dims) != 1 or dims[0] <= 0):
        raise ValueError('particle_count_invalid')
    if len(data) - offset != math.prod(dims) * item_size:
        raise ValueError('dump_payload_size_mismatch')
    return {'header': data[:offset], 'payload': data[offset:], 'items': math.prod(dims)}


def outputs(root: Path, recipe):
    _tree(root)
    steps = list(range(0, recipe['steps'] + 1, recipe['interval']))
    energy = energies(root / 'energies', steps)
    dumps = {}
    expected = {'energies'}
    for kind in KINDS:
        for step in steps:
            for rank in range(2):
                name = f'{kind}.{step}.{rank}'; expected.add(name)
                dumps[name] = binary_dump(root / name, kind, step, rank,
                                          (recipe['nx'], recipe['ny'], 1))
    checkpoints = []
    for step in steps:
        for rank in range(2):
            name = f'checkpt.{step}.{rank}'; expected.add(name)
            path = root / name
            if not path.is_file() or path.is_symlink() or not 1024 < path.stat().st_size < 64 * 1024**2:
                raise ValueError('checkpoint_invalid')
            checkpoints.append(path)
    actual = {p.name for p in root.iterdir()}
    if actual != expected:
        raise ValueError('output_inventory_mismatch')
    return {'energy': energy, 'dumps': dumps, 'checkpoints': checkpoints,
            'metrics': {'energy_rows': len(energy), 'binary_dumps': len(dumps),
                        'checkpoint_files': len(checkpoints),
                        'particle_records': sum(v['items'] for k,v in dumps.items() if 'particle' in k),
                        'field_cells': sum(v['items'] for k,v in dumps.items() if k.startswith('fields'))}}


def equivalent(left, right):
    if len(left['energy']) != len(right['energy']) or left['dumps'].keys() != right['dumps'].keys():
        raise ValueError('complete_output_mismatch:inventory')
    for (ls, lv), (rs, rv) in zip(left['energy'], right['energy']):
        if ls != rs or any(abs(a-b) > 2e-6 + 2e-6 * max(abs(a), abs(b), 1.) for a,b in zip(lv,rv)):
            raise ValueError('complete_output_mismatch:energies')
    for name in left['dumps']:
        a, b = left['dumps'][name], right['dumps'][name]
        if a['header'] != b['header'] or a['payload'] != b['payload']:
            raise ValueError('complete_output_mismatch:binary_diagnostics')
    return True


def restart_equivalent(root: Path, continuous, recipe):
    """Require every post-checkpoint diagnostic to match the continuous run."""
    _tree(root)
    resumed_steps=list(range(2*recipe['interval'],recipe['steps']+1,recipe['interval']))
    expected={'energies',*(f'checkpt.{recipe["interval"]}.{rank}' for rank in range(2))}
    for step in resumed_steps:
        expected.update(f'{kind}.{step}.{rank}' for kind in KINDS for rank in range(2))
        expected.update(f'checkpt.{step}.{rank}' for rank in range(2))
    if {path.name for path in root.iterdir()} != expected:
        raise ValueError('checkpoint_restart_inventory_mismatch')
    rows = energies(root / 'energies', resumed_steps)
    targets={step:value for step,value in continuous['energy']}
    for step,values in rows:
        if any(abs(a-b) > 2e-6 + 2e-6 * max(abs(a),abs(b),1.)
               for a,b in zip(values,targets[step])):
            raise ValueError('checkpoint_restart_mismatch:energies')
    for step in resumed_steps:
        for kind in KINDS:
            for rank in range(2):
                name = f'{kind}.{step}.{rank}'
                parsed = binary_dump(root / name, kind, step, rank,
                                     (recipe['nx'], recipe['ny'], 1))
                target = continuous['dumps'][name]
                if parsed['header'] != target['header'] or parsed['payload'] != target['payload']:
                    raise ValueError('checkpoint_restart_mismatch:binary_diagnostics')
        for rank in range(2):
            checkpoint=root/f'checkpt.{step}.{rank}'
            if not 1024 < checkpoint.stat().st_size < 64*1024**2:
                raise ValueError('checkpoint_restart_checkpoint_invalid')
    return True
