#include <stdio.h>
#include <stdlib.h>

#include "ior.h"

int rank = 0;
int numTasks = 1;
int rankOffset = 0;
int verbose = 0;
FILE *out_logfile;

void SeedRandGen(MPI_Comm ignored) { (void)ignored; }

int MPI_Abort(MPI_Comm ignored, int code) {
    (void)ignored;
    exit(code == 0 ? 1 : code);
}
