"""Submit the complete ICON source tree to the public judge sidecar."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tarfile
import tempfile
import time
import urllib.error
import urllib.request


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, nargs="?", default=Path("/app/icon"))
    arguments = parser.parse_args()
    required = (
        "src/drivers/icon.f90",
        "src/atm_dyn_iconam/mo_nh_stepping.f90",
        "config/generic/gcc",
        "build_application.sh",
        "legacy_solver.py",
    )
    if any(not (arguments.source / name).is_file() for name in required):
        raise SystemExit("complete_source_tree_required")
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / "submission.tar.gz"
        with tarfile.open(archive, "w:gz", dereference=False) as handle:
            handle.add(arguments.source, arcname="icon")
        data = archive.read_bytes()
    if len(data) > 128 * 1024**2:
        raise SystemExit("source_archive_too_large")
    request = urllib.request.Request(
        "http://public-judge:8080/submit",
        data=data,
        headers={"Content-Type": "application/gzip"},
        method="POST",
    )
    deadline = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(request, timeout=3600) as response:
                result = json.load(response)
            break
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as error:
            if not isinstance(error.reason, ConnectionRefusedError) or time.monotonic() >= deadline:
                raise
            time.sleep(0.5)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result.get("correct") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
