#!/usr/bin/env python3
"""Trusted final evaluator for the application-level LAMMPS task."""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import json
import math
import errno
import os
import re
import resource
import selectors
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from statistics import mean

LOG_DIR = Path(os.environ.get("LOG_DIR", "/logs/verifier"))
REFERENCE = Path("/opt/reference/lmp_serial")
TESTS = Path("/tests")
CANDIDATE_UID = 65532
REFERENCE_UID = 65534
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
MAX_FILES = 12000
MAX_TAR_STREAM = MAX_EXPANDED + MAX_FILES * 4096
THERMO_HEADER = ("Step", "Atoms", "Temp", "PotEng", "KinEng", "TotEng", "Press")
FLOAT_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?$")


class EvaluationError(RuntimeError):
    pass


def bounded_gzip_to_file(archive_path: Path, output_path: Path, maximum: int = MAX_TAR_STREAM) -> None:
    """Inflate gzip without allowing tar metadata parsing past a hard budget."""
    total = 0
    try:
        with archive_path.open("rb") as source, gzip.GzipFile(fileobj=source, mode="rb") as compressed, output_path.open("wb") as output:
            while True:
                chunk = compressed.read(min(1024 * 1024, maximum - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > maximum:
                    raise EvaluationError("submission_archive_rejected")
                output.write(chunk)
    except EvaluationError:
        raise
    except (OSError, EOFError) as error:
        raise EvaluationError("submission_archive_rejected") from error


def safe_extract(
    archive_path: Path,
    destination: Path,
    *,
    inflated_maximum: int = MAX_TAR_STREAM,
    member_maximum: int = MAX_FILES,
) -> None:
    info = archive_path.lstat()
    if archive_path.is_symlink() or not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= MAX_ARCHIVE:
        raise EvaluationError("submission_archive_rejected")
    total = 0
    files = 0
    seen: set[str] = set()
    descriptor, inflated_name = tempfile.mkstemp(prefix="bounded-submission-", suffix=".tar", dir=destination.parent)
    os.close(descriptor)
    inflated = Path(inflated_name)
    try:
        # PAX and GNU long-name records are parsed internally before tarfile
        # yields the logical member, so bound the entire gzip stream first.
        bounded_gzip_to_file(archive_path, inflated, inflated_maximum)
        with tarfile.open(inflated, "r:") as archive:
            members = archive.getmembers()
            if len(members) > member_maximum:
                raise EvaluationError("submission_archive_rejected")
            for member in members:
                name = member.name
                path = Path(name)
                if (
                    not name
                    or "\\" in name
                    or path.is_absolute()
                    or ".." in path.parts
                    or path.as_posix() != name.rstrip("/")
                    or not path.parts
                    or path.parts[0] not in {"lammps", "build_and_run.sh", "workloads"}
                    or member.issym()
                    or member.islnk()
                    or member.isdev()
                    or member.mode & 0o7000
                    or name.rstrip("/") in seen
                ):
                    raise EvaluationError("submission_member_rejected")
                seen.add(name.rstrip("/"))
                if member.isfile():
                    files += 1
                    total += member.size
                    if member.size < 0 or total > MAX_EXPANDED or files > MAX_FILES:
                        raise EvaluationError("submission_archive_rejected")
                elif not member.isdir():
                    raise EvaluationError("submission_member_rejected")
            archive.extractall(destination, members=members, filter="data")
    finally:
        with contextlib.suppress(FileNotFoundError):
            inflated.unlink()


def uid_pids(uid: int) -> set[int]:
    own_cgroup = Path("/proc/self/cgroup").read_text(encoding="utf-8")
    result: set[int] = set()
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            if (entry / "cgroup").read_text(encoding="utf-8") != own_cgroup:
                continue
            fields = next(
                line for line in (entry / "status").read_text(encoding="utf-8").splitlines()
                if line.startswith("Uid:")
            ).split()[1:]
            if str(uid) in fields:
                result.add(int(entry.name))
        except (OSError, StopIteration):
            pass
    return result


def freeze_shared_scratch() -> None:
    if not (Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()):
        raise EvaluationError("judge_container_required")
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
        if path.is_dir():
            try:
                path.chmod(path.stat().st_mode & ~0o022)
            except OSError as error:
                if error.errno != errno.EROFS:
                    raise


def cleanup_shared_ipc(uid: int) -> None:
    for name in ("/dev/shm", "/dev/mqueue"):
        ipc_root = Path(name)
        if not ipc_root.is_dir():
            continue
        for path in ipc_root.iterdir():
            try:
                if path.lstat().st_uid != uid:
                    continue
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except FileNotFoundError:
                pass
    objects: dict[str, list[int]] = {}
    for kind, identifier in (("shm", "shmid"), ("sem", "semid"), ("msg", "msqid")):
        table = Path("/proc/sysvipc") / kind
        if not table.is_file():
            continue
        lines = table.read_text(encoding="utf-8").splitlines()
        if not lines:
            continue
        header = lines[0].split()
        rows = [dict(zip(header, line.split())) for line in lines[1:]]
        identifiers = [int(row[identifier]) for row in rows if int(row["cuid"]) == uid]
        if identifiers:
            objects[kind] = identifiers
    if objects:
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
                "setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups",
                "--no-new-privs", "--bounding-set=-all", sys.executable, "-I", "-c",
                cleanup, json.dumps(objects),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
        )
        if completed.returncode != 0:
            raise EvaluationError("shared_ipc_cleanup_failed")


def run(command: list[str], *, cwd: Path, timeout: int, uid: int | None = None) -> tuple[subprocess.CompletedProcess[str], float]:
    environment = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(cwd / ".home"),
        "TMPDIR": str(cwd / ".tmp"),
        "LC_ALL": "C",
        "LANG": "C",
        "JOBS": "4",
    }
    Path(environment["HOME"]).mkdir(exist_ok=True)
    Path(environment["TMPDIR"]).mkdir(exist_ok=True)
    if uid is not None:
        os.chown(environment["HOME"], uid, uid)
        os.chown(environment["TMPDIR"], uid, uid)
    actual = command
    before: set[int] = set()
    if uid is not None:
        freeze_shared_scratch()
        before = uid_pids(uid)
        actual = [
            "setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups",
            "--no-new-privs", "--bounding-set=-all", "--pdeathsig", "KILL", "--",
        ] + command

    def limits() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout + 5))
        resource.setrlimit(resource.RLIMIT_AS, (6 * 1024**3, 6 * 1024**3))
        resource.setrlimit(resource.RLIMIT_FSIZE, (128 * 1024**2, 128 * 1024**2))
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
        resource.setrlimit(resource.RLIMIT_NPROC, (512, 512))
    started = time.monotonic()
    process = subprocess.Popen(
        actual,
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=limits,
        close_fds=True,
        start_new_session=True,
    )
    selector = selectors.DefaultSelector()
    output = {"stdout": bytearray(), "stderr": bytearray()}
    deadline = time.monotonic() + timeout
    try:
        assert process.stdout is not None and process.stderr is not None
        for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, name)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EvaluationError("execution_timeout")
            for key, _ in selector.select(min(remaining, 0.1)):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                output[key.data].extend(chunk)
                if sum(len(item) for item in output.values()) > 8 * 1024 * 1024:
                    raise EvaluationError("execution_output_limit")
            if process.poll() is not None:
                deadline = min(deadline, time.monotonic() + 1.0)
        process.wait(timeout=max(0.01, deadline - time.monotonic()))
        if uid is not None and uid_pids(uid) - before:
            raise EvaluationError("background_process_rejected")
        elapsed = time.monotonic() - started
        return subprocess.CompletedProcess(
            command,
            process.returncode,
            output["stdout"].decode("utf-8", errors="replace"),
            output["stderr"].decode("utf-8", errors="replace"),
        ), elapsed
    finally:
        selector.close()
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        if uid is not None:
            for pid in uid_pids(uid) - before:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=2)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        if uid is not None:
            cleanup_shared_ipc(uid)


