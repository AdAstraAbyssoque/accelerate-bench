"""Trusted current-case physical inputs and bounded checkpoint transfer."""
from pathlib import Path
import os
import shutil
import stat

PSEUDOS={'Si':'PHonon/FD/example/Si_example/Si.vbc.UPF','C':'pseudo/C.UPF'}
INPUTS=('input.in','density.in','dos.in')

def copy_checkpoint(source,destination):
    if not stat.S_ISDIR(source.lstat().st_mode):raise ValueError('checkpoint_directory_required')
    destination.mkdir();count=total=0
    for current,dirs,files in os.walk(source,followlinks=False):
        relative=Path(current).relative_to(source)
        for name in dirs:
            p=Path(current)/name
            if not stat.S_ISDIR(p.lstat().st_mode):raise ValueError('checkpoint_nonregular_directory')
            (destination/relative/name).mkdir()
        for name in files:
            p=Path(current)/name;info=p.lstat();count+=1;total+=info.st_size
            if not stat.S_ISREG(info.st_mode) or count>512 or total>256*1024**2 or info.st_size>64*1024**2:raise ValueError('checkpoint_nonregular_or_limits')
            shutil.copyfile(p,destination/relative/name)
    if not (destination/'data-file-schema.xml').is_file() or not (destination/'charge-density.dat').is_file():raise ValueError('checkpoint_incomplete')

def create(cwd,reference,recipe,stage,checkpoint=None):
    cwd.mkdir();(cwd/'pseudo').mkdir();(cwd/'state').mkdir()
    element=recipe['element'];shutil.copyfile(reference/PSEUDOS[element],cwd/'pseudo'/f'{element}.UPF')
    if checkpoint:copy_checkpoint(checkpoint,cwd/'state/sample.save')
    grid=2 if stage in {'scf','recovery'} else 4
    calculation='nscf' if stage=='nscf' else 'scf'
    lattice=(5.43 if element=='Si' else 3.57)*recipe['scale']/0.529177210903
    cutoff=recipe.get('cutoff',20 if element=='Si' else 40)
    displacement=recipe.get('displacement',0.)
    restart=stage=='recovery'
    input_text=f'''&control
 calculation='{calculation}', restart_mode='from_scratch', prefix='sample',
 outdir='./state', pseudo_dir='./pseudo', verbosity='high',
 tprnfor=.true., tstress=.true., disk_io='low',
/
&system
 ibrav=2, celldm(1)={lattice:.12f}, nat=2, ntyp=1,
 ecutwfc={cutoff}, ecutrho={4*cutoff}, nbnd=8,
 nosym=.true., noinv=.true., occupations='fixed',
/
&electrons
 conv_thr=1.d-10, mixing_beta=0.4, electron_maxstep=200,
 diagonalization='david', startingpot='{'file' if checkpoint else 'atomic'}',
 startingwfc='{'file' if restart else 'atomic'}',
/
ATOMIC_SPECIES
 {element} {28.0855 if element=='Si' else 12.0107} {element}.UPF
ATOMIC_POSITIONS crystal
 {element} 0.0 0.0 0.0
 {element} {0.25+displacement:.12f} 0.25 0.25
K_POINTS automatic
 {grid} {grid} {grid} 0 0 0
'''
    (cwd/'input.in').write_text(input_text)
    (cwd/'density.in').write_text("&inputpp\n prefix='sample', outdir='./state', filplot='rho.dat', plot_num=0,\n/\n&plot\n nfile=1, filepp(1)='rho.dat', weight(1)=1.0, iflag=3, output_format=6, fileout='density.cube',\n/\n")
    (cwd/'dos.in').write_text("&dos\n prefix='sample', outdir='./state', fildos='dos.dat', Emin=-40.0, Emax=60.0, DeltaE=0.05, degauss=0.01, ngauss=0,\n/\n")
    return cwd/'state/sample.save'
