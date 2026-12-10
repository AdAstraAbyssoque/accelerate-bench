#!/usr/bin/env python3
"""Stock-Harbor Python judge: trusted comparison and parent-owned phase timing.

The existing task reference and sandbox intake helpers remain authoritative.
Candidate code runs as an unprivileged child; it never imports into this judge.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import importlib.util
import json
import math
import os
from pathlib import Path
import resource
import random
import selectors
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time

MAX_LINE = 2 * 1024 * 1024
MAX_REQUEST = 8 * 1024 * 1024
CHILD = r'''
import importlib.util, json, sys
emit = json.dumps
parse = json.loads
output = sys.stdout
input_stream = sys.stdin
def reply(value):
    output.write(emit(value, allow_nan=False, separators=(",", ":")) + "\n")
    output.flush()
def receive():
    line = input_stream.readline(8 * 1024 * 1024 + 1)
    if not line or len(line) > 8 * 1024 * 1024: raise SystemExit(22)
    return parse(line)
spec = importlib.util.spec_from_file_location("candidate", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
reply({"ready": True})
for _ in range(int(sys.argv[3])):
    if sys.argv[2] == "solverchallenge24":
        data = receive()
        analysis = module.analyze(data["row_ptr"], data["col_idx"])
        reply({"analyzed": True})
        data = receive()
        prepared = module.prepare(analysis, data["values"])
        reply({"prepared": True})
        data = receive()
        reply({"solutions": [module.solve(prepared, rhs) for rhs in data["rhs_batch"]]})
    else:
        reply(module.solve_case(receive()))
'''


class Rejected(Exception):
    def __init__(self, reason, metrics=None):
        super().__init__(reason)
        self.metrics = metrics


def strict_json(raw: bytes):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise Rejected("duplicate_output_key")
            result[key] = value
        return result

    def constant(value):
        raise Rejected("nonfinite_output")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        raise Rejected("judge_container_required")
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
            raise Rejected("shared_ipc_cleanup_failed")


def run_case(source: bytes, api: str, case: dict, work: Path, timeout: float = 30.0, repeats: int = 1):
    """Time each phase outside the candidate process; never read candidate time."""
    protect_shared_scratch()
    uid = 65534
    work.mkdir(mode=0o755)
    runner, candidate = work / "runner.py", work / "candidate.py"
    runner.write_text(CHILD)
    candidate.write_bytes(source)
    os.chmod(runner, 0o444)
    os.chmod(candidate, 0o444)
    scratch = work / "scratch"
    scratch.mkdir()
    os.chown(scratch, uid, uid)
    os.chmod(scratch, 0o700)

    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (int(timeout) + 1, int(timeout) + 2))
        resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_LINE, MAX_LINE))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))

    command = ["/usr/bin/setpriv", f"--reuid={uid}", f"--regid={uid}",
               "--clear-groups", "--no-new-privs", "--bounding-set=-all",
               "--pdeathsig=KILL", sys.executable, "-I", str(runner), str(candidate), api, str(repeats)]
    before = uid_pids(uid)
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(command, cwd=scratch, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=stderr,
                                   env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(scratch),
                                        "TMPDIR": str(scratch), "OPENBLAS_NUM_THREADS": "1",
                                        "OMP_NUM_THREADS": "1", "PYTHONDONTWRITEBYTECODE": "1"},
                                   start_new_session=True, preexec_fn=limits, bufsize=0)
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        buffer = bytearray()

        def receive():
            while b"\n" not in buffer:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise Rejected("case_timeout")
                data = os.read(process.stdout.fileno(), 65536)
                if not data:
                    raise Rejected("candidate_exit_or_missing_output")
                buffer.extend(data)
                if len(buffer) > MAX_LINE:
                    raise Rejected("output_too_large")
            line, _, rest = buffer.partition(b"\n")
            buffer[:] = rest
            return strict_json(line)

        def phase(value):
            if buffer:
                raise Rejected("unsolicited_output")
            data = json.dumps(value, allow_nan=False, separators=(",", ":")).encode() + b"\n"
            started = time.monotonic()
            if len(data) > MAX_REQUEST:
                raise Rejected("input_too_large")
            os.set_blocking(process.stdin.fileno(), False)
            with selectors.DefaultSelector() as writable:
                writable.register(process.stdin, selectors.EVENT_WRITE)
                position = 0
                while position < len(data):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not writable.select(remaining):
                        raise Rejected("case_timeout")
                    try:
                        position += os.write(process.stdin.fileno(), data[position:])
                    except BlockingIOError:
                        continue
            result = receive()
            return result, time.monotonic() - started

        try:
            if receive() != {"ready": True}:
                raise Rejected("candidate_startup_output")
            outputs, runtime = [], 0.0
            for iteration in range(repeats):
                current = case[iteration] if isinstance(case, list) else case
                if api == "solverchallenge24":
                    marker, analyze = phase({"row_ptr": current["row_ptr"], "col_idx": current["col_idx"]})
                    if marker != {"analyzed": True}:
                        raise Rejected("analysis_protocol_rejected")
                    marker, prepare = phase({"values": current["values"]})
                    if marker != {"prepared": True}:
                        raise Rejected("prepare_protocol_rejected")
                    actual, solve = phase({"rhs_batch": current["rhs_batch"]})
                    scope = current["timing_scope"]
                    runtime += {"end_to_end": analyze + prepare + solve,
                                "prepare_plus_solve": prepare + solve,
                                "solve_only": solve}[scope]
                else:
                    actual, elapsed = phase(current)
                    runtime += elapsed
                outputs.append(actual)
            process.stdin.close()
            try:
                process.wait(timeout=max(0.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise Rejected("case_timeout")
            # Drain bounded output after exit, including extra lines. Detached
            # descendants are rejected and reaped before returning a verdict.
            descendants = uid_pids(uid) - before
            if descendants:
                raise Rejected("candidate_left_processes")
            extra = process.stdout.read(MAX_LINE + 1)
            if process.returncode != 0 or buffer or extra:
                raise Rejected("candidate_exit_or_extra_output")
            return outputs[0] if repeats == 1 else outputs, runtime
        finally:
            selector.close()
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            for pid in uid_pids(uid) - before:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=2)
            process.stdout.close()
            with contextlib.suppress(OSError):
                process.stdin.close()
            # Closing the root-owned ancestor prevents later invocations
            # from reading files a candidate deliberately made world-readable.
            work.chmod(0o700)
            cleanup_shared_ipc(uid)


def sparse_variants(case: dict, count: int, seed: int) -> list[dict]:
    """Distinct systems prevent memoized answers from replacing measured work.