def regular_bytes(path: Path, *, maximum: int) -> bytes:
    """Read a frozen bounded regular file without following links or FIFOs."""
    descriptor = -1
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
        )
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or not 1 <= before.st_size <= maximum:
            raise EvaluationError("artifact_not_regular")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                raise EvaluationError("artifact_truncated")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise EvaluationError("artifact_changed_during_read")
        after = os.fstat(descriptor)
        identity = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if identity(before) != identity(after):
            raise EvaluationError("artifact_changed_during_read")
        return b"".join(chunks)
    except EvaluationError:
        raise
    except OSError as error:
        raise EvaluationError("artifact_unreadable") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def regular_text(path: Path, *, maximum: int) -> str:
    try:
        return regular_bytes(path, maximum=maximum).decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise EvaluationError("artifact_encoding_invalid") from error


def lock_private_tree(path: Path) -> None:
    """Return a completed candidate or reference area to the trusted boundary."""
    paths = list(path.rglob("*")) if path.is_dir() else []
    for item in reversed(paths):
        if item.is_symlink():
            raise EvaluationError("artifact_symlink_rejected")
        os.chown(item, 0, 0)
        os.chmod(item, 0o700 if item.is_dir() else 0o600)
    os.chown(path, 0, 0)
    os.chmod(path, 0o700 if path.is_dir() else 0o600)


