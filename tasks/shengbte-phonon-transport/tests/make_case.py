"""Complete upstream crystal inputs; uniform cubic-force scaling preserves symmetry."""
import re
import shutil
from pathlib import Path

INPUTS = ('CONTROL', 'espresso.ifc2', 'FORCE_CONSTANTS_2ND', 'FORCE_CONSTANTS_3RD')


def create(destination, data_root, recipe):
    destination.mkdir()
    origin = data_root / recipe['example']
    for name in INPUTS:
        if (origin / name).is_file():
            shutil.copyfile(origin / name, destination / name)
    control = destination / 'CONTROL'
    text = control.read_text()
    n = recipe['grid']
    text = re.sub(r'ngrid\(:\)\s*=\s*\d+\s+\d+\s+\d+', f'ngrid(:)={n} {n} {n}', text, flags=re.I)
    low, high = recipe['temperatures']
    text = re.sub(r'(?m)^\s*T\s*=.*$', f'        T_min={low}, T_max={high}, T_step={high-low}\n        maxiter=1000, eps=1e-5, nticks=100', text)
    # New fixed workflow is complete bulk BTE. The optional upstream nanowire
    # fixed-point solve did not converge in the documented feasibility probe.
    text = re.sub(r'nanowires\s*=\s*\.true\.', 'nanowires=.false.', text, flags=re.I)
    control.write_text(text)
    force = destination / 'FORCE_CONSTANTS_3RD'
    lines = force.read_text().splitlines()
    count = 0
    for i, line in enumerate(lines):
        tokens = line.split()
        if len(tokens) == 4 and all(t in ('1', '2', '3') for t in tokens[:3]):
            value = float(tokens[3].replace('D', 'E')) * recipe['fc3_scale']
            lines[i] = ' '.join(tokens[:3]) + f' {value:.16E}'
            count += 1
    if count != 27 * int(lines[0]):
        raise ValueError('force_constant_tensor_inventory')
    force.write_text('\n'.join(lines) + '\n')
    return dict(fc3_components=count, grid_points=n**3, temperatures=[low, high])
