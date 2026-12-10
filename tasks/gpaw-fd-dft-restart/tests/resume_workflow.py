"""Fresh-process restart with a prescribed displacement and new SCF solution."""
import json
from pathlib import Path
import sys

import numpy as np
from ase.io.ulm import Reader
from gpaw import restart
from run_workflow import snapshot


if __name__ == '__main__':
    with Reader(sys.argv[1]) as reader:
        if 'values' not in reader.wave_functions:
            raise ValueError('complete_checkpoint_wavefunctions_required')
        waves = reader.wave_functions.values
        if waves.ndim != 6 or not np.isfinite(waves).all():
            raise ValueError('checkpoint_wavefunctions_invalid')
        if np.any(np.sum(np.abs(waves)**2, axis=(-3, -2, -1)) <= 0):
            raise ValueError('checkpoint_wavefunctions_empty')
    atoms, calculator = restart(sys.argv[1], txt='restart-scf.txt')
    atoms.positions[0] += [.013, -.007, .009]
    result = snapshot(atoms, calculator, 'continued')
    calculator.write('continued.gpw', mode='all')
    Path('continuation.json').write_text(json.dumps(result) + '\n')