Preserve CSR structure, symmetry when declared, off-diagonal signs, strict
diagonal dominance, RHS batch size and the original numerical tolerance.
Original fixtures are still tested independently before this timed workload.
"""
    rng = random.Random(seed)
    variants = []
    for _ in range(count):
        value = json.loads(json.dumps(case))
        row_ptr, columns = value["row_ptr"], value["col_idx"]
        factors = {}
        symmetric = case["family"] != "transport_nonsymmetric"
        for row in range(len(row_ptr) - 1):
            diagonal = None
            off_diagonal = 0.0
            for index in range(row_ptr[row], row_ptr[row + 1]):
                column = columns[index]
                if row == column:
                    diagonal = index
                    continue
                key = tuple(sorted((row, column))) if symmetric else (row, column)
                if key not in factors:
                    factors[key] = rng.uniform(0.8, 1.2)
                value["values"][index] *= factors[key]
                off_diagonal += abs(value["values"][index])
            value["values"][diagonal] = max(value["values"][diagonal] * rng.uniform(1.0, 1.4), off_diagonal + rng.uniform(0.2, 0.6))
        value["rhs_batch"] = [[rng.uniform(-2, 2) for _ in rhs] for rhs in value["rhs_batch"]]
        variants.append(value)
    return variants


def reference_variants(slug: str, case: dict, count: int, seed: int) -> list[dict]:
    """Supplement retained cases with distinct inputs of the same task shape."""
    rng = random.Random(seed)
    variants = []
    for _ in range(count):
        value = json.loads(json.dumps(case))
        if slug == "cpc_blender_cpu":
            for light in value["lights"]:
                light["intensity"] *= rng.uniform(0.8, 1.2)
            value["camera"]["origin"][0] += rng.uniform(-0.02, 0.02)
        elif slug == "icon_cpu":
            value["field"] = [[x + rng.uniform(0.0, 0.02) for x in row] for row in value["field"]]
        elif slug == "ipcc22_sparsify_cpu":
            for edge in value["edges"]:
                edge["weight"] *= rng.uniform(0.95, 1.05)
        elif slug == "pac_mqa_cpu":
            for key in ("query", "key", "value"):
                value[key] = [[x + rng.uniform(-0.02, 0.02) for x in row] for row in value[key]]
        elif slug == "pac_tensor_cpu":
            # Retained cases still check their original repetition contract.
            # Scoring uses distinct single contractions so folding an identical
            # repeated result cannot manufacture an algorithmic speedup.
            value['repetitions'] = 1
            for key in ("left", "right"):
                value[key] = [[x + rng.uniform(-0.02, 0.02) for x in row] for row in value[key]]
        elif slug == "palabos_cpu":
            value["phase"] += rng.uniform(-0.1, 0.1)
            value["density"] *= rng.uniform(0.99, 1.01)
        elif slug == "siesta_cpu":
            for index, row in enumerate(value["matrix"]):
                row[index] += rng.uniform(0.001, 0.02)
        else:
            raise Rejected("unsupported_measurement_task")
        variants.append(value)
    return variants


def evaluate(root: Path, app: Path) -> dict:
    protect_shared_scratch()
    legacy = load(root / "hidden_eval.py", "task_sandbox_helpers")
    if not legacy._protect_verifier_tree():
        raise Rejected("sandbox_unavailable")
    config = json.loads((root / "contract.json").read_text())
    cases = json.loads((root / "hidden_fixture.json").read_text())["cases"]
    reference = load(root / "reference.py", "task_reference")
    unique = {json.dumps({k: v for k, v in c.items() if k not in {"case_id", "case_digest"}},
                         sort_keys=True, allow_nan=False) for c in cases}
    if len(unique) != len(cases) or len(cases) < config["required_hidden_cases"]:
        raise Rejected("hidden_coverage_rejected")
    families = {c["family"] for c in cases}
    result = {"correct": False, "reward": 0.0, "case_count": len(cases),
              "case_family_count": len(families), "correct_case_count": 0,
              "evaluated_case_count": 0,
              "timing_source": "judge_parent_monotonic_phase_wall",
              "participant_reported_metrics_trusted": False}
    member = config["candidate_module"]
    with tempfile.TemporaryDirectory(prefix="stock-judge-", dir="/tmp") as temporary:
        work = Path(temporary)
        os.chmod(work, 0o711)
        frozen = work / "frozen"
        frozen.mkdir(mode=0o700)
        legacy._copy_member_beneath(app, member, frozen, "candidate.py")
        if (frozen / "candidate.py").stat().st_size > 512 * 1024:
            raise Rejected("candidate_source_too_large", result)
        candidate = (frozen / "candidate.py").read_bytes()
        baseline = (root / "baseline" / member).read_bytes()

        def replay(source: bytes, label: str, repeats: int = 1):
            total, outputs = 0.0, []
            for index, case in enumerate(cases):
                case_repeats = 1 if index < config.get("original_private_case_count", 0) else repeats
                if case_repeats == 1:
                    if repeats > 1 and config["slug"] == "pac_tensor_cpu":
                        variants = reference_variants(config["slug"], case, 1, 917003 + index)
                    else:
                        variants = [case]
                elif config["api"] == "solverchallenge24":
                    variants = sparse_variants(case, case_repeats, 917003 + index)
                else:
                    variants = reference_variants(config["slug"], case, case_repeats, 917003 + index)
                projections = []
                for variant in variants:
                    projected = legacy._participant_case(reference, variant, config["api"])
                    if config["api"] == "solve_case" and not callable(getattr(reference, "participant_case", None)):
                        projected = {k: v for k, v in projected.items() if k not in {"case_id", "case_digest"}}
                    if config["api"] == "solverchallenge24":
                        projected = dict(projected, timing_scope=variant["timing_scope"])
                    projections.append(projected)
                projected = projections if case_repeats > 1 else projections[0]
                if label == "correctness":
                    result["evaluated_case_count"] = index + 1
                try:
                    actual, elapsed = run_case(source, config["api"], projected, work / f"{label}-{index}", repeats=case_repeats,
                                                    timeout=300.0 if index < config.get("original_private_case_count",0) else 30.0)
                except Exception as error:
                    reason = str(error) if isinstance(error, Rejected) else "candidate_output_or_process_rejected"
                    raise Rejected(reason, dict(result, evaluation_phase=label)) from error
                for variant, item in zip(variants, [actual] if case_repeats == 1 else actual, strict=True):
                    correct, reason = legacy._reference_check(reference, variant, item)
                    if not correct:
                        raise Rejected(reason or "correctness_mismatch", dict(result, evaluation_phase=label))
                if label == "correctness":
                    result["correct_case_count"] = index + 1
                total += elapsed
                outputs.append(actual)
            return total, outputs

        _, first = replay(candidate, "correctness")
        _, second = replay(candidate, "determinism")
        if first != second:
            raise Rejected("nondeterministic_output")
        result.update(correct_case_count=len(cases), deterministic_replay_passed=True)
        samples = {"baseline": [], "candidate": []}
        for repeat in range(3):
            order = ("baseline", "candidate") if repeat % 2 == 0 else ("candidate", "baseline")
            for label in order:
                elapsed, _ = replay(baseline if label == "baseline" else candidate, f"{label}-{repeat}",
                                    repeats=config.get("measurement_repeats", 1))
                samples[label].append(elapsed)
        base = statistics.median(samples["baseline"])
        runtime = statistics.median(samples["candidate"])
        if not all(math.isfinite(v) and v > 0 for v in (base, runtime)):
            raise Rejected("invalid_host_timing")
        speedup = base / runtime
        result.update(correct=True, baseline_seconds=base, runtime_seconds=runtime,
                      speedup=speedup, reward=max(0.0, min(1.0, 1.0 - runtime / base)),
                      timing_samples=samples, failure_reason=None,
                      reward_formula="clamp(1 - candidate_seconds / baseline_seconds, 0, 1)")
        result["measurement_repeats_per_case"] = config.get("measurement_repeats", 1)
        result["timing_cv"] = {key: statistics.stdev(values) / statistics.mean(values)
                               for key, values in samples.items()}
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--submission-dir", type=Path, default=Path("/app"))
    parser.add_argument("--logs", type=Path, default=Path("/logs/verifier"))
    args = parser.parse_args()
    args.logs.mkdir(parents=True, exist_ok=True)
    os.chmod(args.logs, 0o700)
    try:
        result = evaluate(Path(__file__).resolve().parent, args.submission_dir)
    except Exception as error:
        result = dict(getattr(error, "metrics", None) or {})
        result.update(correct=False, reward=0.0,
                      failure_reason=str(error) if isinstance(error, Rejected) else type(error).__name__)
    args.logs.mkdir(parents=True, exist_ok=True)
    (args.logs / "metrics.json").write_text(json.dumps(result, allow_nan=False) + "\n")
    (args.logs / "reward.txt").write_text(str(result["reward"]) + "\n")
    (args.logs / "reward.json").write_text(json.dumps({"reward": result["reward"]}) + "\n")
    print(json.dumps(result, allow_nan=False))
    return 0 if result["correct"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
