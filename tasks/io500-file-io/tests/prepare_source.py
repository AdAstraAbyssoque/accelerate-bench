"""Expose fresh IOR payload signatures and retain data for independent checks.

All twelve IO500 phases remain enabled. Only final IOR file cleanup is deferred
to the verifier, after it has inspected every byte. mdtest deletion is unchanged.
"""
from pathlib import Path
import sys


def prepare(root):
    # The pristine IOR archive contains one Docker-test convenience symlink.
    # Materialize its identical contents before creating participant sources;
    # submitted archives themselves continue to reject all symlinks.
    link=root/'build/ior/testing/docker/centos6/run-test.sh'
    if link.is_symlink():
        target=link.resolve(strict=True)
        if not target.is_relative_to(root.resolve()):
            raise ValueError('upstream_link_outside_source')
        data=target.read_bytes();mode=target.stat().st_mode & 0o777
        link.unlink();link.write_bytes(data);link.chmod(mode)
    for kind, default in [('easy', '271'), ('hard', '27')]:
        path = root / 'src' / ('phase_ior_' + kind + '.c')
        source = path.read_text()
        if 'IO500_APPLICATION_SIGNATURE' in source:
            continue
        source = '#include <stdlib.h>\n' + source
        old = 'static void cleanup(void){'
        assert source.count(old) == 1
        source = source.replace(old, old + '\n  if (getenv("IO500_APPLICATION_RETAIN")) return;')
        old = 'u_argv_push(argv, "' + default + '");'
        assert source.count(old) == 1
        source = source.replace(old, 'u_argv_push(argv, getenv("IO500_APPLICATION_SIGNATURE") ? getenv("IO500_APPLICATION_SIGNATURE") : "' + default + '");')
        path.write_text(source)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
