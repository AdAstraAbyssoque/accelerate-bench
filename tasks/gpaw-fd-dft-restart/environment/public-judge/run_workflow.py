"""Full finite-difference PAW SCF and two force-driven geometry steps."""
import json
from pathlib import Path
import sys

import numpy as np
from ase import Atoms
from ase.optimize import BFGS
from gpaw import GPAW, FermiDirac


def snapshot(atoms, calculator, name):
    energy = atoms.get_potential_energy()
    forces = atoms.get_forces()
    density = calculator.get_all_electron_density(gridrefinement=2)
    eigenvalues = np.array([calculator.get_eigenvalues(kpt=k)
                           for k in range(len(calculator.get_ibz_k_points()))])
    occupations = np.array([calculator.get_occupation_numbers(kpt=k)
                           for k in range(len(eigenvalues))])
    values = dict(positions=atoms.positions, numbers=atoms.numbers,
                  cell=atoms.cell.array, pbc=atoms.pbc, energy=energy,
                  forces=forces, density=density, eigenvalues=eigenvalues,
                  occupations=occupations, fermi=calculator.get_fermi_level(),
                  kpoints=calculator.get_ibz_k_points(),
                  kweights=calculator.get_k_point_weights())
    np.savez(name + '.npz', **values)
    return dict(energy=float(energy), density_shape=list(density.shape),
                density_integral=float(density.sum() * atoms.get_volume() / density.size),
                scf_iterations=calculator.get_number_of_iterations())


def run(recipe_path):
    recipe = json.loads(Path(recipe_path).read_text())
    atoms = Atoms(numbers=recipe['numbers'], positions=recipe['positions'],
                  cell=recipe['cell'], pbc=recipe['pbc'])
    calculator = GPAW(mode='fd', h=recipe['h'], xc='PBE', symmetry='off',
                      kpts=recipe['kpts'], occupations=FermiDirac(.05),
                      convergence={'energy': 1e-7, 'density': 1e-6,
                                   'eigenstates': 1e-8},
                      maxiter=200, txt='scf.txt')
    atoms.calc = calculator
    frames = [snapshot(atoms, calculator, 'initial')]
    optimizer = BFGS(atoms, logfile='geometry.txt', trajectory='geometry.traj')
    optimizer.run(fmax=0., steps=1)
    frames.append(snapshot(atoms, calculator, 'geometry-step1'))
    # This provisioned ASE version treats steps as the total step limit.
    optimizer.run(fmax=0., steps=2)
    if optimizer.nsteps != 2:
        raise ValueError('two_geometry_steps_required')
    frames.append(snapshot(atoms, calculator, 'geometry'))
    calculator.write('state.gpw', mode='all')
    Path('workflow.json').write_text(json.dumps({'frames': frames}) + '\n')


if __name__ == '__main__':
    run(sys.argv[1])
