"""Generate bounded judge-owned Harris magnetic-reconnection input decks."""
from pathlib import Path
import re
import secrets


def recipes(private):
    rows = [
        dict(nx=24, ny=24, nppc=8, steps=16, interval=8, mass_ratio=25.0, seed=17291),
        dict(nx=32, ny=24, nppc=10, steps=24, interval=8, mass_ratio=16.0, seed=89103),
    ]
    if private:
        rows += [
            dict(nx=28, ny=32, nppc=12, steps=24, interval=8,
                 mass_ratio=12.0 + secrets.randbelow(1200) / 100.0,
                 seed=1 + secrets.randbelow(2**31)),
            dict(nx=36, ny=28, nppc=10, steps=32, interval=8,
                 mass_ratio=20.0 + secrets.randbelow(1800) / 100.0,
                 seed=1 + secrets.randbelow(2**31)),
        ]
    return rows


def create(template: Path, target: Path, recipe):
    text = template.read_text()
    replacements = {
        r'double nx\s*=\s*\d+;': f'double nx        = {recipe["nx"]};',
        r'double ny\s*=\s*\d+;': f'double ny        = {recipe["ny"]};',
        r'double nz\s*=\s*\d+;': 'double nz        = 1;',
        r'double nppc\s*=\s*\d+;': f'double nppc      = {recipe["nppc"]};',
        r'num_step\s*=\s*[^;]+;': f'num_step             = {recipe["steps"]};',
        r'status_interval\s*=\s*[^;]+;': f'status_interval      = {recipe["interval"]};',
    }
    for pattern, value in replacements.items():
        text, count = re.subn(pattern, value, text, count=1)
        if count != 1:
            raise ValueError('harris_template_contract_mismatch')
    # Exercise every primary diagnostic at the same bounded cadence.
    for name in ('energies', 'fields', 'ehydro', 'ihydro', 'eparticle', 'iparticle', 'restart'):
        pattern = rf'global->{name}_interval\s*=\s*[^;]+;'
        text, count = re.subn(pattern, f'global->{name}_interval = status_interval;', text, count=1)
        if count != 1:
            raise ValueError('harris_diagnostics_contract_mismatch')
    target.write_text(text)
    target.chmod(0o444)
    return {'grid': [recipe['nx'], recipe['ny'], 1], 'steps': recipe['steps'],
            'interval': recipe['interval'], 'macro_particles': recipe['nx'] * recipe['ny'] * recipe['nppc']}
