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
    parser.add_argument('source', type=Path, nargs='?', default=Path('/app/mpas'))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / 'submission.tar.gz'
        with tarfile.open(archive, 'w:gz', dereference=False) as handle:
            def source_member(member):
                parts=Path(member.name).parts[1:]
                if any(part in {'__pycache__', '.git'} for part in parts) or Path(member.name).suffix in {'.o', '.mod', '.a', '.so', '.pyc'}:
                    return None
                if member.issym() or member.islnk():
                    return None
                if member.isfile():
                    with args.source.joinpath(*parts).open('rb') as stream:
                        if stream.read(8).startswith((b'\x7fELF',b'!<arch>\n',b'!<thin>\n')):return None
                return member
            handle.add(args.source, arcname='mpas', filter=source_member)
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
