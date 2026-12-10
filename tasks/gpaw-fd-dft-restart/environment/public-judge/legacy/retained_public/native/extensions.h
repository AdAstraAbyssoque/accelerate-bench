/* Host-owned standalone build shim for GPAW c/bmgs/fd.c.
 *
 * The upstream file includes c/extensions.h for the full Python extension
 * build, but does not use declarations from it.  The benchmark locks this
 * empty shim so the exact upstream kernel can be compiled without Python,
 * NumPy, MPI, PAW setup files, or a GPAW installation.
 */
#ifndef ACCELBENCH_GPAW_EXTENSIONS_SHIM_H
#define ACCELBENCH_GPAW_EXTENSIONS_SHIM_H
#endif
