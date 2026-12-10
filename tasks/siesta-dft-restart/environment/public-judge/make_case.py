"""Trusted physical inputs; only the current case enters candidate scratch."""
from pathlib import Path
import shutil

INPUTS=('input.fdf','H.psf','O.psf','Si.psf')

def create(cwd,reference,recipe,restart=None):
    cwd.mkdir()
    kind=recipe['kind'];scale=recipe['scale'];cutoff=recipe.get('cutoff',60)
    if kind=='water':
        species='1 8 O\n2 1 H';atoms=3;cell='8 0 0\n0 8 0\n0 0 8'
        coordinates=f'3.0 3.0 3.0 1\n{3+.757*scale:.10f} {3+.586*scale:.10f} 3.0 2\n{3-.757*scale:.10f} {3+.586*scale:.10f} 3.0 2'
        kpoints='1 0 0 0.0\n0 1 0 0.0\n0 0 1 0.0';pseudos=['O','H'];basis='DZP'
    else:
        a=5.43*scale;species='1 14 Si';atoms=2
        cell=f'0 {a/2:.10f} {a/2:.10f}\n{a/2:.10f} 0 {a/2:.10f}\n{a/2:.10f} {a/2:.10f} 0'
        coordinates=f'0.0 0.0 0.0 1\n{a/4+recipe.get("displacement",0):.10f} {a/4:.10f} {a/4:.10f} 1'
        kpoints='2 0 0 0.0\n0 2 0 0.0\n0 0 2 0.0';pseudos=['Si'];basis='DZP'
    for element in pseudos:shutil.copyfile(reference/'Tests/Pseudos'/f'{element}.psf',cwd/f'{element}.psf')
    fdf=f'''SystemName AccelBench complete Siesta DFT
SystemLabel result
NumberOfAtoms {atoms}
NumberOfSpecies {len(pseudos)}
LatticeConstant 1.0 Ang
%block LatticeVectors
{cell}
%endblock LatticeVectors
%block ChemicalSpeciesLabel
{species}
%endblock ChemicalSpeciesLabel
AtomicCoordinatesFormat Ang
%block AtomicCoordinatesAndAtomicSpecies
{coordinates}
%endblock AtomicCoordinatesAndAtomicSpecies
%block kgrid_Monkhorst_Pack
{kpoints}
%endblock kgrid_Monkhorst_Pack
PAO.BasisSize {basis}
MeshCutoff {cutoff} Ry
XC.functional LDA
XC.authors CA
MaxSCFIterations 250
DM.Tolerance 1.d-6
DM.MixingWeight 0.1
DM.NumberPulay 5
ElectronicTemperature 300 K
SolutionMethod diagon
MD.TypeOfRun CG
MD.NumCGsteps 0
DM.UseSaveDM {'true' if restart else 'false'}
WriteForces true
WriteEigenvalues true
SaveRho true
SaveDeltaRho true
SaveElectrostaticPotential true
SaveTotalPotential true
WriteMullikenPop 1
'''
    (cwd/'input.fdf').write_text(fdf)
    if restart:shutil.copyfile(restart,cwd/'result.DM')
    return atoms
