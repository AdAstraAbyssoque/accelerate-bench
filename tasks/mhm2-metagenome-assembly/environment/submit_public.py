"""Send the complete editable MHM2 source to the isolated public judge."""
import argparse
import json
from pathlib import Path
import tarfile
import tempfile
import urllib.request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path, nargs='?', default=Path('/app/mhm2'))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / 'submission.tar.gz'
        with tarfile.open(archive, 'w:gz', dereference=False) as handle:
            handle.add(args.source, arcname='mhm2',
                       filter=lambda member: None if any(part in {'.build', 'build', '.git', '__pycache__'}
                                                         for part in Path(member.name).parts) else member)
        data = archive.read_bytes()
    request = urllib.request.Request('http://public-judge:8080/submit', data=data,
                                     headers={'Content-Type': 'application/gzip'}, method='POST')
    with urllib.request.urlopen(request, timeout=7200) as response:
        result = json.load(response)
    print(json.dumps(result, indent=2))
    return 0 if result.get('correct') else 1


if __name__ == '__main__':
    raise SystemExit(main())

