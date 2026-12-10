"""Submit the complete editable source to the isolated public application judge."""
import argparse
import json
from pathlib import Path
import tarfile
import tempfile
import urllib.request
import urllib.error
import time
from source_intake import snapshot


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path, nargs='?', default=Path('/app/datalife'))
    parser.add_argument('--check-only', action='store_true',
                        help='Validate the exact final source tree without contacting the public judge')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='source-preflight-') as temporary:
        checked = Path(temporary) / 'checked-source'
        try:
            inventory = snapshot(args.source, checked)
        except (ValueError, OSError) as error:
            failure = str(error) if isinstance(error, ValueError) else 'source_read_failed'
            result = {'source_preflight_passed': False, 'failure_reason': failure,
                      'relative_path': getattr(error, 'relative_path', '.')}
            if isinstance(error, OSError):
                result['errno'] = error.errno
            print(json.dumps(result, indent=2))
            return 2
        if args.check_only:
            print(json.dumps({'source_preflight_passed': True,
                              'source_inventory': inventory,
                              'public_evaluation_performed': False}, indent=2))
            return 0
        archive = Path(temporary) / 'submission.tar.gz'
        with tarfile.open(archive, 'w:gz', dereference=False) as handle:
            # No filtering: submit exactly the validated snapshot. Omit only the
            # synthetic archive root so MAX_FILES counts match snapshot intake.
            for member in sorted(checked.iterdir()):
                handle.add(member, arcname='datalife' + '/' + member.name)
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