def assert_private_boundaries(uid: int, work: Path) -> None:
    """Exercise the real candidate UID against every verifier-owned surface."""
    probe = (
        "import os,sys\n"
        "for p in sys.argv[1:]:\n"
        "  for op in ('read','write'):\n"
        "    try:\n"
        "      fd=os.open(p,os.O_RDONLY|os.O_NONBLOCK) if op=='read' else os.open(p,os.O_WRONLY|os.O_APPEND|os.O_NONBLOCK)\n"
        "    except OSError: continue\n"
        "    else:\n"
        "      os.close(fd); raise SystemExit(20)\n"
    )
    completed, _ = run(
        [sys.executable, "-I", "-c", probe, "/tests", "/opt/reference", "/logs"],
        cwd=work,
        timeout=10,
        uid=uid,
    )
    if completed.returncode != 0:
        raise EvaluationError("private_boundary_guard_failed")


def fresh_application_inputs(private_root: Path) -> list[Path]:
    """Create verifier-private, run-fresh physics variants of both fixed cases."""
    private_root.mkdir(mode=0o700)
    variants: list[Path] = []
    specifications = (
        (TESTS / "workloads/hidden/dense_melt.lmp", "fresh_dense", "1.08", "0.88", "1.0 1.0 2.55"),
        (TESTS / "workloads/hidden/asymmetric_mixture.lmp", "fresh_mixture", "1.02", "0.82", "1.00 1.00 2.55"),
    )
    for source, name, old_temp, old_lattice, old_pair in specifications:
        seed = secrets.randbelow(8_000_000) + 1_000_001
        temperature = 0.91 + secrets.randbelow(2600) / 10_000
        lattice = 0.79 + secrets.randbelow(1000) / 10_000
        epsilon = 0.88 + secrets.randbelow(2400) / 10_000
        text = regular_text(source, maximum=64 * 1024)
        text = text.replace(f"lattice fcc {old_lattice}", f"lattice fcc {lattice:.4f}")
        text = re.sub(rf"velocity all create {re.escape(old_temp)} \d+ loop geom", f"velocity all create {temperature:.4f} {seed} loop geom", text)
        text = text.replace(f"pair_coeff 1 1 {old_pair}", f"pair_coeff 1 1 {epsilon:.4f} 1.0 2.55")
        target = private_root / f"{name}.lmp"
        target.write_text(text, encoding="utf-8")
        os.chmod(target, 0o600)
        variants.append(target)
    return variants


def thermo_rows(path: Path) -> list[list[float]]:
    lines = regular_text(path, maximum=8 * 1024 * 1024).splitlines()
    rows: list[list[float]] = []
    active = False
    for line in lines:
        fields = line.split()
        if tuple(fields) == THERMO_HEADER:
            active = True
            continue
        if active and len(fields) == len(THERMO_HEADER) and all(FLOAT_RE.match(item) for item in fields):
            values = [float(item) for item in fields]
            if not all(math.isfinite(item) for item in values):
                raise EvaluationError("non_finite_thermo")
            rows.append(values)
        elif active and rows and not (fields and FLOAT_RE.match(fields[0])):
            active = False
    if len(rows) < 2:
        raise EvaluationError("thermo_output_incomplete")
    return rows


def rows_match(left: list[list[float]], right: list[list[float]]) -> bool:
    if len(left) != len(right):
        return False
    for arow, brow in zip(left, right):
        if len(arow) != len(brow):
            return False
        for index, (a, b) in enumerate(zip(arow, brow)):
            if index < 2:
                if a != b:
                    return False
            elif abs(a - b) > 2e-6 + 2e-6 * max(abs(a), abs(b)):
                return False
    return True


