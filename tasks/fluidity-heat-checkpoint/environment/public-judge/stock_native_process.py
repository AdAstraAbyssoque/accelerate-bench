#!/usr/bin/env python3
"""Bounded subprocess transport for trusted native build/evaluation adapters."""
import contextlib
import ctypes
import math
import os
from pathlib import Path
import resource
import selectors
import signal
import subprocess
import time

from native_support import uid_pids, protect_shared_scratch, cleanup_shared_ipc

CAPABILITY_NAMES=(
    "chown", "dac_override", "dac_read_search", "fowner", "fsetid", "kill", "setgid", "setuid",
    "setpcap", "linux_immutable", "net_bind_service", "net_broadcast", "net_admin", "net_raw",
    "ipc_lock", "ipc_owner", "sys_module", "sys_rawio", "sys_chroot", "sys_ptrace", "sys_pacct",
    "sys_admin", "sys_boot", "sys_nice", "sys_resource", "sys_time", "sys_tty_config", "mknod",
    "lease", "audit_write", "audit_control", "setfcap", "mac_override", "mac_admin", "syslog",
    "wake_alarm", "block_suspend", "audit_read")


def _settle_exited_descendants(uid, before, grace=.5):
    """Reap a command's short-lived adopted children before leak detection."""
    deadline=time.monotonic()+grace
    while True:
        remaining=uid_pids(uid)-before
        if not remaining:return
        for pid in remaining:
            with contextlib.suppress(ChildProcessError,ProcessLookupError):
                os.waitpid(pid,os.WNOHANG)
        remaining=uid_pids(uid)-before
        if not remaining:return
        if time.monotonic()>=deadline:
            raise ValueError("native command left background processes")
        time.sleep(.01)


def _bounding_drop():
    line=next(value for value in Path('/proc/self/status').read_text().splitlines()
              if value.startswith('CapBnd:'))
    mask=int(line.split()[1],16)
    if mask >> len(CAPABILITY_NAMES):
        raise ValueError("unsupported evaluator capability boundary")
    return ','.join('-'+name for bit,name in enumerate(CAPABILITY_NAMES) if mask & (1 << bit))


class NativeProcess:
    """A subprocess.run-compatible subset; candidate commands always drop UID."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, prepare, finish=None, *, uid=65534):
        if type(uid) is not int or not 10000 <= uid < 2**31:
            raise ValueError("unprivileged native UID required")
        self.uid = uid
        self.prepare = prepare
        self.finish = finish

    def run(self, command, *, cwd, env, timeout, input=None, capture_output=False,
            stdout=None, stderr=None, check=False):
        if check or not isinstance(command, list) or any(not isinstance(x, str) for x in command):
            raise ValueError("unsupported native process contract")
        # Linux PR_SET_CHILD_SUBREAPER (linux/prctl.h): adopt orphaned
        # descendants so a non-reaping container PID 1 cannot retain zombies.
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.prctl(36,1,0,0,0)!=0:
            raise OSError(ctypes.get_errno(), "cannot enable native child reaping")
        protect_shared_scratch()
        self.prepare(Path(cwd))
        uid = self.uid
        before = uid_pids(uid)
        # setpriv itself starts with evaluator privileges. Loader settings may
        # name submitted libraries; apply them only after setpriv drops the UID.
        transport_env = dict(env)
        loader_env = {key: transport_env.pop(key) for key in list(transport_env)
                      if key.startswith("LD_") or key in {"GLIBC_TUNABLES", "GCONV_PATH", "LOCPATH"}}
        target = (["/usr/bin/env", *(key + "=" + str(value) for key, value in loader_env.items()),
                   *command] if loader_env else command)
        # Bionic's setpriv has no --pdeathsig option.  The root-owned launcher
        # installs PR_SET_PDEATHSIG after setpriv has changed credentials, then
        # checks the original judge PID to close the parent-death race.
        parent_pid=os.getpid()
        bounded = ["/usr/bin/setpriv", "--reuid", str(uid), "--regid", str(uid), "--clear-groups",
                   "--no-new-privs"]
        drop=_bounding_drop()
        if drop:bounded.append("--bounding-set="+drop)
        bounded += ["--", "/usr/local/bin/stock-native-launcher", str(parent_pid), *target]

        def limits():
            resource.setrlimit(resource.RLIMIT_CPU, (math.ceil(timeout), math.ceil(timeout) + 1))
            resource.setrlimit(resource.RLIMIT_AS, (3 * 1024**3, 3 * 1024**3))
            resource.setrlimit(resource.RLIMIT_FSIZE, (128 * 1024**2, 128 * 1024**2))
            resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
            resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))

        payload = memoryview(input or b"")
        if len(payload) > 8 * 1024**2:
            raise ValueError("native input too large")
        process = subprocess.Popen(bounded, cwd=cwd, env=transport_env, stdin=subprocess.PIPE,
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
            _settle_exited_descendants(uid,before)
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
            reaping_deadline=time.monotonic()+2
            remaining=uid_pids(uid)-before
            while remaining and time.monotonic()<reaping_deadline:
                for pid in remaining:
                    with contextlib.suppress(ProcessLookupError):os.kill(pid,signal.SIGKILL)
                    with contextlib.suppress(ChildProcessError):os.waitpid(pid,os.WNOHANG)
                remaining=uid_pids(uid)-before
                if remaining:time.sleep(.01)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
            if self.finish is not None:
                self.finish(Path(cwd))
            cleanup_shared_ipc(uid)
            if remaining:raise ValueError("native child teardown incomplete")
