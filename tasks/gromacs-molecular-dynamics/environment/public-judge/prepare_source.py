"""Documented compatibility changes to the complete GROMACS 2020.4 tree."""
from pathlib import Path
import sys


def prepare(root):
    for link in root.rglob('*'):
        if link.is_symlink():
            target=link.resolve()
            if not target.is_relative_to(root.resolve()) or not target.is_file():raise ValueError('Unsafe upstream symlink')
            contents=target.read_bytes();link.unlink();link.write_bytes(contents)
    for relative in ('src/gromacs/modularsimulator/modularsimulator.h','src/gromacs/awh/biasparams.cpp'):
        header=root/relative
        text=header.read_text()
        if '#include <limits>' not in text:
            text='#include <limits>\n'+text
            header.write_text(text)
    decision=root/'src/gromacs/taskassignment/decidegpuusage.cpp'
    text=decision.read_text()
    old='if (!EEL_PME(inputrec.coulombtype))'
    new='if (!EEL_PME(inputrec.coulombtype) && inputrec.vdwtype != evdwPME)'
    if old in text:decision.write_text(text.replace(old,new,1))
    elif new not in text:raise ValueError('Unexpected PME mode selector')
    kernel=root/'src/gromacs/nbnxm/kernels_reference/kernel_ref_inner.h'
    text=kernel.read_text()
    old='dx * dx + dy * dy + dz * dz'
    new='std::fma(dz, dz, std::fma(dx, dx, dy * dy))'
    if old in text:
        text=text.replace(old,new)
        kernel.write_text(text)
    elif new not in text:
        raise ValueError('Unexpected upstream kernel: expected fused distance arithmetic')


if __name__=='__main__':prepare(Path(sys.argv[1]))