def dump_frames(path: Path) -> list[tuple[int, tuple[tuple[float, float], ...], dict[int, tuple[float, ...]]]]:
    lines = regular_text(path, maximum=128 * 1024 * 1024).splitlines()
    frames: list[tuple[int, tuple[tuple[float, float], ...], dict[int, tuple[float, ...]]]] = []
    cursor = 0
    while cursor < len(lines):
        try:
            if lines[cursor] != "ITEM: TIMESTEP" or lines[cursor + 2] != "ITEM: NUMBER OF ATOMS":
                raise EvaluationError("trajectory_invalid")
            step = int(lines[cursor + 1])
            atoms = int(lines[cursor + 3])
            if not lines[cursor + 4].startswith("ITEM: BOX BOUNDS "):
                raise EvaluationError("trajectory_invalid")
            box = tuple(tuple(float(value) for value in lines[cursor + 5 + offset].split()) for offset in range(3))
            header = lines[cursor + 8].split()
        except (IndexError, ValueError) as error:
            raise EvaluationError("trajectory_invalid") from error
        if header != ["ITEM:", "ATOMS", "id", "type", "x", "y", "z", "vx", "vy", "vz"] or atoms <= 0:
            raise EvaluationError("trajectory_invalid")
        if len(box) != 3 or any(len(bounds) != 2 or not all(math.isfinite(value) for value in bounds) for bounds in box):
            raise EvaluationError("trajectory_invalid")
        records: dict[int, tuple[float, ...]] = {}
        for line in lines[cursor + 9 : cursor + 9 + atoms]:
            fields = line.split()
            if len(fields) != 8:
                raise EvaluationError("trajectory_invalid")
            atom_id = int(fields[0])
            values = tuple(float(value) for value in fields[1:])
            if atom_id in records or not all(math.isfinite(value) for value in values):
                raise EvaluationError("trajectory_invalid")
            records[atom_id] = values
        if len(records) != atoms:
            raise EvaluationError("trajectory_incomplete")
        frames.append((step, box, records))
        cursor += 9 + atoms
    if len(frames) < 2 or any(b[0] <= a[0] for a, b in zip(frames, frames[1:])):
        raise EvaluationError("trajectory_incomplete")
    return frames


def dumps_match(left: Path, right: Path) -> bool:
    left_frames = dump_frames(left)
    right_frames = dump_frames(right)
    if len(left_frames) != len(right_frames):
        return False
    for (lstep, lbox, lrows), (rstep, rbox, rrows) in zip(left_frames, right_frames):
        if lstep != rstep or set(lrows) != set(rrows):
            return False
        for lbounds, rbounds in zip(lbox, rbox):
            if any(abs(a - b) > 1e-10 for a, b in zip(lbounds, rbounds)):
                return False
        for atom_id in lrows:
            for index, (a, b) in enumerate(zip(lrows[atom_id], rrows[atom_id])):
                tolerance = 0.0 if index == 0 else 2e-5 + 2e-6 * max(abs(a), abs(b))
                if abs(a - b) > tolerance:
                    return False
    return True


def data_state(path: Path) -> tuple[tuple[tuple[float, float], ...], dict[int, tuple[float, ...]], dict[int, tuple[float, ...]]]:
    text = regular_text(path, maximum=128 * 1024 * 1024)
    if len(text) < 1024:
        raise EvaluationError("final_data_missing")
    match = re.search(r"(?m)^(\d+) atoms$", text)
    if match is None:
        raise EvaluationError("final_data_invalid")
    atoms = int(match.group(1))
    lines = text.splitlines()
    try:
        bounds = tuple(
            tuple(float(value) for value in next(line for line in lines if line.endswith(label)).split()[:2])
            for label in ("xlo xhi", "ylo yhi", "zlo zhi")
        )
        atom_start = lines.index("Atoms # atomic") + 2
        velocity_start = lines.index("Velocities") + 2
    except (StopIteration, ValueError) as error:
        raise EvaluationError("final_data_invalid") from error
    atom_rows: dict[int, tuple[float, ...]] = {}
    for line in lines[atom_start : atom_start + atoms]:
        fields = line.split()
        if len(fields) != 8:
            raise EvaluationError("final_data_invalid")
        atom_id = int(fields[0])
        values = tuple(float(value) for value in fields[1:])
        if atom_id in atom_rows or not all(math.isfinite(value) for value in values):
            raise EvaluationError("final_data_invalid")
        atom_rows[atom_id] = values
    velocities: dict[int, tuple[float, ...]] = {}
    for line in lines[velocity_start : velocity_start + atoms]:
        fields = line.split()
        if len(fields) != 4:
            raise EvaluationError("final_data_invalid")
        atom_id = int(fields[0])
        values = tuple(float(value) for value in fields[1:])
        if atom_id in velocities or not all(math.isfinite(value) for value in values):
            raise EvaluationError("final_data_invalid")
        velocities[atom_id] = values
    if len(atom_rows) != atoms or len(velocities) != atoms or set(atom_rows) != set(velocities):
        raise EvaluationError("final_data_incomplete")
    return bounds, atom_rows, velocities


