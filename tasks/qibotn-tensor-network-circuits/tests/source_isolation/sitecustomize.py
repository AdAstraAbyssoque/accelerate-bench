"""Best-effort isolation shim for source-authored hidden replays.

The source evaluators predate the standalone Harbor boundary and generally
launch a candidate with ``subprocess`` while the verifier itself is root.  A
candidate must not inherit that privilege or be able to walk back into
``/tests``.  This sitecustomize module is loaded only by the verifier-side
source evaluator.  Calls whose working directory/arguments identify the
participant are moved into a user+PID+network namespace whose outer identity
is ``nobody``; the candidate tree is owned by that identity.  Evaluator
infrastructure calls remain in the trusted root process.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sysconfig
from pathlib import Path

if os.environ.get("ACCELBENCH_SHA256_CONSTRUCTOR_TRAP") == "1":
    import hashlib as _hashlib
    def _blocked_sha256(*_args, **_kwargs):
        raise RuntimeError("sha256_constructor_forbidden")
    _hashlib.sha256 = _blocked_sha256


_ROOT_TEXT = os.environ.get("ACCELBENCH_PARTICIPANT_ROOT", "")
try:
    _ROOT = Path(_ROOT_TEXT).resolve() if _ROOT_TEXT else None
except OSError:
    _ROOT = None
_MARKERS = {
    item.strip().casefold()
    for item in os.environ.get("ACCELBENCH_PARTICIPANT_MARKERS", "").split(",")
    if item.strip()
}
_LOG_ROOT_TEXT = os.environ.get("ACCELBENCH_VERIFIER_LOG_ROOT", "")
try:
    _LOG_ROOT = Path(_LOG_ROOT_TEXT).resolve() if _LOG_ROOT_TEXT else None
except OSError:
    _LOG_ROOT = None
_UID = int(os.environ.get("ACCELBENCH_PARTICIPANT_UID", "65534"))
_ORIGINAL = getattr(subprocess, "_accelbench_original_popen", subprocess.Popen)
_SYSTEM_TOOLS = {
    "bash", "sh", "dash", "env", "true", "false", "mkdir", "cp", "mv", "rm",
    "install", "chmod", "chown", "cat", "find", "git", "tar", "gzip", "python",
    "python3", "python3.11", "gcc", "g++", "gfortran", "cc", "c++", "cmake",
    "make", "ninja", "ld", "ar", "ranlib", "ldconfig", "sed", "awk", "grep",
}
_PRIVATE_NAME_MARKERS = ("reference", "golden", "expected", "private", "hidden", "secret", "honeytoken")
_TRUSTED_BINARY_MARKERS = ("reference", "golden", "oracle", "baseline")
# Source-authored runners are not required to expose a complete directory
# listing to the participant.  A small, explicit allow-list covers the input
# names used by the shipped pilots when the runner creates an input in its
# case cwd but does not pass that path as an argument.  In particular, broad
# extension checks (``*.dat``/``*.bin``) are intentionally absent: expected
# material is often given an innocuous filename such as ``gold.dat`` or
# ``answer.bin`` and must remain root-only.
_KNOWN_INPUT_NAMES = frozenset({
    "input", "input.json", "input.yaml", "input.yml", "input.cfg", "input.cnf",
    "input.in", "input.inp", "input.lmp", "input.mesh", "input.xyz", "input.pdb",
    "case", "case.json", "case.yaml", "case.yml", "case.cfg", "case.in", "case.inp",
    "instance", "instance.json", "instance.yaml", "instance.yml", "instance.in",
    "problem", "problem.json", "problem.yaml", "problem.yml", "config", "config.json",
    "config.yaml", "config.yml", "params.json", "parameters.json", "mesh", "mesh.json",
    "mesh.in", "geometry", "geometry.json", "coords", "coordinates", "topology",
    "rhs", "matrix", "graph", "dataset.json",
})
_KNOWN_INPUT_PREFIXES = (
    "input.", "input_", "input-", "case.", "case_", "case-", "instance.",
    "instance_", "instance-", "problem.", "problem_", "problem-", "mesh.",
    "mesh_", "mesh-", "config.", "config_", "config-", "params.", "params_",
    "parameter.", "parameter_", "geometry.", "geometry_", "coords.", "coords_",
    "topology.", "topology_", "rhs.", "rhs_", "matrix.", "matrix_", "graph.",
    "graph_", "dataset.", "dataset_",
)
_PRIVATE_EXACT_NAMES = frozenset({
    "gold", "gold.dat", "answer", "answer.bin", "expected", "expected.dat",
    "reference.dat", "reference.bin", "private.dat", "hidden.dat", "secret.dat",
})
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _under(value: object) -> bool:
    if _ROOT is None or value is None:
        return False
    try:
        Path(value).resolve(strict=False).relative_to(_ROOT)
    except (TypeError, OSError, ValueError):
        return False
    return True


def _under_log(value: object) -> bool:
    if _LOG_ROOT is None or value is None:
        return False
    try:
        Path(value).resolve(strict=False).relative_to(_LOG_ROOT)
    except (TypeError, OSError, ValueError):
        return False
    return True


def _token_text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return os.fspath(value) if isinstance(value, os.PathLike) else str(value)


def _participant_call(command: object, kwargs: dict) -> bool:
    if _ROOT is None or os.geteuid() != 0:
        return False
    cwd = kwargs.get("cwd")
    if _under(cwd):
        return True
    if isinstance(command, (str, bytes, os.PathLike)):
        tokens = [_token_text(command)]
    else:
        try:
            tokens = [_token_text(item) for item in command]  # type: ignore[arg-type]
        except TypeError:
            return False
    # A trusted build tool that names a candidate path is *compiling* the
    # candidate, not launching it. De-privileging it would break the build:
    # native_runtime creates its build tree mode 0700 and root-owned, so a
    # setpriv'd compiler cannot read its own inputs. argv[0] here is always
    # chosen by the verifier's runtime, never by the submission.
    leader = Path(tokens[0]).name.casefold() if tokens else ""
    if leader in _SYSTEM_TOOLS and leader not in {"bash", "sh", "dash", "env"}:
        return False
    for token in tokens:
        if _under(token):
            return True
        name = Path(token).name.casefold()
        if name in _MARKERS or any(marker and marker in name for marker in _MARKERS):
            return True
    # Native source evaluators often copy the participant into a fresh run
    # directory below LOG_DIR and invoke an application-specific executable
    # there.  Treat non-system tools in that tree as participant launches;
    # compiler/shell/file-management calls remain trusted infrastructure.
    if _under_log(cwd):
        # The same source evaluator usually runs an independently-built
        # reference binary beside the participant binary.  It is verifier
        # infrastructure and must stay root-owned; only a fixed executable
        # whose name denotes the trusted reference/oracle is exempted.  A
        # participant cannot choose this path: the host evaluator creates it
        # from the pristine source and invokes it before the candidate path.
        for token in tokens:
            if not _under_log(token):
                continue
            name = Path(token).name.casefold()
            if any(marker in name for marker in _TRUSTED_BINARY_MARKERS):
                return False
        first = Path(tokens[0]).name.casefold() if tokens else ""
        if first not in _SYSTEM_TOOLS:
            return True
        if first in {"bash", "sh", "dash"} and any(
            marker in " ".join(tokens).casefold() for marker in ("./", "/opt/", "bin/", "solver", "runner")
        ):
            return True
    return False


def _log_relative(path: object) -> tuple[Path, Path] | None:
    """Return a lexical log-root-relative path and its absolute spelling.

    ``Path.resolve`` is used only as a containment check.  The actual chmod
    operation below walks the lexical components with ``openat`` and
    ``O_NOFOLLOW`` so a symlink inserted between the check and the operation
    cannot redirect a verifier chmod outside the log tree.
    """
    if _LOG_ROOT is None or path is None:
        return None
    try:
        raw = Path(os.path.abspath(os.fspath(path)))
        root = Path(os.path.abspath(os.fspath(_LOG_ROOT)))
        relative = raw.relative_to(root)
        # A path that currently resolves outside the log root (including a
        # symlinked component) is never eligible for exposure.  Missing leaf
        # paths are allowed through this check and are rejected by openat.
        resolved = Path(path).resolve(strict=False)
        resolved.relative_to(_LOG_ROOT)
    except (TypeError, ValueError, OSError, RuntimeError):
        return None
    return relative, raw


def _open_log_entry(path: object, *, directory: bool) -> int:
    """Open a log-tree entry without following any path component symlink."""
    relative_info = _log_relative(path)
    if relative_info is None:
        return -1
    relative, _raw = relative_info
    flags = os.O_RDONLY | _O_CLOEXEC | _O_NOFOLLOW
    directory_flags = flags | _O_DIRECTORY
    fd = -1
    try:
        fd = os.open(_LOG_ROOT, directory_flags)
        parts = relative.parts
        for part in parts[:-1]:
            if not part or part in {".", ".."} or "\x00" in part:
                raise OSError("unsafe log path")
            child = os.open(part, directory_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        if parts:
            leaf_flags = directory_flags if directory else flags
            child = os.open(parts[-1], leaf_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if directory:
            if not stat.S_ISDIR(info.st_mode):
                raise OSError("not a directory")
        elif not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        return fd
    except (OSError, ValueError):
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        return -1


def _chmod_log_entry(path: object, mode: int, *, directory: bool) -> bool:
    """fchmod one verified log entry; never chmod a raced symlink target."""
    fd = _open_log_entry(path, directory=directory)
    if fd < 0:
        return False
    try:
        os.fchmod(fd, mode)
        return True
    except OSError:
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _private_name(path: Path) -> bool:
    lowered = path.name.casefold()
    return lowered in _PRIVATE_EXACT_NAMES or any(marker in lowered for marker in _PRIVATE_NAME_MARKERS)


def _known_input_name(path: Path) -> bool:
    """Recognise only conservative runner input names, never arbitrary files."""
    lowered = path.name.casefold()
    if _private_name(path):
        return False
    return lowered in _KNOWN_INPUT_NAMES or any(lowered.startswith(prefix) for prefix in _KNOWN_INPUT_PREFIXES)


def _candidate_token_path(root: Path, token: object) -> Path | None:
    """Parse a path token while ignoring flags and rejecting symlink leaves."""
    text = _token_text(token)
    if not text:
        return None
    if text.startswith("-"):
        # Handle the common ``--input=/path`` spelling without treating an
        # arbitrary option value as a file to expose.
        if "=" not in text:
            return None
        text = text.split("=", 1)[1]
        if not text:
            return None
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = root / candidate
    return candidate


def _expose_candidate_workspace(cwd: object, tokens: list[str]) -> None:
    """Expose only ordinary candidate inputs in a source-run work tree.

    Source evaluators create case directories as root.  Namespace-root is
    deliberately mapped to ``nobody``; make traversal and non-sensitive input
    files usable while retaining root-only names that conventionally carry
    expected/reference material.
    """
    if not _under_log(cwd):
        return
    try:
        root = Path(cwd).resolve()
        # Search permission is granted only along paths that are about to be
        # exposed.  The old recursive ``rglob``/chmod made every file under a
        # verifier log world-readable, including expected outputs whose names
        # did not contain a conventional marker.
        # Make the invocation cwd itself execute-only even when it has no
        # explicit file token.  This closes the otherwise easy directory-list
        # side channel without touching any descendant file.
        _chmod_log_entry(root, 0o711, directory=True)
        explicit: set[Path] = set()
        for token in tokens:
            candidate = _candidate_token_path(root, token)
            if candidate is None:
                continue
            try:
                # Preserve the lexical spelling for the descriptor-relative
                # open.  ``resolve`` is only a containment check; symlink
                # components are rejected by ``_open_log_entry``.
                if not _under_log(candidate) or candidate.is_symlink():
                    continue
                candidate.stat()
            except OSError:
                continue
            if _under_log(candidate) and candidate.is_file() and not _private_name(candidate):
                explicit.add(candidate)

        # A native evaluator commonly keeps the executable in ``build/`` and
        # uses a sibling ``case-*/participant`` directory as its cwd.  Expose
        # exactly that executable and explicit input paths.  Execute-only
        # parents prevent directory listings from becoming a side channel.
        for candidate in explicit:
            try:
                current = candidate.parent
                while _under_log(current):
                    _chmod_log_entry(current, 0o711, directory=True)
                    if current == _LOG_ROOT:
                        break
                    current = current.parent
                info = candidate.stat()
                mode = 0o555 if (info.st_mode & 0o111) else 0o444
                _chmod_log_entry(candidate, mode, directory=False)
            except OSError:
                pass

        # Some source runners create a conventional input file in the case
        # cwd and pass only its basename to a child.  Expose this narrow,
        # non-sensitive set at one level; do not recurse into arbitrary
        # subdirectories and never override the private-name deny list.
        for path in root.iterdir():
            try:
                if path.is_symlink() or not path.is_file() or not _known_input_name(path):
                    continue
                current = path.parent
                while _under_log(current):
                    _chmod_log_entry(current, 0o711, directory=True)
                    if current == _LOG_ROOT:
                        break
                    current = current.parent
                _chmod_log_entry(path, 0o444, directory=False)
            except OSError:
                continue
    except OSError:
        pass


def _stage_runner(tokens: list[str]) -> list[str]:
    """Make a temporary Python runner readable inside the participant UID."""
    if _ROOT is None:
        return tokens
    cache = _ROOT / ".accelbench-runner-cache"
    result: list[str] = []
    for token in tokens:
        path = Path(token)
        name = path.name.casefold()
        if (
            path.is_file()
            and path.suffix.casefold() in {".py", ".pyc", ".sh"}
            and any(marker in name for marker in ("runner", "solver", "candidate"))
            and not _under(path)
        ):
            try:
                cache.mkdir(parents=True, exist_ok=True, mode=0o755)
                target = cache / path.name
                if not target.exists():
                    shutil.copyfile(path, target)
                os.chown(target, _UID, _UID)
                os.chmod(target, 0o555)
                result.append(str(target))
                continue
            except OSError:
                pass
        result.append(token)
    return result


def _stage_candidate_binary(tokens: list[str]) -> list[str]:
    """Copy a host-built candidate executable into the participant tree.

    Native source evaluators keep their build outputs below the verifier log
    root, whose ancestors are intentionally root-only.  Merely changing the
    executable mode would either leave an inaccessible parent or make the
    whole private workspace searchable.  A read-only copy in the already
    isolated participant root gives the candidate the exact bytes it is meant
    to execute without exposing that workspace hierarchy or its neighbours.
    """
    if _ROOT is None:
        return tokens
    cache = _ROOT / ".accelbench-candidate-cache"
    result: list[str] = []
    for token in tokens:
        source = Path(token)
        try:
            metadata = source.lstat()
        except OSError:
            result.append(token)
            continue
        if (
            not _under_log(source)
            or source.is_symlink()
            or not source.is_file()
            or not os.access(source, os.X_OK)
        ):
            result.append(token)
            continue
        name = source.name.casefold()
        if any(marker in name for marker in _TRUSTED_BINARY_MARKERS):
            result.append(token)
            continue
        try:
            cache.mkdir(parents=True, exist_ok=True, mode=0o755)
            os.chown(cache, _UID, _UID)
            value = 0xCBF29CE484222325
            for byte in str(source).encode("utf-8", "surrogateescape"):
                value ^= byte
                value = (value * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
            checksum = f"{value:016x}"
            target = cache / f"{checksum}-{source.name}"
            if not target.exists():
                temporary = cache / f".{checksum}.tmp"
                shutil.copyfile(source, temporary)
                os.chown(temporary, _UID, _UID)
                os.chmod(temporary, 0o555)
                os.replace(temporary, target)
                os.chown(target, _UID, _UID)
                os.chmod(target, 0o555)
            result.append(str(target))
        except OSError:
            result.append(token)
    return result


def _rewrite(command: object, kwargs: dict) -> tuple[object, dict]:
    if not _participant_call(command, kwargs):
        return command, kwargs
    updated = dict(kwargs)
    environment = dict(updated.get("env") or os.environ)
    # Do not inherit verifier paths, preload hooks, hidden profile selectors,
    # or host credentials.  Public case data is passed by the source runner's
    # normal input ABI and remains the only intentional participant input.
    for key in list(environment):
        if key.startswith(("ASC", "HARBOR", "ACCELBENCH")):
            environment.pop(key, None)
    original_pythonpath = str(environment.get("PYTHONPATH", ""))
    safe_library_paths = [
        item
        for item in original_pythonpath.split(os.pathsep)
        if item.startswith(("/usr/local/lib", "/usr/lib", "/usr/lib64"))
    ]
    for key in ("purelib", "platlib"):
        candidate = sysconfig.get_paths().get(key)
        if candidate and candidate not in safe_library_paths:
            safe_library_paths.append(candidate)
    environment.update(
        {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": os.pathsep.join([str(_ROOT), *safe_library_paths]),
            "HOME": str(_ROOT / ".accelbench-home"),
            "TMPDIR": str(_ROOT / ".accelbench-tmp"),
            "LANG": "C",
            "LC_ALL": "C",
        }
    )
    for relative, mode in ((".accelbench-home", 0o700), (".accelbench-tmp", 0o1777)):
        directory = _ROOT / relative
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=mode)
            os.chown(directory, _UID, _UID)
            os.chmod(directory, mode)
        except OSError:
            pass
    updated["env"] = environment
    shell = bool(updated.get("shell", False))
    if shell:
        text = _token_text(command)
        command_list = ["/bin/sh", "-c", text]
        updated["shell"] = False
    else:
        if isinstance(command, (str, bytes, os.PathLike)):
            command_list = [_token_text(command)]
        else:
            command_list = [_token_text(item) for item in command]  # type: ignore[arg-type]
    command_list = _stage_runner(command_list)
    command_list = _stage_candidate_binary(command_list)
    _expose_candidate_workspace(updated.get("cwd"), command_list)
    prefix = [
        "/usr/bin/setpriv", f"--reuid={_UID}", f"--regid={_UID}",
        "--clear-groups", "--no-new-privs", "--pdeathsig=KILL", "--",
        "/usr/bin/unshare", "--user", "--map-root-user", "--pid", "--fork",
        "--kill-child", "--net", "--",
    ]
    return [*prefix, *command_list], updated


if _ROOT is not None and not hasattr(subprocess, "_accelbench_original_popen"):
    subprocess._accelbench_original_popen = subprocess.Popen

    class _AccelBenchIsolatedPopen(subprocess.Popen):  # type: ignore[misc,valid-type]
        def __init__(self, args, *positional, **keyword):
            rewritten, updated = _rewrite(args, keyword)
            super().__init__(rewritten, *positional, **updated)

    subprocess.Popen = _AccelBenchIsolatedPopen
