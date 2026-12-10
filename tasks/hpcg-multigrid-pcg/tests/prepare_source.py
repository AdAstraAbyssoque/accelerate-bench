"""Add a full sparse-solve workflow entrypoint to the complete HPCG release."""
from pathlib import Path
import shutil
import sys


def prepare(source):
    shutil.copyfile(Path(__file__).with_name('application_main.cpp'), source / 'src/application_main.cpp')
    makefile = source / 'Makefile.ext'
    original = makefile.read_text()
    marker = '# Complete application solve workflow'
    if marker not in original:
        makefile.write_text(original + '''
# Complete application solve workflow
all: bin/hpcg-solve

bin/hpcg-solve: src/application_main.o $(HPCG_DEPS)
\t$(LINKER) $(LINKFLAGS) src/application_main.o $(HPCG_DEPS) $(HPCG_LIBS) -o bin/hpcg-solve

src/application_main.o: HPCG_SRC_PATH/src/application_main.cpp $(PRIMARY_HEADERS)
\t$(CXX) -c $(CXXFLAGS) -IHPCG_SRC_PATH/src $< -o $@
''')


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
