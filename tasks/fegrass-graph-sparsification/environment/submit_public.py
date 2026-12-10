"""Submit the complete six-file source tree to the public sidecar."""
import argparse
import json
from pathlib import Path
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

from source_intake import snapshot


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, nargs="?", default=Path("/app/sparsify"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "sparsify"
        try:
            snapshot(args.source, source)
        except (ValueError, OSError) as error:
            raise SystemExit(str(error)) from error
        archive = Path(temporary) / "submission.tar.gz"
        with tarfile.open(archive, "w:gz", dereference=False) as handle:
            handle.add(source, arcname="sparsify")
        data = archive.read_bytes()
    request = urllib.request.Request(
        "http://public-judge:8080/submit",
        data=data,
        headers={"Content-Type": "application/gzip"},
        method="POST",
    )
    deadline = time.monotonic() + 30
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
