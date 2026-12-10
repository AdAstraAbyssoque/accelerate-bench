"""Submit the complete editable source to the isolated public application judge."""
import argparse
import json
from pathlib import Path
import tarfile
import tempfile
import urllib.request
import urllib.error
import time
import errno


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path, nargs='?', default=Path('/app/shengbte'))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / 'submission.tar.gz'
        with tarfile.open(archive, 'w:gz', dereference=False) as handle:
            handle.add(args.source, arcname='shengbte', filter=lambda member: None if any(part in {'ShengBTE', '__pycache__', '.git'} for part in Path(member.name).parts[1:]) else (None if Path(member.name).suffix in {'.o', '.mod'} else member))
        data = archive.read_bytes()
    request = urllib.request.Request('http://public-judge:8080/submit', data=data,
                                     headers={'Content-Type': 'application/gzip'}, method='POST')
    deadline=time.monotonic()+30
    while True:
        try:
            with urllib.request.urlopen(request, timeout=12000) as response:
                result=json.load(response)
            break
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as exc:
            # Connection refusal means no request was accepted. Never replay an
            # HTTP error, a timeout, or a connection lost after acceptance.
            if not isinstance(exc.reason,ConnectionRefusedError) or time.monotonic()>=deadline:
                raise
            time.sleep(.5)
    print(json.dumps(result, indent=2))
    return 0 if result.get('correct') else 1


if __name__ == '__main__':
    raise SystemExit(main())
