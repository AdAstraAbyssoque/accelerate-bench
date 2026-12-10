"""Expose full MPI HPL workflow I/O and a portable MPI/CBLAS build config."""
from pathlib import Path
import re
import shutil
import sys

def prepare(source):
    own=Path(__file__).parent
    shutil.copyfile(own/'workflow_io.h',source/'include/workflow_io.h')
    test=source/'testing/ptest/HPL_pdtest.c'
    value=test.read_text()
    if '#include "workflow_io.h"' not in value:
        marker='HPL_pdmatgen( GRID, N, N+1, NB, mat.A, mat.ld, HPL_ISEED );'
        assert value.count(marker)==2
        value=value.replace('#include "hpl.h"','#include "hpl.h"\n#include "workflow_io.h"')
        value=value.replace(marker,'if (!workflow_load(GRID,N,NB,mat.A,mat.ld)) '+marker)
        marker='HPL_pdgesv( GRID, ALGO, &mat );'
        assert value.count(marker)==1
        value=value.replace(marker,marker+'\n   workflow_export(GRID,N,NB,mat.X);')
        test.write_text(value)
    make=(source/'setup/Make.Linux_PII_CBLAS').read_text()
    settings={'ARCH':'Linux_AccelBench','TOPdir':'$(CURDIR)','MPdir':'','MPinc':'','MPlib':'',
              'LAdir':'','LAinc':'','LAlib':'-lblas -lm','CC':'mpicc','LINKER':'mpicc','RANLIB':'ranlib'}
    for key,value in settings.items():
        make,count=re.subn(r'^'+key+r'\s*=.*$',key+' = '+value,make,flags=re.M)
        assert count==1,(key,count)
    (source/'Make.Linux_AccelBench').write_text(make)

if __name__=='__main__':prepare(Path(sys.argv[1]))
