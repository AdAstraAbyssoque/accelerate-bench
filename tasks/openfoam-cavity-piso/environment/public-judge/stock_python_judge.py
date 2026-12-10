"""Process-isolation helpers shared by public native evaluators."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


class Rejected(RuntimeError):
    pass


def uid_pids(uid: int) -> set[int]:
    result = set()
    own_cgroup = Path("/proc/self/cgroup").read_text()
    for directory in Path("/proc").glob("[0-9]*"):
        try:
            if (directory / "cgroup").read_text() != own_cgroup:
                continue
            fields = next(
                line
                for line in (directory / "status").read_text().splitlines()
                if line.startswith("Uid:")
            ).split()[1:]
            if str(uid) in fields:
                result.add(int(directory.name))
        except (OSError, StopIteration):
            pass
    return result


def protect_shared_scratch() -> None:
    if not (Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()):
        raise Rejected("judge_container_required")
    for name in ("/app", "/logs", "/workspace", "/home"):
        try:
            descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            continue
        try:
            try:
                os.fchown(descriptor, 0, 0)
                os.fchmod(descriptor, 0o700)
            except OSError as error:
                if error.errno != errno.EROFS or not os.fstatvfs(descriptor).f_flag & os.ST_RDONLY:
                    raise
        finally:
            os.close(descriptor)
    for name in ("/tmp", "/var/tmp", "/run/lock"):
        path = Path(name)
        if path.exists():
            mode = path.stat().st_mode & 0o7777
            if mode & 0o022:
                try:
                    path.chmod(mode & ~0o022)
                except OSError as exc:
                    # A read-only mount already prevents candidate writes.
                    # Other permission errors must remain visible.
                    if exc.errno != errno.EROFS or not os.statvfs(path).f_flag & os.ST_RDONLY:
                        raise


def cleanup_shared_ipc(uid: int) -> None:
    for name in ("/dev/shm", "/dev/mqueue"):
        root = Path(name)
        if not root.exists():
            continue
        for path in root.iterdir():
            if path.lstat().st_uid != uid:
                continue
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    objects = {}
    for kind, identifier in (("shm", "shmid"), ("sem", "semid"), ("msg", "msqid")):
        path = Path("/proc/sysvipc") / kind
        if not path.exists():
            continue
        lines = path.read_text().splitlines()
        if not lines:
            continue
        header = lines[0].split()
        rows = [dict(zip(header, line.split())) for line in lines[1:]]
        identifiers = [int(row[identifier]) for row in rows if int(row["cuid"]) == uid]
        if identifiers:
            objects[kind] = identifiers
    if not objects:
        return
    cleanup = (
        "import ctypes,json,sys\n"
        "libc=ctypes.CDLL(None,use_errno=True)\n"
        "for kind,ids in json.loads(sys.argv[1]).items():\n"
        "  for ident in ids:\n"
        "    code=libc.semctl(ident,0,0) if kind=='sem' else getattr(libc,kind+'ctl')(ident,0,None)\n"
        "    if code != 0 and ctypes.get_errno() not in (22,43): raise SystemExit(1)\n"
    )
    completed = subprocess.run(
        [
            "setpriv",
            "--reuid",
            str(uid),
            "--regid",
            str(uid),
            "--clear-groups",
            "--no-new-privs",
            "--bounding-set=-all",
            sys.executable,
            "-I",
            "-c",
            cleanup,
            json.dumps(objects),
        ],
        capture_output=True,
        timeout=5,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
    )
    if completed.returncode:
        raise Rejected("shared_ipc_cleanup_failed")