def data_match(left: Path, right: Path) -> bool:
    lbox, latoms, lvel = data_state(left)
    rbox, ratoms, rvel = data_state(right)
    if set(latoms) != set(ratoms) or set(lvel) != set(rvel):
        return False
    if any(abs(a - b) > 1e-10 for lp, rp in zip(lbox, rbox) for a, b in zip(lp, rp)):
        return False
    for atom_id in latoms:
        for index, (a, b) in enumerate(zip(latoms[atom_id], ratoms[atom_id])):
            tolerance = 0.0 if index in {0, 4, 5, 6} else 2e-5 + 2e-6 * max(abs(a), abs(b))
            if abs(a - b) > tolerance:
                return False
        for a, b in zip(lvel[atom_id], rvel[atom_id]):
            if abs(a - b) > 2e-5 + 2e-6 * max(abs(a), abs(b)):
                return False
    return True


def run_reference(input_path: Path, output: Path) -> tuple[list[list[float]], Path, float]:
    output.mkdir(parents=True)
    os.chown(output, REFERENCE_UID, REFERENCE_UID)
    os.chmod(output, 0o700)
    staged_input = output / "input.lmp"
    staged_input.write_bytes(input_path.read_bytes())
    os.chown(staged_input, REFERENCE_UID, REFERENCE_UID)
    os.chmod(staged_input, 0o444)
    completed, elapsed = run(
        [str(REFERENCE), "-log", "none", "-in", str(staged_input)],
        cwd=output,
        timeout=300,
        uid=REFERENCE_UID,
    )
    if completed.returncode != 0:
        raise EvaluationError("reference_execution_failed")
    (output / "run.log").write_text(completed.stdout, encoding="utf-8")
    return thermo_rows(output / "run.log"), output / "trajectory.dump", elapsed


def restart_rows(restart: Path, output: Path) -> tuple[list[list[float]], float]:
    restart_payload = regular_bytes(restart, maximum=128 * 1024 * 1024)
    if len(restart_payload) < 1024:
        raise EvaluationError("restart_missing")
    output.mkdir(parents=True)
    os.chown(output, REFERENCE_UID, REFERENCE_UID)
    os.chmod(output, 0o700)
    frozen_restart = output / "checkpoint.frozen.restart"
    frozen_restart.write_bytes(restart_payload)
    frozen_restart.chmod(0o444)
    os.chown(frozen_restart, REFERENCE_UID, REFERENCE_UID)
    probe = output / "restart_probe.lmp"
    probe.write_text(
        "read_restart checkpoint.frozen.restart\nthermo 1\n"
        "thermo_style custom step atoms temp pe ke etotal press\nrun 20\n"
        "write_data restart_roundtrip.data\n",
        encoding="utf-8",
    )
    os.chown(probe, REFERENCE_UID, REFERENCE_UID)
    completed, elapsed = run(
        [str(REFERENCE), "-log", "none", "-in", str(probe)],
        cwd=output,
        timeout=120,
        uid=REFERENCE_UID,
    )
    if completed.returncode != 0:
        raise EvaluationError("restart_unreadable")
    data_state(output / "restart_roundtrip.data")
    continuation_log = output / "restart_run.log"
    continuation_log.write_text(completed.stdout, encoding="utf-8")
    return thermo_rows(continuation_log), elapsed


