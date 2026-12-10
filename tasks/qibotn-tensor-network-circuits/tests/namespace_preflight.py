"""Fail before scoring if the required source-runner isolation cannot start."""
import json
import pathlib
import subprocess
import sys

command = [
    '/usr/bin/setpriv', '--reuid=65534', '--regid=65534', '--clear-groups',
    '--no-new-privs', '--pdeathsig=KILL', '--', '/usr/bin/unshare',
    '--user', '--map-root-user', '--pid', '--fork', '--kill-child', '--net',
    '--', '/usr/bin/true',
]
try:
    result = subprocess.run(command, capture_output=True, timeout=15)
    available = result.returncode == 0
    error = result.stderr.decode(errors='replace')[-65536:]
except (OSError, subprocess.TimeoutExpired) as exc:
    available, error = False, repr(exc)
root = pathlib.Path('/logs/verifier')
root.mkdir(parents=True, exist_ok=True)
path = root/'namespace-preflight.json'
path.write_text(json.dumps({'available': available, 'stderr': error,
                            'command': command}, indent=2)+'\n')
path.chmod(0o600)
if not available:
    (root/'metrics.json').write_text(json.dumps({
        'correct': False, 'reward': 0.0,
        'failure_reason': 'verifier_namespace_unavailable',
        'verifier_infrastructure_failure': True,
    })+'\n')
    sys.exit(1)
