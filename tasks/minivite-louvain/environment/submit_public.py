"""Submit the complete editable source to the isolated public application judge."""
import argparse
import json
from pathlib import Path
import tarfile
import tempfile
import urllib.request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path, nargs='?', default=Path('/app/minivite'))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / 'submission.tar.gz'
        with tarfile.open(archive, 'w:gz', dereference=False) as handle:
            handle.add(args.source, arcname='minivite')
        data = archive.read_bytes()
    request = urllib.request.Request('http://public-judge:8080/submit', data=data,
                                     headers={'Content-Type': 'application/gzip'}, method='POST')
    with urllib.request.urlopen(request, timeout=3600) as response:
        result = json.load(response)
    print(json.dumps(result, indent=2))
    return 0 if result.get('correct') else 1


if __name__ == '__main__':
    raise SystemExit(main())
