#pragma once
#include <cstdint>
#include <cstring>
using MPI_Comm = int;
using MPI_Datatype = int;
using MPI_Aint = long long;
using MPI_Offset = long long;
using MPI_File = int;
using MPI_Info = int;
using MPI_Request = int;
using MPI_Win = int;
struct MPI_Status { int value; };
static constexpr MPI_Comm MPI_COMM_WORLD = 0;
static constexpr int MPI_SUCCESS = 0;
static constexpr int MPI_PROC_NULL = -1;
static constexpr int MPI_REQUEST_NULL = 0;
static constexpr int MPI_INFO_NULL = 0;
static constexpr int MPI_MODE_RDONLY = 1;
static constexpr int MPI_MODE_NOCHECK = 2;
static constexpr int MPI_INT = 1;
static constexpr int MPI_LONG = 2;
static constexpr int MPI_FLOAT = 3;
static constexpr int MPI_DOUBLE = 4;
static constexpr int MPI_INT32_T = 5;
static constexpr int MPI_INT64_T = 6;
static constexpr int MPI_BYTE = 7;
static constexpr int MPI_SUM = 8;
static constexpr int MPI_MAX = 9;
static constexpr int MPI_REPLACE = 10;
static constexpr int MPI_WIN_BASE = 11;
static MPI_Status mpi_status_storage{};
#define MPI_STATUS_IGNORE (&mpi_status_storage)
#define MPI_STATUSES_IGNORE (&mpi_status_storage)
inline int MPI_Comm_size(MPI_Comm, int *value) { *value = 1; return 0; }
inline int MPI_Comm_rank(MPI_Comm, int *value) { *value = 0; return 0; }
inline double MPI_Wtime() { return 0.0; }
inline int MPI_Abort(...) { return 0; }
inline int MPI_Accumulate(...) { return 0; }
inline int MPI_Allreduce(...) { return 0; }
inline int MPI_Alltoall(...) { return 0; }
inline int MPI_Alltoallv(...) { return 0; }
inline int MPI_Barrier(...) { return 0; }
inline int MPI_Bcast(...) { return 0; }
inline int MPI_Exscan(...) { return 0; }
inline int MPI_File_close(...) { return 0; }
inline int MPI_File_open(...) { return 0; }
inline int MPI_File_read_all(...) { return 0; }
inline int MPI_File_read_at(...) { return 0; }
inline int MPI_Get_address(...) { return 0; }
inline int MPI_Ialltoall(...) { return 0; }
inline int MPI_Info_create(...) { return 0; }
inline int MPI_Info_free(...) { return 0; }
inline int MPI_Info_set(...) { return 0; }
inline int MPI_Irecv(...) { return 0; }
inline int MPI_Isend(...) { return 0; }
inline int MPI_Put(...) { return 0; }
inline int MPI_Reduce(...) { return 0; }
inline int MPI_Sendrecv(...) { return 0; }
inline int MPI_Test(...) { return 0; }
inline int MPI_Testany(...) { return 0; }
inline int MPI_Type_commit(...) { return 0; }
inline int MPI_Type_create_struct(...) { return 0; }
inline int MPI_Type_free(...) { return 0; }
inline int MPI_Wait(...) { return 0; }
inline int MPI_Waitall(...) { return 0; }
inline int MPI_Win_allocate(...) { return 0; }
inline int MPI_Win_flush_all(...) { return 0; }
inline int MPI_Win_free(...) { return 0; }
inline int MPI_Win_get_attr(...) { return 0; }
inline int MPI_Win_lock_all(...) { return 0; }
inline int MPI_Win_unlock_all(...) { return 0; }
