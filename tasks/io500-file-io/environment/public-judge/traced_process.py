#!/usr/bin/env python3
"""Root-owned syscall observer around bounded unprivileged IO500 processes."""
import contextlib
import math
import os
from pathlib import Path
import resource
import selectors
import signal
import subprocess
import time

from stock_python_judge import uid_pids, protect_shared_scratch, cleanup_shared_ipc


class TracedProcess:
    """A subprocess.run-compatible subset; candidate commands always drop UID."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, prepare, finish=None):
        self.prepare = prepare
        self.finish = finish

    def run(self, command, *, cwd, env, timeout, input=None, capture_output=False,
            stdout=None, stderr=None, check=False, trace=None):
        if check or not isinstance(command, list) or any(not isinstance(x, str) for x in command):
            raise ValueError("unsupported native process contract")
        protect_shared_scratch()
        self.prepare(Path(cwd))
        uid = 65534
        before = uid_pids(uid)
        bounded = ["setpriv", "--reuid", str(uid), "--regid", str(uid), "--clear-groups",
                   "--no-new-privs", "--bounding-set=-all", "--pdeathsig", "KILL", "--", *command]

        if trace is None or not Path(trace).parent.is_dir():
            raise ValueError("private trace path required")
        if Path(trace).parent.stat().st_mode & 0o077:
            raise ValueError("private trace directory required")
        bounded = ["strace", "-f", "--seccomp-bpf", "-ttt", "-s", "4096", "-o", str(trace),
                   "-e", "trace=%file,%process,read,write,pread64,pwrite64,close,lseek,dup,dup2,dup3,getdents64,fsync,fdatasync,mmap,munmap,readv,writev,preadv,pwritev,sendfile,copy_file_range,splice,io_uring_setup", *bounded]

        def limits():
            resource.setrlimit(resource.RLIMIT_CPU, (math.ceil(timeout), math.ceil(timeout) + 1))
            resource.setrlimit(resource.RLIMIT_AS, (3 * 1024**3, 3 * 1024**3))
            resource.setrlimit(resource.RLIMIT_FSIZE, (128 * 1024**2, 128 * 1024**2))
            resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
            resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))

        payload = memoryview(input or b"")
        if len(payload) > 8 * 1024**2:
            raise ValueError("native input too large")
        process = subprocess.Popen(bounded, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True, preexec_fn=limits, close_fds=True)
        selector = selectors.DefaultSelector()
        outputs = {"stdout": bytearray(), "stderr": bytearray()}
        handles = {"stdout": stdout, "stderr": stderr}
        written = total = 0
        deadline = time.monotonic() + timeout
        try:
            for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, name)
            if payload:
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
            else:
                process.stdin.close()
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                for key, _ in selector.select(min(remaining, .1)):
                    if key.data == "stdin":
                        try:
                            written += os.write(key.fd, payload[written:written + 65536])
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            written = len(payload)
                        if written == len(payload):
                            selector.unregister(key.fileobj)
                            process.stdin.close()
                        continue
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    total += len(chunk)
                    if total > 32 * 1024**2:
                        raise ValueError("native output limit exceeded")
                    if capture_output:
                        outputs[key.data].extend(chunk)
                    elif handles[key.data] is not None:
                        handles[key.data].write(chunk)
                if process.poll() is not None:
                    # A descendant holding inherited pipes cannot prolong a
                    # completed command indefinitely.
                    deadline = min(deadline, time.monotonic() + 1)
            process.wait(timeout=max(.01, deadline - time.monotonic()))
            if uid_pids(uid) - before:
                raise ValueError("native command left background processes")
            return subprocess.CompletedProcess(command, process.returncode,
                                               bytes(outputs["stdout"]) if capture_output else None,
                                               bytes(outputs["stderr"]) if capture_output else None)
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
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
            if self.finish is not None:
                self.finish(Path(cwd))
            cleanup_shared_ipc(uid)
