# Fluidity local runtime

The main container uses the same single-host MPI transport defaults as the
public and private judges. No SSH service is required. Solver processes use
one OpenMP thread, as stated in the task.

Use `fluidity-mpi 1 COMMAND [ARG ...]` for Gmsh and checkpoint cases, and
`fluidity-mpi 2 COMMAND [ARG ...]` for mesh redistribution and heat solves.
For example, from a disposable copy of the checkpoint case inputs:

```sh
fluidity-mpi 1 gmsh -2 -bin square.geo -o square.msh
fluidity-mpi 1 ./fluidity -v2 -l lagrangian_detectors.flml
fluidity-mpi 1 ./fluidity -v2 -l lagrangian_detectors_1_checkpoint.flml
```

Copy your compiled binary into that case directory as `./fluidity` first.
The helper sets the judge's MPI/OpenMP defaults and preserves the command's
exit status. Direct Gmsh and MPI programs also inherit these defaults from
the image; using the helper makes the rank count explicit.

The local helper does not run correctness checks or reproduce private inputs.
Use the official `python3 /app/submit_public.py` command for public feedback.
A local run is not a benchmark score. Clean compiled files and generated
symlinks from the submitted source as required by the task instructions.

The public judge retains a read-only root with private writable scratch;
this helper does not change privileges, network isolation, or filesystem guards.
