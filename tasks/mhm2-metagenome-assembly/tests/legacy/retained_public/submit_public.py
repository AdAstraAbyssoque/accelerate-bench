#!/usr/bin/env python3
"""Archive-only public entry point for the MHM2 CPU hash task."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))



def _load_local_runtime() -> Any:
    """Load the task runtime by path, not through a shared short name."""

    spec = importlib.util.spec_from_file_location(
        'accelbench_mhm2_public_native_runtime',
        SCRIPT_DIR / 'native_runtime.py',
    )
    if spec is None or spec.loader is None:
        raise RuntimeError('native_runtime_unavailable')
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get('accelbench_mhm2_public_native_runtime')
    sys.modules['accelbench_mhm2_public_native_runtime'] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            sys.modules.pop('accelbench_mhm2_public_native_runtime', None)
        else:
            sys.modules['accelbench_mhm2_public_native_runtime'] = previous
        raise
    return module


submit_public = _load_local_runtime().submit_public


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            descriptor = -1
            json.dump(payload, handle, sort_keys=True, allow_nan=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        with suppress(OSError):
            os.unlink(temporary)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('solution_archive', type=Path)
    parser.add_argument('result_json', nargs='?', type=Path)
    parser.add_argument('--json', dest='json_path', type=Path)
    args = parser.parse_args()
    result = submit_public(args.solution_archive)
    destination = args.result_json or args.json_path
    if destination is not None:
        _write_json(destination, result)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get('admissible') is True and result.get('correct') is True else 1


if __name__ == '__main__':
    raise SystemExit(main())
