"""Expose full distributed partition history without changing Louvain logic."""
from pathlib import Path
import shutil
import sys

def prepare(source):
    shutil.copyfile(Path(__file__).with_name('workflow_io.hpp'), source/'workflow_io.hpp')
    path = source/'dspl.hpp'
    value = path.read_text()
    if 'MINIVITE_WORKFLOW_EXPORT' not in value:
        marker = '#include "utils.hpp"'
        assert value.count(marker) == 1
        value = value.replace(marker, marker + '\n#ifdef MINIVITE_WORKFLOW_EXPORT\n#include "workflow_io.hpp"\n#endif')
        marker = '    // exit criteria'
        assert value.count(marker) == 1
        value = value.replace(marker, '#ifdef MINIVITE_WORKFLOW_EXPORT\n    workflow_partition(dg, currComm, targetComm, numIters);\n#endif\n\n' + marker)
        path.write_text(value)
    make = source/'Makefile'
    value = make.read_text().replace('CXX = CC', 'CXX = mpicxx')
    if '-DMINIVITE_WORKFLOW_EXPORT' not in value:
        value = value.replace('OPTFLAGS = ', 'OPTFLAGS = -DMINIVITE_WORKFLOW_EXPORT ')
    make.write_text(value)

if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
