#ifndef ACCELBENCH_MPI_STUB_H
#define ACCELBENCH_MPI_STUB_H

#include <stddef.h>

typedef int MPI_Comm;
typedef int MPI_Datatype;
typedef int MPI_File;
typedef int MPI_Group;
typedef int MPI_Info;
typedef int MPI_Op;
typedef long MPI_Aint;
typedef struct { int unused; } MPI_Status;

#define MPI_COMM_WORLD 0
#define MPI_COMM_NULL 0
#define MPI_FILE_NULL 0
#define MPI_INFO_NULL 0
#define MPI_SUCCESS 0
#define MPI_MAX_ERROR_STRING 256
#define MPI_ERRORS_RETURN 0
#define MPI_INT 0
#define MPI_UNSIGNED 0
#define MPI_LONG_LONG_INT 0
#define MPI_DOUBLE 0
#define MPI_BYTE 0
#define MPI_CHAR 0
#define MPI_SUM 0
#define MPI_MIN 0
#define MPI_MAX 0

int MPI_Abort();
int MPI_Allreduce();
int MPI_Barrier();
int MPI_Bcast();
int MPI_Comm_create();
int MPI_Comm_free();
int MPI_Comm_group();
int MPI_Comm_rank();
int MPI_Errhandler_set();
int MPI_Error_string();
int MPI_Finalize();
int MPI_Gather();
int MPI_Group_free();
int MPI_Group_range_incl();
int MPI_Init();
int MPI_Reduce();

#endif
