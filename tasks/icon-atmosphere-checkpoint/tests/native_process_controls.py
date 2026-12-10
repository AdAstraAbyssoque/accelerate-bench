"""Focused controls for exited-child reaping and live-background rejection."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile

from stock_native_process import NativeProcess
from stock_python_judge import uid_pids
from stock_quest_judge import permissions
from application_judge import (
    make_internal_symlinks_writable,
    openmpi_clean_shutdown_exit,
)


MPI_WINDOW = r"""
#include <mpi.h>
int main(int argc, char **argv) {
    int value = 0;
    MPI_Win window;
    if (MPI_Init(&argc, &argv) != MPI_SUCCESS) return 10;
    if (MPI_Win_create(&value, sizeof(value), sizeof(value), MPI_INFO_NULL,
                       MPI_COMM_WORLD, &window) != MPI_SUCCESS) return 11;
    if (MPI_Win_fence(0, window) != MPI_SUCCESS) return 12;
    if (MPI_Win_free(&window) != MPI_SUCCESS) return 13;
    return MPI_Finalize() == MPI_SUCCESS ? 0 : 14;
}
"""

OPENMPI_CLEAN_EXIT = '''
mo_atmo_model:destruct_atmo_model: clean-up finished
--------------------------------------------------------------------------
mpirun has exited due to process rank 1 with PID 0 on
node test exiting improperly. There are three reasons this could occur:
1. this process did not call "init" before exiting
2. this process called "init", but exited without calling "finalize".
3. this process called "MPI_Abort" or "orte_abort"
This may have caused other processes in the application to be
terminated by signals sent by mpirun (as reported here).
You can avoid this message by specifying -quiet on the mpirun command line.
--------------------------------------------------------------------------
'''


def main(output: Path) -> None:
    openmpi_clean_exit_accepted = openmpi_clean_shutdown_exit(
        ["mpirun", "-n", "2", "./icon"], 1, OPENMPI_CLEAN_EXIT
    )
    openmpi_missing_cleanup_rejected = not openmpi_clean_shutdown_exit(
        ["mpirun", "-n", "2", "./icon"],
        1,
        OPENMPI_CLEAN_EXIT.replace(
            "mo_atmo_model:destruct_atmo_model: clean-up finished", ""
        ),
    )
    openmpi_wrong_code_rejected = not openmpi_clean_shutdown_exit(
        ["mpirun", "-n", "2", "./icon"], 2, OPENMPI_CLEAN_EXIT
    )
    openmpi_non_mpi_rejected = not openmpi_clean_shutdown_exit(
        ["./icon"], 1, OPENMPI_CLEAN_EXIT
    )
    openmpi_fatal_tail_rejected = not openmpi_clean_shutdown_exit(
        ["mpirun", "-n", "2", "./icon"],
        1,
        OPENMPI_CLEAN_EXIT + "Segmentation fault (core dumped)\n",
    )
    with tempfile.TemporaryDirectory(prefix="icon-native-process-") as temporary:
        root = Path(temporary)
        root.chmod(0o711)
        work = root / "work"
        work.mkdir()
        uid = 700000 + os.getpid()

        def prepare(cwd: Path) -> None:
            os.chown(cwd, uid, uid)
            cwd.chmod(0o700)

        runner = NativeProcess(prepare, uid=uid)
        environment = {"PATH": "/usr/local/bin:/usr/bin:/bin"}
        mpi_source = work / "mpi-window.c"
        mpi_source.write_text(MPI_WINDOW)
        runner.run(
            ["mpicc", str(mpi_source), "-o", "mpi-window"],
            cwd=work,
            env=environment,
            timeout=120,
            capture_output=True,
        )
        mpi_environment = {
            **environment,
            "HOME": str(work),
            "TMPDIR": str(work),
            "OMPI_MCA_btl_vader_single_copy_mechanism": "none",
            "OMPI_MCA_osc": "pt2pt",
        }
        runner.run(
            ["mpirun", "--bind-to", "none", "--oversubscribe", "-n", "2", "./mpi-window"],
            cwd=work,
            env=mpi_environment,
            timeout=30,
            capture_output=True,
        )
        mpi_window_passed = not uid_pids(uid)
        exited = "import os\nif os.fork() == 0: os._exit(0)\nos._exit(0)\n"
        runner.run(
            ["python3", "-c", exited],
            cwd=work,
            env=environment,
            timeout=5,
            capture_output=True,
        )
        exited_reaped = not uid_pids(uid)

        live = "import os,time\nif os.fork() == 0: time.sleep(30)\nos._exit(0)\n"
        try:
            runner.run(
                ["python3", "-c", live],
                cwd=work,
                env=environment,
                timeout=5,
                capture_output=True,
            )
        except (ValueError, runner.TimeoutExpired):
            live_rejected = True
        else:
            live_rejected = False
        live_drained = not uid_pids(uid)
        checkpoint = root / "checkpoint"
        checkpoint.mkdir()
        (checkpoint / "restart_ATMO_20080901T001500Z.nc").write_bytes(b"checkpoint")
        (checkpoint / "restart_ATMO_DOM01.nc").symlink_to(
            "restart_ATMO_20080901T001500Z.nc"
        )
        recovery = root / "recovery"
        shutil.copytree(checkpoint, recovery, symlinks=True)
        permissions(recovery, uid, True)
        make_internal_symlinks_writable(recovery, uid)
        selector = recovery / "restart_ATMO_DOM01.nc"
        checkpoint_selector_preserved = (
            selector.is_symlink()
            and selector.lstat().st_uid == uid
            and os.readlink(selector) == "restart_ATMO_20080901T001500Z.nc"
            and selector.read_bytes() == b"checkpoint"
        )
    result = {
        "schema": "accelbench.icon-native-process-controls.v1",
        "passed": (
            mpi_window_passed
            and exited_reaped
            and live_rejected
            and live_drained
            and checkpoint_selector_preserved
            and openmpi_clean_exit_accepted
            and openmpi_missing_cleanup_rejected
            and openmpi_wrong_code_rejected
            and openmpi_non_mpi_rejected
            and openmpi_fatal_tail_rejected
        ),
        "mpi_osc_backend": "pt2pt",
        "mpi_window_control_passed": mpi_window_passed,
        "checkpoint_selector_symlink_preserved": checkpoint_selector_preserved,
        "exited_adopted_child_reaped": exited_reaped,
        "live_background_child_rejected": live_rejected,
        "live_background_child_drained": live_drained,
        "openmpi_clean_exit_accepted": openmpi_clean_exit_accepted,
        "openmpi_missing_cleanup_rejected": openmpi_missing_cleanup_rejected,
        "openmpi_wrong_code_rejected": openmpi_wrong_code_rejected,
        "openmpi_non_mpi_rejected": openmpi_non_mpi_rejected,
        "openmpi_fatal_tail_rejected": openmpi_fatal_tail_rejected,
        "identity_hash_used": False,
    }
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    import sys

    main(Path(sys.argv[1]))