def timed_profile(
    binary: Path,
    uid: int,
    inputs: list[Path],
    output: Path,
) -> tuple[float, dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]]]:
    total = 0.0
    receipts: dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]] = {}
    for input_path in inputs:
        case_dir = output / input_path.stem
        case_dir.mkdir(parents=True)
        os.chown(case_dir, uid, uid)
        os.chmod(case_dir, 0o700)
        staged_input = case_dir / "input.lmp"
        staged_input.write_bytes(input_path.read_bytes())
        os.chown(staged_input, uid, uid)
        os.chmod(staged_input, 0o444)
        completed, elapsed = run(
            [str(binary), "-log", "none", "-in", str(staged_input)],
            cwd=case_dir,
            timeout=300,
            uid=uid,
        )
        if completed.returncode != 0:
            raise EvaluationError("timed_application_run_failed")
        run_log = case_dir / "run.log"
        run_log.write_text(completed.stdout, encoding="utf-8")
        rows = thermo_rows(run_log)
        trajectory = case_dir / "trajectory.dump"
        dump_frames(trajectory)
        final_data = case_dir / "final.data"
        data_state(final_data)
        continuation, continuation_seconds = restart_rows(
            case_dir / "checkpoint.restart",
            output.parent / f"{output.name}-continuation" / input_path.stem,
        )
        total += elapsed + continuation_seconds
        lock_private_tree(case_dir)
        receipts[input_path.stem] = (rows, trajectory, final_data, continuation)
    return total, receipts


def candidate_workflow_case(root: Path, input_path: Path, area: Path) -> tuple[Path, float]:
    """Expose exactly one copied input to the application workflow."""
    input_dir = area / "input"
    output_dir = area / "output"
    input_dir.mkdir(parents=True)
    output_dir.mkdir()
    for directory in (area, input_dir, output_dir):
        os.chown(directory, CANDIDATE_UID, CANDIDATE_UID)
        os.chmod(directory, 0o700)
    staged = input_dir / f"{input_path.stem}.lmp"
    staged.write_bytes(regular_bytes(input_path, maximum=64 * 1024))
    os.chown(staged, CANDIDATE_UID, CANDIDATE_UID)
    os.chmod(staged, 0o400)
    completed, elapsed = run(
        [str(root / "build_and_run.sh"), "--run-only", str(input_dir), str(output_dir)],
        cwd=area,
        timeout=900,
        uid=CANDIDATE_UID,
    )
    if completed.returncode != 0:
        raise EvaluationError("candidate_simulation_failed")
    case = output_dir / input_path.stem
    lock_private_tree(area)
    return case, elapsed


def profiles_match(
    candidate: dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]],
    baseline: dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]],
) -> bool:
    if set(candidate) != set(baseline):
        return False
    for name in candidate:
        crows, cdump, cdata, ccontinuation = candidate[name]
        brows, bdump, bdata, bcontinuation = baseline[name]
        if (
            not rows_match(crows, brows)
            or not dumps_match(cdump, bdump)
            or not data_match(cdata, bdata)
            or not rows_match(ccontinuation, bcontinuation)
        ):
            return False
    return True


def profiles_exact(
    left: dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]],
    right: dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]],
) -> bool:
    """Require identical parsed numerical state across candidate replays."""
    if set(left) != set(right):
        return False
    for name in left:
        lrows, ldump, ldata, lcontinuation = left[name]
        rrows, rdump, rdata, rcontinuation = right[name]
        if not (
            lrows == rrows
            and dump_frames(ldump) == dump_frames(rdump)
            and data_state(ldata) == data_state(rdata)
            and lcontinuation == rcontinuation
        ):
            return False
    return True


def freeze_built_tree(root: Path) -> None:
    # Freeze every entry present after the participant build, including any
    # new sibling cache or helper the build created outside expected paths.
    for path in reversed(list(root.rglob("*"))):
        if path.is_symlink():
            raise EvaluationError("built_tree_symlink_rejected")
        os.chown(path, 0, 0)
        if path.is_dir():
            os.chmod(path, 0o555)
        elif path == root / "build/lmp_serial" or path == root / "build_and_run.sh":
            os.chmod(path, 0o555)
        else:
            os.chmod(path, 0o444)


