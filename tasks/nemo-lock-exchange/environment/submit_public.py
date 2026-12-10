"""Submit the complete NEMO source tree to the public sidecar."""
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
    parser.add_argument("source", type=Path, nargs="?", default=Path("/app/nemo"))
    arguments = parser.parse_args()
    required = ("makenemo", "src/OCE/stpctl.F90", "build_application.sh", "arch/arch-accelbench_gfortran.fcm", "legacy_solver.F90")
    if any(not (arguments.source / name).is_file() for name in required):
        raise SystemExit("complete_source_tree_required")
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / "submission.tar.gz"
        # The normalized upstream tree contains ordinary files that may still
        # share an inode.  The public intake intentionally accepts only
        # directories and regular-file members, so materialize both symlinks
        # and hard links as independent regular files in the submission.
        with tarfile.open(archive, "w:gz", dereference=True) as output:
            output.add(arguments.source, arcname="nemo")
        data = archive.read_bytes()
    if len(data) > 256 * 1024**2:
        raise SystemExit("source_archive_too_large")
    request = urllib.request.Request("http://public-judge:8080/submit", data=data, headers={"Content-Type": "application/gzip"}, method="POST")
    deadline = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(request, timeout=7200) as response:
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
