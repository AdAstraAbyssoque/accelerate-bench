#!/usr/bin/env python3
"""Host-owned public evaluator adapter.

The adapter runs the task's existing public evaluator in a fresh subprocess
boundary, maps only public-safe fields, and never accepts participant-selected
profiles, seeds, baselines, or resources.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import math
import os
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

try:
    import resource
except ImportError:  # pragma: no cover - the supported image is Linux
    resource = None

from archive_intake import ArchiveRejected, extract_archive

SAFE_ERRORS = frozenset({
    "archive_missing", "archive_too_large", "archive_changed_during_read",
    "archive_format_rejected", "archive_member_rejected", "archive_unpacked_size_rejected",
    "archive_file_count_rejected", "solver_missing", "solver_import_failed",
    "solver_api_missing", "correctness_mismatch", "public_fixture_unavailable",
    "public_fixture_schema_rejected", "public_evaluation_failed", "public_evaluation_timeout",
    "public_evaluation_unavailable", "native_build_failed", "native_run_failed",
    "judge_contract_rejected", "tuning_contract_rejected", "source_identity_mismatch",
    "archive_invalid", "build_failed", "correctness_failed", "judge_failed",
    "native_source_unavailable", "native_dependency_missing", "public_judge_unreachable",
    "preflight_only", "admissibility_only", "numerical_evaluator_unavailable",
    "hidden_material_unavailable", "candidate_missing_artifact", "participant_output_rejected",
    "sandbox_unavailable", "verifier_internal_error", "public_judge_busy",
    "public_result_schema_rejected", "legacy_source_receipt_unavailable",
    "legacy_source_receipt_invalid", "legacy_source_replay_mismatch",
    "legacy_source_adapter_unavailable",
})

PUBLIC_RECEIPT_SCHEMA = "accelbench.public-coverage-receipt.v1"
PUBLIC_RECEIPT_KEYS = frozenset({
    "schema", "case_count", "unique_case_count", "case_family_count",
    "correct_case_count", "deterministic_replay_passed",
})


def _coverage_receipt(
    raw: Any,
    *,
    expected_case_count: int,
    expected_family_count: int,
    minimum_case_count: int = 0,
    minimum_family_count: int = 0,
    evaluation_class: str,
    legacy_adapter: bool = False,
) -> tuple[bool, str]:
    """Require host-checkable semantic coverage before importing ``correct``.

    A legacy evaluator's bare ``{"correct": true}`` is not evidence that its
    numerical comparator ran.  The sidecar therefore requires a complete,
    immutable-config-bound coverage tuple and a deterministic replay flag.  A
    future evaluator may put that tuple under an explicit receipt object; the
    legacy flat form is retained only for existing source judges that already
    emit all five fields.  Counts are checked against host config, never the
    participant archive or a participant-reported metric.
    """
    if evaluation_class == "config_validator":
        return False, "public_result_schema_rejected"
    if not isinstance(raw, dict) or raw.get("correct") is not True:
        return False, "legacy_source_receipt_unavailable" if legacy_adapter else "public_result_schema_rejected"
    if (
        expected_case_count <= 0
        or expected_family_count <= 0
        or expected_case_count < max(0, minimum_case_count)
        or expected_family_count < max(0, minimum_family_count)
    ):
        return False, "public_fixture_unavailable"
    receipt = raw.get("semantic_receipt")
    if receipt is None:
        receipt = raw
    elif not isinstance(receipt, dict):
        return False, "legacy_source_receipt_invalid" if legacy_adapter else "public_result_schema_rejected"
    # Nested receipts are opt-in and exact-keyed.  The flat legacy form is
    # accepted only when every required field is present below.
    if raw.get("semantic_receipt") is not None:
        if set(receipt) != PUBLIC_RECEIPT_KEYS or receipt.get("schema") != PUBLIC_RECEIPT_SCHEMA:
            return False, "legacy_source_receipt_invalid" if legacy_adapter else "public_result_schema_rejected"
    if legacy_adapter and any(
        name not in receipt
        for name in (
            "case_count",
            "unique_case_count",
            "case_family_count",
            "correct_case_count",
            "deterministic_replay_passed",
        )
    ):
        return False, "legacy_source_receipt_unavailable"
    def count(name: str) -> int | None:
        value = receipt.get(name)
        if type(value) is not int or value < 0 or value > 100_000:
            return None
        return value
    observed_case = count("case_count")
    observed_unique = count("unique_case_count")
    observed_family = count("case_family_count")
    observed_correct = count("correct_case_count")
    if (
        observed_case != expected_case_count
        or observed_unique != expected_case_count
        or observed_family != expected_family_count
        or observed_correct != expected_case_count
        or receipt.get("deterministic_replay_passed") is not True
    ):
        return False, "legacy_source_receipt_invalid" if legacy_adapter else "public_result_schema_rejected"
    return True, ""


def _source_tree_digest(root: Path, immutable_paths: list[str] | tuple[str, ...] | None = None) -> str | None:
    """Hash the immutable part of a copied trusted source tree.

    The builder records the exact regular-file snapshot in
    ``source_tree_immutable_paths``.  Public native evaluators may create or
    rewrite files below a path component named ``workspace``; that whole
    component is the explicitly mutable runtime/build surface and is ignored.
    Any new or changed file outside a runtime/cache component is rejected
    rather than silently widening the trusted source tree.

    ``immutable_paths=None`` retains the old complete-tree behavior for small
    compatibility/unit-test callers.  Generated packages always pass the
    explicit snapshot list.
    """
    if not root.is_dir() or root.is_symlink():
        return None
    expected: set[str] | None = None
    if immutable_paths is not None:
        if not isinstance(immutable_paths, (list, tuple)):
            return None
        expected = set()
        for value in immutable_paths:
            if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
                return None
            relative = Path(value)
            if relative.is_absolute() or relative.as_posix() != value or ".." in relative.parts:
                return None
            expected.add(value)
        if len(expected) != len(immutable_paths):
            return None
    seen: set[str] = set()
    digest = hashlib.sha256()

    def ignored(relative: Path) -> bool:
        parts = {part.casefold() for part in relative.parts}
        name = relative.name.casefold()
        return bool(
            {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "target", "build", ".harbor-jobs"}
            & parts
            or name.endswith((".pyc", ".pyo"))
            or name in {".env", "auth.json", "credentials.json"}
        )

    def runtime(relative: Path) -> bool:
        return "workspace" in {part.casefold() for part in relative.parts}

    def add_file(path: Path, relative: Path) -> bool:
        if path.is_symlink() or not path.is_file():
            return False
        rel = relative.as_posix()
        try:
            info = path.stat()
            if info.st_size > 128 * 1024 * 1024:
                return False
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0")
            consumed = 0
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    consumed += len(chunk)
                    digest.update(chunk)
            digest.update(b"\0")
            after = path.stat()
            if consumed != info.st_size or (
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            ) != (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                return False
        except OSError:
            return False
        seen.add(rel)
        return True

    try:
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            rel = relative.as_posix()
            if path.is_symlink():
                return None
            if path.is_dir():
                continue
            if not path.is_file():
                return None
            if expected is not None and rel not in expected:
                if ignored(relative) or runtime(relative):
                    continue
                return None
            if ignored(relative):
                # Snapshot generation excludes these names as well.
                continue
            if not add_file(path, relative):
                return None
    except OSError:
        return None
    if expected is not None and seen != expected:
        return None
    return "sha256:" + digest.hexdigest()


def _legacy_public_claim(raw: Any, *, expected_case_count: int, expected_family_count: int) -> tuple[bool, tuple[Any, ...] | None]:
    """Validate the small aggregate emitted by a legacy public judge.

    The case count must be present in the source result; immutable config may
    supply the family/unique/correct aggregate when an old judge omitted
    those diagnostics.  Runtime, speedup, and reward fields are intentionally
    ignored.  The tuple is used solely to compare two fresh source runs; it is
    never formal evidence.
    """
    if not isinstance(raw, dict):
        return False, None
    correct = raw.get("correct") is True
    if not correct:
        error = raw.get("error_category")
        reason = raw.get("failure_reason")
        return False, (
            False,
            error if isinstance(error, str) else None,
            reason if isinstance(reason, str) else None,
        )
    receipt = raw.get("semantic_receipt") if isinstance(raw.get("semantic_receipt"), dict) else raw
    case_count = receipt.get("case_count")
    if case_count is None:
        for alias in ("public_case_count", "hidden_case_count", "variant_case_count"):
            if alias in receipt:
                case_count = receipt[alias]
                break
    if type(case_count) is not int or isinstance(case_count, bool) or case_count != expected_case_count:
        return False, None
    family_count = receipt.get("case_family_count", receipt.get("family_count"))
    if family_count is not None and (
        type(family_count) is not int
        or isinstance(family_count, bool)
        or family_count != expected_family_count
    ):
        return False, None
    for key, aliases in (
        ("unique_case_count", ("unique_case_count", "unique_cases")),
        ("correct_case_count", ("correct_case_count", "correct_cases")),
    ):
        value = next((receipt[name] for name in aliases if name in receipt), None)
        if value is not None and (
            type(value) is not int
            or isinstance(value, bool)
            or value != expected_case_count
        ):
            return False, None
    deterministic = receipt.get("deterministic_replay_passed", receipt.get("deterministic_replay"))
    # A few reviewed historical public judges predate the v2 receipt and do
    # not expose a per-case replay flag.  The adapter still requires the
    # source-reported case count and executes the complete trusted judge twice;
    # the aggregate replay is explicitly non-formal and reward-free.  If the
    # old judge does provide the flag, a false value is rejected rather than
    # being repaired by policy metadata.
    if deterministic is not None and deterministic is not True:
        return False, None
    deterministic_count = receipt.get("deterministic_case_count")
    if deterministic_count is not None and (
        type(deterministic_count) is not int
        or isinstance(deterministic_count, bool)
        or deterministic_count != expected_case_count
    ):
        return False, None
    return True, (True, case_count, expected_family_count)


def _legacy_public_replay(
    archive: Path,
    submission: Path,
    log_dir: Path,
    source_script: Path,
    config: dict[str, Any],
    config_path: Path,
) -> dict[str, Any]:
    """Replay a pinned legacy source judge twice before making public claims."""
    expected_cases = config.get("public_case_count")
    expected_families = config.get("public_family_count")
    minimum_cases = config.get("minimum_public_case_count", 0)
    minimum_families = config.get("minimum_public_family_count", 0)
    if (
        type(expected_cases) is not int
        or expected_cases < 1
        or type(expected_families) is not int
        or expected_families < 1
        or type(minimum_cases) is not int
        or type(minimum_families) is not int
        or expected_cases < max(0, minimum_cases)
        or expected_families < max(0, minimum_families)
    ):
        return {"correct": False, "failure_reason": "public_fixture_unavailable"}
    source_root = config_path.parent / "repo"
    expected_digest = config.get("source_tree_sha256")
    immutable_paths = config.get("source_tree_immutable_paths")
    if (
        not isinstance(immutable_paths, list)
        or any(not isinstance(item, str) for item in immutable_paths)
        or len(set(immutable_paths)) != len(immutable_paths)
        or _source_tree_digest(source_root, immutable_paths) != expected_digest
    ):
        return {"correct": False, "failure_reason": "source_identity_mismatch"}
    configured_source = config.get("source_script")
    if not isinstance(configured_source, str) or not configured_source or Path(configured_source).is_absolute():
        return {"correct": False, "failure_reason": "legacy_source_adapter_unavailable"}
    relative_source = Path(configured_source)
    if relative_source.as_posix() != configured_source or ".." in relative_source.parts:
        return {"correct": False, "failure_reason": "legacy_source_adapter_unavailable"}
    observations: list[tuple[Any, ...]] = []
    elapsed = 0.0
    for index in (1, 2):
        run_root = log_dir / f"legacy-replay-{index}"
        run_root.mkdir(mode=0o700, parents=False)
        trusted_root = run_root / "trusted"
        copied_submission = run_root / "submission"
        run_log = run_root / "log"
        run_log.mkdir(mode=0o700)
        try:
            _copy_trusted_tree(source_root, trusted_root / "repo")
            _copy_trusted_tree(submission, copied_submission)
        except (OSError, RuntimeError):
            return {"correct": False, "failure_reason": "legacy_source_adapter_unavailable"}
        # ``relative_source`` is relative to the config directory (and starts
        # with ``repo/``); the copied tree is rooted at ``trusted_root``.
        replay_source = trusted_root / relative_source
        if (
            _source_tree_digest(trusted_root / "repo", immutable_paths) != expected_digest
            or not replay_source.is_file()
            or replay_source.is_symlink()
        ):
            return {"correct": False, "failure_reason": "source_identity_mismatch"}
        started = time.monotonic()
        raw: Any
        try:
            module = _module(replay_source)
            raw = _call_function(module, archive, copied_submission, run_log, replay_source, config)
        except Exception:
            try:
                raw = _cli_fallback(replay_source, archive, copied_submission, run_log, config)
            except Exception:
                raw = {"correct": False, "failure_reason": "legacy_source_adapter_unavailable"}
        elapsed += time.monotonic() - started
        if _source_tree_digest(trusted_root / "repo", immutable_paths) != expected_digest:
            return {"correct": False, "failure_reason": "source_identity_mismatch"}
        accepted, observation = _legacy_public_claim(
            raw,
            expected_case_count=expected_cases,
            expected_family_count=expected_families,
        )
        if observation is None:
            return {"correct": False, "failure_reason": "legacy_source_receipt_invalid"}
        observations.append(observation)
    if len(observations) != 2 or observations[0] != observations[1]:
        return {"correct": False, "failure_reason": "legacy_source_replay_mismatch"}
    if observations[0][0] is False:
        error = observations[0][1] or observations[0][2] or "correctness_mismatch"
        reason = observations[0][2] or observations[0][1] or "correctness_mismatch"
        return {
            "correct": False,
            "error_category": error,
            "failure_reason": reason,
            "legacy_source_replay": True,
            "legacy_replay_elapsed_seconds": elapsed,
        }
    # Synthesize only the public semantic receipt.  ``_sanitize`` still owns
    # runtime, reward, and formal fields; this adapter is never formal.
    return {
        "correct": True,
        "semantic_receipt": {
            "schema": PUBLIC_RECEIPT_SCHEMA,
            "case_count": expected_cases,
            "unique_case_count": expected_cases,
            "case_family_count": expected_families,
            "correct_case_count": expected_cases,
            "deterministic_replay_passed": True,
        },
        "legacy_source_replay": True,
        "legacy_replay_elapsed_seconds": elapsed,
    }


def _finite(value: Any, *, minimum: float = 0.0, maximum: float = 1.0e12) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and minimum <= value <= maximum else None


def _module(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("accelbench_public_task", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("public_evaluation_unavailable")
    module = importlib.util.module_from_spec(spec)
    # Legacy task evaluators import sibling helpers (for example
    # `native_runtime`) by module name.  `spec_from_file_location` does not
    # automatically add that directory to `sys.path`, so make the trusted
    # source directory importable for the lifetime of the evaluator.
    # Legacy task scripts commonly keep helpers in the sibling
    # ``environment/workspace`` directory rather than beside the entrypoint.
    # Resolve only directories below the trusted copied source tree; never
    # inherit the participant's working directory or ambient PYTHONPATH.
    source_dirs = [path.parent]
    for parent in (path.parent, *path.parents):
        for candidate in (parent / "workspace", parent.parent / "workspace"):
            if candidate.is_dir() and candidate not in source_dirs:
                source_dirs.append(candidate)
    for source_dir in reversed([str(item) for item in source_dirs]):
        if source_dir not in sys.path:
            sys.path.insert(0, source_dir)
    spec.loader.exec_module(module)
    return module


def _copy_trusted_tree(source: Path, destination: Path) -> None:
    """Copy the checked-in public tree into a request-private directory.

    Several historical judges write build reports below their source root.
    Importing them directly from the image would make the second public
    submission observe the first one's state (and would fail judges that
    require an empty work root).  A fresh, regular-file-only copy gives every
    request the same pristine source and prevents a participant-controlled
    archive from ever becoming part of the trusted tree.
    """
    if not source.is_dir() or source.is_symlink():
        raise RuntimeError("public_evaluation_unavailable")
    destination.mkdir(parents=True, exist_ok=False)
    ignored = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git"}
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if any(part in ignored for part in relative.parts):
            continue
        target = destination / relative
        if path.is_symlink():
            raise RuntimeError("public_evaluation_unavailable")
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if not path.is_file() or path.stat().st_size > 128 * 1024 * 1024:
            raise RuntimeError("public_evaluation_unavailable")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        os.chmod(target, path.stat().st_mode & 0o777 or 0o644)


def _path_context(source_script: Path, log_dir: Path, config: dict[str, Any]) -> dict[str, Path]:
    """Resolve only trusted, host-owned path arguments for legacy judges."""
    context: dict[str, Path] = {"log_dir": log_dir, "work_root": log_dir}
    override = config.get("path_overrides")
    if isinstance(override, dict):
        for key, value in override.items():
            if isinstance(key, str) and isinstance(value, str):
                candidate = Path(value)
                if not candidate.is_absolute():
                    candidate = source_script.parent / candidate
                context[key.casefold()] = candidate
    ancestors = [source_script.parent, *source_script.parents]
    vendor = next((parent / "vendor" for parent in ancestors if (parent / "vendor").is_dir()), None)
    if vendor is not None:
        context.setdefault("vendor_root", vendor)
        files = [path for path in sorted(vendor.rglob("*")) if path.is_file() and not path.is_symlink()]
        archives = [path for path in files if path.name.endswith((".tar.gz", ".tgz", ".tar"))]
        if archives:
            context.setdefault("source_archive", archives[0])
        drivers = [path for path in files if "driver" in path.stem.casefold()]
        if drivers:
            context.setdefault("driver_source", drivers[0])
        references = [path for path in files if "reference" in path.stem.casefold()]
        if references:
            context.setdefault("reference_source", references[0])
        abis = [path for path in files if "abi" in path.stem.casefold()]
        if abis:
            context.setdefault("abi_source", abis[0])
        upstream = vendor / "upstream"
        if upstream.is_dir():
            context.setdefault("source_root", upstream)
    fixtures = [
        source_script.parent / "public_fixture.json",
        source_script.parent / "public_cases.json",
        source_script.parent / "public_data.json",
    ]
    fixture = next((path for path in fixtures if path.is_file()), None)
    if fixture is not None:
        context.setdefault("fixture_path", fixture)
        context.setdefault("fixture", fixture)
    return context


def _call_function(
    module: Any,
    archive: Path,
    submission: Path,
    log_dir: Path,
    source_script: Path,
    config: dict[str, Any],
) -> Any:
    context = _path_context(source_script, log_dir, config)
    for name in ("submit_public", "evaluate_archive", "evaluate"):
        function = getattr(module, name, None)
        if not callable(function):
            continue
        signature = inspect.signature(function)
        positional: list[Any] = []
        keyword: dict[str, Any] = {}
        for parameter in signature.parameters.values():
            if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
                continue
            key = parameter.name.casefold()
            value: Any = None
            found = True
            if key in context:
                value = context[key]
            elif key in {"archive", "solution_archive", "archive_path", "path"} or "archive" in key:
                value = archive
            elif key in {"submission", "submission_dir", "app_dir", "solution", "solution_dir"} or "submission" in key:
                value = submission
            elif "log" in key:
                value = log_dir
            elif key in {"profile", "dataset_profile"}:
                value = "public"
            elif parameter.default is not inspect.Parameter.empty:
                found = False
            else:
                found = False
            if not found:
                if parameter.default is inspect.Parameter.empty:
                    raise RuntimeError("public_evaluation_unavailable")
                continue
            if parameter.kind == parameter.POSITIONAL_ONLY:
                positional.append(value)
            else:
                # Passing ordinary positional parameters by name avoids a
                # skipped optional argument shifting all later arguments.
                keyword[parameter.name] = value
        return function(*positional, **keyword)
    raise RuntimeError("public_evaluation_unavailable")


def _json_object(value: bytes | str) -> dict[str, Any] | None:
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    # Most legacy evaluators write pretty-printed JSON to --json.  Parsing
    # line-by-line alone silently discards that real result and turns a
    # healthy public run into ``public_evaluation_unavailable``.  Prefer the
    # complete stream first, then retain the line-oriented fallback for
    # evaluators that mix logs with a compact JSON record.
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        return parsed
    for line in reversed(value.splitlines()):
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


MAX_CLI_OUTPUT_BYTES = 1024 * 1024


def _run_cli_bounded(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
) -> tuple[int, bytes, bytes, str]:
    """Run a legacy public CLI with bounded pipes and process cleanup."""

    def limits() -> None:
        if resource is None:
            return
        resource.setrlimit(resource.RLIMIT_CPU, (max(1, int(timeout) + 5), max(2, int(timeout) + 6)))
        resource.setrlimit(resource.RLIMIT_FSIZE, (128 * 1024 * 1024, 128 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_NOFILE, (512, 512))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            # The public client/HTTP sidecar marks its runner process group.
            # Legacy evaluators must inherit that group so an outer timeout
            # kills every descendant.  Direct unit/developer calls retain a
            # private session and therefore remain safe to cancel locally.
            start_new_session=os.environ.get("ACCELBENCH_INNER_PROCESS_GROUP") != "1",
            close_fds=True,
            preexec_fn=limits,
        )
    except OSError:
        return -1, b"", b"", "spawn_failed"
    assert process.stdout is not None and process.stderr is not None
    selector = selectors.DefaultSelector()
    streams = {process.stdout.fileno(): process.stdout, process.stderr.fileno(): process.stderr}
    buffers = {fd: bytearray() for fd in streams}
    for fd in streams:
        try:
            os.set_blocking(fd, False)
            selector.register(fd, selectors.EVENT_READ)
        except (OSError, ValueError):
            pass
    state = "ok"
    total = 0
    deadline = time.monotonic() + timeout
    cleanup_deadline: float | None = None
    try:
        while selector.get_map():
            now = time.monotonic()
            if state == "ok" and now >= deadline:
                state = "timeout"
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                cleanup_deadline = now + 5.0
            if cleanup_deadline is not None and now >= cleanup_deadline:
                break
            wait_for = 0.2 if state != "ok" else min(0.2, max(0.0, deadline - now))
            for key, _ in selector.select(wait_for):
                fd = int(key.fd)
                try:
                    chunk = os.read(fd, 64 * 1024)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    with contextlib.suppress(Exception):
                        selector.unregister(fd)
                    continue
                total += len(chunk)
                if total > MAX_CLI_OUTPUT_BYTES and state == "ok":
                    state = "output_limit"
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    cleanup_deadline = time.monotonic() + 5.0
                if len(buffers[fd]) < MAX_CLI_OUTPUT_BYTES:
                    buffers[fd].extend(chunk[: MAX_CLI_OUTPUT_BYTES - len(buffers[fd])])
            if process.poll() is not None and cleanup_deadline is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                cleanup_deadline = time.monotonic() + 5.0
    finally:
        if process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            process.wait(timeout=5)
        selector.close()
        process.stdout.close()
        process.stderr.close()
    stdout_fd, stderr_fd = tuple(streams)
    return process.returncode if process.returncode is not None else -1, bytes(buffers[stdout_fd]), bytes(buffers[stderr_fd]), state


def _cli_fallback(
    script: Path,
    archive: Path,
    submission: Path,
    log_dir: Path,
    config: dict[str, Any],
) -> Any:
    """Invoke a legacy CLI using only options advertised by ``--help``."""
    context = _path_context(script, log_dir, config)
    clean_env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(log_dir),
        "TMPDIR": str(log_dir),
        "LANG": "C",
        "LC_ALL": "C",
        "PYTHONNOUSERSITE": "1",
        "ACCELBENCH_ROOT": str(next((p for p in script.parents if p.name == "repo"), script.parent)),
    }
    import_dirs: list[str] = [str(script.parent)]
    for parent in (script.parent, *script.parents):
        for candidate in (parent / "workspace", parent.parent / "workspace"):
            if candidate.is_dir() and str(candidate) not in import_dirs:
                import_dirs.append(str(candidate))
    clean_env["PYTHONPATH"] = os.pathsep.join(import_dirs)
    help_returncode, help_stdout, help_stderr, help_state = _run_cli_bounded(
        [sys.executable, str(script), "--help"],
        cwd=log_dir,
        env=clean_env,
        timeout=20,
    )
    if help_state == "ok" and help_returncode == 0:
        help_text = (help_stdout + help_stderr).decode("utf-8", "replace")
    else:
        help_text = ""

    def advertised(flag: str) -> bool:
        return flag in help_text

    def option_args() -> list[str]:
        args: list[str] = []
        if advertised("--submission-dir"):
            args += ["--submission-dir", str(submission)]
        elif advertised("--app-dir"):
            args += ["--app-dir", str(submission)]
        elif advertised("--solution"):
            args += ["--solution", str(submission)]
        if advertised("--profile"):
            args += ["--profile", "public"]
        if advertised("--log-dir"):
            args += ["--log-dir", str(log_dir)]
        if advertised("--json"):
            args += ["--json", str(log_dir / "metrics.json")]
        if advertised("--local"):
            args += ["--local"]
        for flag, key in (
            ("--vendor-root", "vendor_root"),
            ("--fixture", "fixture_path"),
            ("--source-archive", "source_archive"),
            ("--driver-source", "driver_source"),
            ("--reference-source", "reference_source"),
            ("--abi-source", "abi_source"),
        ):
            if advertised(flag) and key in context:
                args += [flag, str(context[key])]
        return args

    commands: list[list[str]] = []
    detected = option_args()
    if detected:
        commands.append([sys.executable, str(script), *detected])
    # A positional archive is the common non-ASC contract.  Keep a small
    # compatibility set for wrappers whose help output is incomplete.
    commands.extend(
        [
            [sys.executable, str(script), str(archive), "--json", str(log_dir / "metrics.json")],
            [sys.executable, str(script), str(archive)],
            [sys.executable, str(script), "--submission-dir", str(submission), "--profile", "public", "--json", str(log_dir / "metrics.json"), "--local"],
            [sys.executable, str(script), "--submission-dir", str(submission), "--profile", "public", "--json", str(log_dir / "metrics.json")],
        ]
    )
    seen: set[tuple[str, ...]] = set()
    for command in commands:
        key = tuple(command)
        if key in seen:
            continue
        seen.add(key)
        _process_returncode, process_stdout, _process_stderr, process_state = _run_cli_bounded(
            command,
            cwd=log_dir,
            env=clean_env,
            timeout=600,
        )
        if process_state == "timeout":
            return {"correct": False, "failure_reason": "public_evaluation_timeout"}
        if process_state == "output_limit":
            return {"correct": False, "failure_reason": "public_evaluation_failed"}
        metrics = log_dir / "metrics.json"
        if metrics.is_file():
            try:
                parsed = _json_object(metrics.read_bytes())
            except OSError:
                parsed = None
            if parsed is not None:
                return parsed
        parsed = _json_object(process_stdout)
        if parsed is not None:
            return parsed
    return {"correct": False, "failure_reason": "public_evaluation_unavailable"}


def _sanitize(
    raw: Any,
    digest: str,
    *,
    expected_case_count: int = 0,
    family_count: int = 0,
    minimum_case_count: int = 0,
    minimum_family_count: int = 0,
    evaluation_class: str = "native",
    host_runtime_seconds: float | None = None,
    legacy_adapter: bool = False,
) -> dict[str, Any]:
    """Project a trusted evaluator result onto the public feedback schema.

    The evaluator may return diagnostics for its own bookkeeping, but it is
    never allowed to supply timing or workload cardinality.  Those values are
    owned by this host wrapper: elapsed wall time is measured around the
    complete evaluator subprocess and case/family counts come from the
    immutable sidecar config.  In particular, a participant cannot print a
    zero runtime or claim extra cases to manufacture a speedup.
    """
    expected_case_count = max(0, int(expected_case_count or 0))
    family_count = max(0, int(family_count or 0))
    measured_runtime = _finite(host_runtime_seconds, minimum=0.0, maximum=1.0e12)
    result: dict[str, Any] = {
        "schema": "accelbench.public-result.v2",
        "profile": "public",
        "formal_status": "not_formal",
        "correct": False,
        "case_count": expected_case_count,
        "case_family_count": family_count,
        "unique_case_count": 0,
        "correct_case_count": 0,
        "deterministic_replay_passed": False,
        "runtime_seconds": measured_runtime,
        "baseline_runtime_seconds": None,
        "speedup": None,
        "public_correctness_reward": 0.0,
        "reward": 0.0,
        "error_category": None,
        "failure_reason": None,
        "hint": None,
        "submission_digest": digest,
    }
    if not isinstance(raw, dict):
        result["failure_reason"] = "public_evaluation_failed"
        result["error_category"] = "public_evaluation_failed"
        return result
    # ``admissible`` is a preflight/configuration signal, not a correctness
    # verdict.  A bare ``correct=true`` is likewise not a numerical receipt:
    # require a complete host-checkable coverage tuple before importing it.
    raw_correct = raw.get("correct") is True
    receipt_ok, receipt_error = _coverage_receipt(
        raw,
        expected_case_count=expected_case_count,
        expected_family_count=family_count,
        minimum_case_count=minimum_case_count,
        minimum_family_count=minimum_family_count,
        evaluation_class=evaluation_class,
        legacy_adapter=legacy_adapter,
    )
    result["correct"] = raw_correct and receipt_ok
    # Counts are immutable host metadata.  Keep only bounded diagnostics from
    # a complete receipt; never let a malformed/partial aggregate become a
    # passing result or inflate the configured workload.
    receipt_values = raw.get("semantic_receipt") if isinstance(raw.get("semantic_receipt"), dict) else raw
    for key in ("unique_case_count", "correct_case_count"):
        value = receipt_values.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 4096:
            result[key] = min(value, expected_case_count)
    if receipt_values.get("deterministic_replay_passed") is True:
        result["deterministic_replay_passed"] = True
    # Formal/certification state is host metadata, never source-evaluator or
    # participant output.  Public feedback from this standalone candidate is
    # always explicitly non-formal, even when a legacy evaluator uses a
    # ``certification_pending`` label for its own bookkeeping.
    result["formal_status"] = "not_formal"
    # A preflight/config validator is intentionally not a numerical
    # correctness oracle.  Preserve that distinction in the public response
    # instead of presenting an honest "not run" result as a failed solution.
    note = str(raw.get("metric_integrity_note") or "")
    preflight_only = (
        not result["correct"]
        and raw.get("admissible") is True
        and (evaluation_class == "config_validator" or "preflight_only" in note)
    )
    for key in ("error_category", "failure_reason"):
        value = raw.get(key)
        if isinstance(value, str):
            value = value.split(":", 1)[0]
            if not value:
                result[key] = None
            else:
                result[key] = value[:100] if re_safe(value) and value in SAFE_ERRORS else "public_evaluation_failed"
    hint = raw.get("hint")
    if isinstance(hint, str):
        normalized_hint = " ".join(hint.split())[:240]
        # Hints are optional diagnostics, never a free-form traceback or a
        # path/URL channel.  Restrict them to short scalar prose before it
        # crosses the public boundary; a source evaluator can still omit the
        # hint and retain the structured failure code.
        if normalized_hint and all(character.isalnum() or character in " _.,;()-" for character in normalized_hint):
            result["hint"] = normalized_hint
    result["public_correctness_reward"] = 1.0 if result["correct"] else 0.0
    # A source evaluator without a bound public workload is an unavailable
    # judge, never a passing zero-case task.  This keeps blocked/provenance
    # candidates honest while still allowing their package to be transported.
    if raw_correct and not receipt_ok:
        result["correct"] = False
        result["public_correctness_reward"] = 0.0
        result["failure_reason"] = receipt_error
        result["error_category"] = receipt_error
    if result["correct"] and expected_case_count <= 0:
        result["correct"] = False
        result["public_correctness_reward"] = 0.0
        result["failure_reason"] = "public_fixture_unavailable"
        result["error_category"] = "public_fixture_unavailable"
    if result["correct"]:
        # A successful source evaluator may carry an empty/default diagnostic;
        # never expose that as an error alongside a passing correctness gate.
        result["error_category"] = None
        result["failure_reason"] = None
    elif preflight_only:
        result["formal_status"] = "admissibility_only" if evaluation_class == "config_validator" else "preflight_only"
        result["error_category"] = "numerical_evaluator_unavailable"
        result["failure_reason"] = "numerical_evaluator_unavailable"
    elif not result["failure_reason"]:
        result["failure_reason"] = "correctness_mismatch"
        result["error_category"] = "correctness_mismatch"
    if result["case_family_count"] == 0 and family_count:
        result["case_family_count"] = max(0, int(family_count))
    if result["case_family_count"] == 0:
        # A number of source-authored public engines keep the family labels
        # on per-case rows but do not emit an aggregate field.  Derive the
        # aggregate from those host-generated rows so the sidecar feedback is
        # truthful rather than reporting ``0`` for a multi-family workload.
        inferred: set[str] = set()
        for key in ("cases", "rows", "reference_cases"):
            rows = raw.get(key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict):
                    family = row.get("family")
                    if isinstance(family, str) and family.strip():
                        inferred.add(family.strip())
        if inferred:
            result["case_family_count"] = min(len(inferred), 4096)
    return result


def re_safe(value: str) -> bool:
    return bool(value) and len(value) <= 120 and all(character.isalnum() or character in "._-" for character in value)


def evaluate(archive: Path, config_path: Path) -> dict[str, Any]:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    members = frozenset(config["members"])
    # archive_intake is generated with the same exact member set; this check
    # catches a stale config before any participant bytes are opened.
    if members != frozenset(['solver.py', 'build.sh', 'tensor_app.py', 'run_workflow.py', 'application/tucker_bridge.c', 'tapp/.github/workflows/cmake.yml', 'tapp/.gitignore', 'tapp/AUTHORS.md', 'tapp/CMakeLists.txt', 'tapp/LICENSE.md', 'tapp/README.md', 'tapp/api/CMakeLists.txt', 'tapp/api/include/tapp.h', 'tapp/api/include/tapp/attributes.h', 'tapp/api/include/tapp/datatype.h', 'tapp/api/include/tapp/error.h', 'tapp/api/include/tapp/executor.h', 'tapp/api/include/tapp/handle.h', 'tapp/api/include/tapp/product.h', 'tapp/api/include/tapp/status.h', 'tapp/api/include/tapp/tensor.h', 'tapp/api/include/tapp/util.h', 'tapp/cmake/tapp-config.cmake.in', 'tapp/examples/README.md', 'tapp/examples/driver/driver.c', 'tapp/examples/exercise_contraction/answers/exercise_contraction_answers.c', 'tapp/examples/exercise_contraction/exercise_contraction.c', 'tapp/examples/exercise_tucker/numpy_tucker/example_img.png', 'tapp/examples/exercise_tucker/numpy_tucker/exercise_tucker_numpy.py', 'tapp/examples/exercise_tucker/tapp_tucker/answers/example_img.png', 'tapp/examples/exercise_tucker/tapp_tucker/answers/exercise_tucker_answers.c', 'tapp/examples/exercise_tucker/tapp_tucker/answers/exercise_tucker_answers.h', 'tapp/examples/exercise_tucker/tapp_tucker/answers/exercise_tucker_tapp_answers.py', 'tapp/examples/exercise_tucker/tapp_tucker/example_img.png', 'tapp/examples/exercise_tucker/tapp_tucker/exercise_tucker.c', 'tapp/examples/exercise_tucker/tapp_tucker/exercise_tucker.h', 'tapp/examples/exercise_tucker/tapp_tucker/exercise_tucker_tapp.py', 'tapp/reference_implementation/CMakeLists.txt', 'tapp/reference_implementation/include/ref_impl.h', 'tapp/reference_implementation/src/error.c', 'tapp/reference_implementation/src/executor.c', 'tapp/reference_implementation/src/handle.c', 'tapp/reference_implementation/src/product.c', 'tapp/reference_implementation/src/tensor.c', 'tapp/reference_implementation/tblis_bindings/tblis_bind.cpp', 'tapp/reference_implementation/tblis_bindings/tblis_bind.h', 'tapp/test/consume/CMakeLists.txt', 'tapp/test/consume/smoke.c', 'tapp/test/demo.c', 'tapp/test/exercise.c', 'tapp/test/helpers.c', 'tapp/test/helpers.h', 'tapp/test/test.c', 'tapp/test/test.cpp', 'tapp/test/test.h', 'tapp/test/test.py']):
        return _sanitize({"failure_reason": "judge_contract_rejected"}, "")
    with tempfile.TemporaryDirectory(prefix="accelbench-public-") as temporary:
        root = Path(temporary)
        try:
            digest, extracted = extract_archive(archive, root / "submission")
        except ArchiveRejected as error:
            return _sanitize({"failure_reason": str(error)}, "")
        log_dir = root / "logs"
        log_dir.mkdir(mode=0o700)
        source_script = Path(config["source_script"])
        # Configs are intentionally relocatable: the package is assembled in
        # a staging directory and then moved into its final Harbor/Ceph
        # location. Resolve a relative source path against the runner/config
        # context rather than persisting a staging-time absolute path.
        if not source_script.is_absolute():
            source_script = config_path.parent / source_script
        # Never import a source evaluator from the image in place on the
        # generic path.  Legacy native judges commonly create
        # ``workspace``/build artifacts below their own source tree; a
        # request-private copy makes retries and concurrent submissions
        # independent and prevents stale state from changing correctness.
        # The explicit legacy replay helper performs that copy independently
        # for each replay, so it must receive the config-relative source path
        # rather than the temporary trusted copy created for the generic path.
        try:
            relative_source = source_script.relative_to(config_path.parent)
        except (ValueError, RuntimeError, OSError):
            return _sanitize({"failure_reason": "public_evaluation_unavailable"}, digest)
        legacy_replay = config.get("legacy_public_adapter") == "source_replay_v1"
        if not legacy_replay:
            trusted_root = root / "trusted"
            try:
                _copy_trusted_tree(config_path.parent / "repo", trusted_root / "repo")
            except (RuntimeError, OSError):
                return _sanitize({"failure_reason": "public_evaluation_unavailable"}, digest)
            source_script = trusted_root / relative_source
        raw: Any
        host_started = time.monotonic()
        if legacy_replay:
            # Legacy source evaluators are allowed through only this explicit
            # adapter.  It runs the trusted, digest-pinned tree twice and
            # synthesizes a semantic receipt from the immutable config; the
            # generic path below continues to reject bare ``correct=true``.
            raw = _legacy_public_replay(
                archive,
                extracted,
                log_dir,
                source_script,
                config,
                config_path,
            )
        else:
            try:
                module = _module(source_script)
                raw = _call_function(module, archive, extracted, log_dir, source_script, config)
            except Exception:
                try:
                    raw = _cli_fallback(source_script, archive, extracted, log_dir, config)
                except Exception:
                    raw = {"failure_reason": "public_evaluation_unavailable"}
        host_runtime = time.monotonic() - host_started
        case_count = int(config.get("public_case_count", 0) or 0)
        family_count = int(config.get("public_family_count", 0) or 0)
        minimum_case_count = int(config.get("minimum_public_case_count", 0) or 0)
        minimum_family_count = int(config.get("minimum_public_family_count", 0) or 0)
        return _sanitize(
            raw,
            digest,
            expected_case_count=case_count,
            family_count=family_count,
            minimum_case_count=minimum_case_count,
            minimum_family_count=minimum_family_count,
            evaluation_class=str(config.get("evaluation_class", config.get("mode", "native"))),
            host_runtime_seconds=host_runtime,
            legacy_adapter=config.get("legacy_public_adapter") == "source_replay_v1",
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("ACCELBENCH_PUBLIC_CONFIG", str(Path(__file__).with_name("config.json")))))
    args = parser.parse_args()
    try:
        result = evaluate(args.archive, args.config)
    except Exception:
        result = _sanitize({"failure_reason": "public_evaluation_failed"}, "")
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get("correct") else 1


if __name__ == "__main__":
    raise SystemExit(main())