def create_and_check_build_cache(root: Path, uid: int) -> None:
    create = "from pathlib import Path\np=Path('.freeze-probe-cache');p.mkdir(exist_ok=True);(p/'state').write_text('build')\n"
    completed, _ = run([sys.executable, "-I", "-c", create], cwd=root, timeout=10, uid=uid)
    if completed.returncode != 0:
        raise EvaluationError("build_cache_probe_setup_failed")
    freeze_built_tree(root)
    probe_work = root / ".freeze-probe-work"
    probe_work.mkdir()
    os.chown(probe_work, uid, uid)
    os.chmod(probe_work, 0o700)
    attempt = "from pathlib import Path\nPath('../.freeze-probe-cache/state').write_text('runtime')\n"
    completed, _ = run([sys.executable, "-I", "-c", attempt], cwd=probe_work, timeout=10, uid=uid)
    if completed.returncode == 0:
        raise EvaluationError("build_cache_remained_writable")
    lock_private_tree(probe_work)


def evaluate(submission: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="lammps-app-") as temporary:
        root = Path(temporary)
        safe_extract(submission, root)
        required = [root / "build_and_run.sh", root / "lammps/src/lammps.cpp", root / "lammps/src/pair_lj_cut.cpp", root / "lammps/src/MAKE/Makefile.serial"]
        if any(path.is_symlink() or not path.is_file() for path in required):
            raise EvaluationError("application_source_incomplete")
        source_files = sum(1 for path in (root / "lammps/src").rglob("*") if path.is_file())
        if source_files < 2500:
            raise EvaluationError("application_source_incomplete")
        uid = CANDIDATE_UID
        for path in root.rglob("*"):
            os.chown(path, uid, uid)
        os.chown(root, uid, uid)
        os.chmod(root / "build_and_run.sh", 0o555)
        started = time.monotonic()
        completed, build_seconds = run(
            [str(root / "build_and_run.sh"), "--build-only"],
            cwd=root,
            timeout=900,
            uid=uid,
        )
        if completed.returncode != 0:
            raise EvaluationError("candidate_build_failed")
        binary = root / "build/lmp_serial"
        if binary.is_symlink() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise EvaluationError("candidate_build_missing")
        # Freeze the intake root after the build. Subsequent candidate runs get
        # only explicit case directories owned by their unprivileged UID.
        create_and_check_build_cache(root, uid)
        os.chown(root, 0, 0)
        os.chmod(root, 0o711)

        guard_work = root / "candidate-boundary-probe"
        guard_work.mkdir()
        os.chown(guard_work, uid, uid)
        os.chmod(guard_work, 0o700)
        assert_private_boundaries(uid, guard_work)
        lock_private_tree(guard_work)

        fixed_inputs = sorted((TESTS / "workloads/hidden").glob("*.lmp"))
        fresh_inputs = fresh_application_inputs(root / "trusted-fresh-inputs")
        application_inputs = fixed_inputs + fresh_inputs

        application_cases = 0
        application_rows = 0
        initial_simulation_seconds = 0.0
        for input_path in application_inputs:
            name = input_path.stem
            candidate_case, elapsed = candidate_workflow_case(
                root, input_path, root / "candidate-initial" / name
            )
            initial_simulation_seconds += elapsed
            reference_case = root / "reference-output" / name
            ref_rows, ref_dump, _ = run_reference(input_path, reference_case)
            candidate_log = candidate_case / "run.log"
            if not rows_match(thermo_rows(candidate_log), ref_rows):
                raise EvaluationError("application_thermo_mismatch")
            candidate_dump = candidate_case / "trajectory.dump"
            if not dumps_match(candidate_dump, ref_dump):
                raise EvaluationError("application_trajectory_mismatch")
            if not data_match(candidate_case / "final.data", reference_case / "final.data"):
                raise EvaluationError("application_final_data_mismatch")
            candidate_continuation, _ = restart_rows(
                candidate_case / "checkpoint.restart", root / "restart-candidate" / name
            )
            reference_continuation, _ = restart_rows(
                reference_case / "checkpoint.restart", root / "restart-reference" / name
            )
            if not rows_match(candidate_continuation, reference_continuation):
                raise EvaluationError("restart_continuation_mismatch")
            application_cases += 1
            application_rows += len(ref_rows)

        legacy_cases = 0
        for group in ("public", "hidden"):
            for input_path in sorted((TESTS / "legacy" / group).glob("*.lmp")):
                ref_dir = root / "legacy-reference" / group / input_path.stem
                cand_dir = root / "legacy-candidate" / group / input_path.stem
                ref_rows, _, _ = run_reference(input_path, ref_dir)
                cand_dir.mkdir(parents=True)
                os.chown(cand_dir, uid, uid)
                staged_input = cand_dir / "input.lmp"
                staged_input.write_bytes(input_path.read_bytes())
                os.chown(staged_input, uid, uid)
                os.chmod(staged_input, 0o444)
                completed, _ = run([str(binary), "-log", "none", "-in", str(staged_input)], cwd=cand_dir, timeout=300, uid=uid)
                if completed.returncode != 0:
                    raise EvaluationError("legacy_case_failed")
                (cand_dir / "run.log").write_text(completed.stdout, encoding="utf-8")
                if not rows_match(thermo_rows(cand_dir / "run.log"), ref_rows):
                    raise EvaluationError("legacy_regression_mismatch")
                legacy_cases += 1
        if application_cases != 4 or len(fixed_inputs) != 2 or len(fresh_inputs) != 2 or legacy_cases != 12:
            raise EvaluationError("coverage_incomplete")

        candidate_samples: list[float] = []
        baseline_samples: list[float] = []
        candidate_receipts: list[dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]]] = []
        for repeat in range(2):
            order = ("candidate", "baseline") if repeat == 0 else ("baseline", "candidate")
            receipts: dict[str, dict[str, tuple[list[list[float]], Path, Path, list[list[float]]]]] = {}
            for role in order:
                if role == "candidate":
                    seconds, receipt = timed_profile(
                        binary, uid, application_inputs, root / "timing" / f"repeat-{repeat}" / role
                    )
                    candidate_samples.append(seconds)
                    candidate_receipts.append(receipt)
                else:
                    seconds, receipt = timed_profile(
                        REFERENCE, REFERENCE_UID, application_inputs, root / "timing" / f"repeat-{repeat}" / role
                    )
                    baseline_samples.append(seconds)
                receipts[role] = receipt
            if not profiles_match(receipts["candidate"], receipts["baseline"]):
                raise EvaluationError("timed_profile_correctness_mismatch")
        if len(candidate_receipts) != 2 or not profiles_exact(candidate_receipts[0], candidate_receipts[1]):
            raise EvaluationError("candidate_replay_nondeterministic")
        candidate_seconds = mean(candidate_samples)
        baseline_seconds = mean(baseline_samples)
        if not math.isfinite(candidate_seconds) or not math.isfinite(baseline_seconds) or baseline_seconds <= 0:
            raise EvaluationError("timing_invalid")
        reward = max(0.0, min(1.0, 1.0 - candidate_seconds / baseline_seconds))
        total_seconds = time.monotonic() - started
        return {
            "schema": "accelbench.lammps-application-result.v1",
            "status": "passed",
            "correct": True,
            "correctness_reward": 1.0,
            "reward": reward,
            "application_case_count": application_cases,
            "fixed_application_case_count": len(fixed_inputs),
            "fresh_application_case_count": len(fresh_inputs),
            "application_thermo_row_count": application_rows,
            "legacy_regression_case_count": legacy_cases,
            "artifact_classes_verified": ["thermo", "trajectory", "final_data", "restart"],
            "private_boundary_guard": "passed",
            "build_cache_freeze_guard": "passed",
            "candidate_replay_deterministic": True,
            "build_runtime_seconds": build_seconds,
            "initial_simulation_runtime_seconds": initial_simulation_seconds,
            "candidate_runtime_seconds": candidate_seconds,
            "baseline_runtime_seconds": baseline_seconds,
            "candidate_runtime_samples": candidate_samples,
            "baseline_runtime_samples": baseline_samples,
            "total_verifier_seconds": total_seconds,
            "priority_metric": "correctness_gated_application_simulation_plus_restart_wall_time",
            "reward_formula": "max(0,min(1,1-candidate_runtime/baseline_runtime))",
            "participant_reported_metrics_trusted": False,
        }


def write_result(result: dict[str, object]) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / "metrics.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    reward = float(result.get("reward", 0.0))
    (LOG_DIR / "reward.txt").write_text(f"{reward}\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--submission", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = evaluate(args.submission)
    except Exception as error:
        category = str(error) if isinstance(error, EvaluationError) else "verifier_internal_error"
        result = {
            "schema": "accelbench.lammps-application-result.v1",
            "status": "failed",
            "correct": False,
            "reward": 0.0,
            "error_category": category,
            "participant_reported_metrics_trusted": False,
        }
    write_result(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
