#ifndef ACCELBENCH_DATALIFE_UNIX_IO_H
#define ACCELBENCH_DATALIFE_UNIX_IO_H

// Minimal trusted compatibility shim for Histogram::printLog. The benchmark
// never calls printLog, but the upstream header references these symbols.
#include <fcntl.h>
#include <unistd.h>

using unixopen_t = int (*)(const char *, int, ...);
using unixclose_t = int (*)(int);
using unixwrite_t = ssize_t (*)(int, const void *, size_t);

inline unixopen_t unixopen = &::open;
inline unixclose_t unixclose = &::close;
inline unixwrite_t unixwrite = &::write;

#endif
