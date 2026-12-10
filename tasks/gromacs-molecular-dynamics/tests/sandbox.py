"""Filesystem and process isolation helpers for the evaluation containers."""
import errno
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


def uid_pids(uid: int) -> set[int]:
    result = set()
    own_cgroup = Path("/proc/self/cgroup").read_text()
    for directory in Path("/proc").glob("[0-9]*"):
        try:
            # A host-side smoke process can see other containers' nobody
            # processes. Cleanup must stay within its own runtime cgroup.
            if (directory / "cgroup").read_text() != own_cgroup:
                continue
            fields = next(line for line in (directory / "status").read_text().splitlines() if line.startswith("Uid:")).split()[1:]
            if str(uid) in fields:
                result.add(int(directory.name))
        except (OSError, StopIteration):
            pass
    return result


def protect_shared_scratch() -> None:
    """Only each invocation's private scratch may be candidate-writable.

    Call in the isolated judge container, never on the operator's host.
    Root-owned task and interpreter trees are already immutable to the child.
    """
    if not (Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()):
        raise ValueError("judge_container_required")
    # Harbor re-materializes participant artifacts with writable parents.
    # Freeze the entire intake/log boundary, including arbitrary extra files:
    # freezing only the imported module leaves a cross-invocation cache.
    for name in ("/app", "/logs", "/workspace", "/home"):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            continue
        try:
            try:
                os.fchown(fd, 0, 0)
                os.fchmod(fd, 0o700)
            except OSError as exc:
                if exc.errno != errno.EROFS or not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
                    raise
        finally:
            os.close(fd)
    for name in ("/tmp", "/var/tmp", "/run/lock",
                 "/opt/judge/repo/workspace"):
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
    # Preserve legitimate multiprocessing during one call, but remove its
    # persistent POSIX and System V objects before the next call can see them.
    for name in ("/dev/shm", "/dev/mqueue"):
        root = Path(name)
        if not root.exists():
            continue
        for path in root.iterdir():
            if path.lstat().st_uid == uid:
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
        ids = [int(row[identifier]) for row in rows if int(row["cuid"]) == uid]
        if ids:
            objects[kind] = ids
    if objects:
        cleanup = '''import ctypes,json,sys
libc=ctypes.CDLL(None,use_errno=True)
for kind,ids in json.loads(sys.argv[1]).items():
    for ident in ids:
        code = libc.semctl(ident,0,0) if kind=='sem' else getattr(libc,kind+'ctl')(ident,0,None)
        if code != 0 and ctypes.get_errno() not in (22,43): raise SystemExit(1)
'''
        result = subprocess.run(["setpriv", "--reuid", str(uid), "--regid", str(uid), "--clear-groups",
                                 "--no-new-privs", "--bounding-set=-all", sys.executable, "-I", "-c",
                                 cleanup, json.dumps(objects)], capture_output=True, timeout=5,
                                env={"PATH": "/usr/local/bin:/usr/bin:/bin"})
        if result.returncode:
            raise ValueError("shared_ipc_cleanup_failed")


def permissions(root, uid, writable):
    """No candidate process is alive while ownership is changed."""
    for current, directories, files in os.walk(root, followlinks=False):
        for path in [Path(current), *(Path(current) / name for name in directories + files)]:
            metadata = path.lstat()
            if stat.S_ISLNK(metadata.st_mode):
                if not path.resolve().is_relative_to(root.resolve()):
                    raise ValueError('native_build_failed')
                os.lchown(path, 0, 0)
                continue
            if not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)):
                raise ValueError('native_build_failed')
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fchown(fd, uid, uid)
                mode = 0o755 if stat.S_ISDIR(metadata.st_mode) or metadata.st_mode & 0o111 else 0o644
                os.fchmod(fd, mode if writable else mode & ~0o222)
            finally:
                os.close(fd)
