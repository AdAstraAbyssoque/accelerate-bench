#!/usr/bin/env python3
"""Fetch exact official assets into a cache, optionally fill a derivative staging tree.

No credentials, source edits, existing-file overwrites, or score changes.
Use --offline with a populated cache to verify hydration without network access.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import tarfile
import urllib.request

DEFAULT_ASSETS = [
    {
        'asset_id': 'adult-a9a',
        'upstream_url': 'https://www.csie.ntu.edu.tw/~cjlin/libsvmtools/datasets/binary/a9a',
        'download_sha256': 'f5d5ffd8d865ff41328e7ee043e4b020816914ff6843ff15b98905ddbedce906',
        'download_size_bytes': 2329875,
        'archive_member': None,
        'payload_sha256': 'f5d5ffd8d865ff41328e7ee043e4b020816914ff6843ff15b98905ddbedce906',
        'payload_size_bytes': 2329875,
        'canonical_paths': [
            'thundersvm-train-predict/environment/public-judge/data/a9a',
            'thundersvm-train-predict/tests/data/a9a',
        ],
    },
    {
        'asset_id': 'adult-a9a-t',
        'upstream_url': 'https://www.csie.ntu.edu.tw/~cjlin/libsvmtools/datasets/binary/a9a.t',
        'download_sha256': '1f448a153f0320399a7e40836eb207655b0bde0f21fc941cc472193daa9f5de9',
        'download_size_bytes': 1164628,
        'archive_member': None,
        'payload_sha256': '1f448a153f0320399a7e40836eb207655b0bde0f21fc941cc472193daa9f5de9',
        'payload_size_bytes': 1164628,
        'canonical_paths': [
            'thundersvm-train-predict/environment/public-judge/data/a9a.t',
            'thundersvm-train-predict/tests/data/a9a.t',
        ],
    },
    {
        'asset_id': 'mpas-x1-10242',
        'upstream_url': 'https://www2.mmm.ucar.edu/projects/mpas/atmosphere_meshes/x1.10242.tar.gz',
        'download_sha256': '4dde31932bc45aaf467e2717d17ec8e5e54d73c3ebbeea027087bfdb8b98ab56',
        'download_size_bytes': 6321104,
        'archive_member': 'x1.10242.grid.nc',
        'payload_sha256': '729a77fddd829ad5206661a9478d8473454552e3b3c5a1af768f4128e188295c',
        'payload_size_bytes': 14014372,
        'canonical_paths': [
            'mpas-atmosphere-restart/environment/data/x1.10242.grid.nc',
            'mpas-atmosphere-restart/environment/public-judge/data/x1.10242.grid.nc',
            'mpas-atmosphere-restart/tests/data/x1.10242.grid.nc',
        ],
    },
    {
        'asset_id': 'icon-grid-0013',
        'upstream_url': 'http://icon-downloads.mpimet.mpg.de/grids/public/mpim/0013/icon_grid_0013_R02B04_G.nc',
        'download_sha256': '31821695d5d98c1c5a1d77c4d07deccf579f92e9127c89cdd300a2343e57db51',
        'download_size_bytes': 17889372,
        'archive_member': None,
        'payload_sha256': '31821695d5d98c1c5a1d77c4d07deccf579f92e9127c89cdd300a2343e57db51',
        'payload_size_bytes': 17889372,
        'canonical_paths': [
            'icon-atmosphere-checkpoint/environment/public-judge/grid.nc',
            'icon-atmosphere-checkpoint/tests/grid.nc',
        ],
    },
]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, help='Optional JSON manifest overriding built-in official asset definitions')
    parser.add_argument('--cache', required=True, type=Path)
    parser.add_argument('--hydrate', type=Path, help='Optional derivative task-source root; existing files must match and are not overwritten')
    parser.add_argument('--only', action='append', help='Asset ID; repeat for multiple assets; default all')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    assets = json.loads(args.manifest.read_text())['assets'] if args.manifest else DEFAULT_ASSETS
    if args.only:
        if set(args.only) - {a['asset_id'] for a in assets}:
            parser.error('Unknown asset ID')
        assets = [a for a in assets if a['asset_id'] in args.only]
    args.cache.mkdir(parents=True, exist_ok=True)
    staging = None
    if args.hydrate:
        args.hydrate.mkdir(parents=True, exist_ok=True)
        staging = args.hydrate.resolve()
    receipt = []
    for asset in assets:
        blob = args.cache / asset['payload_sha256']
        if blob.exists():
            payload = blob.read_bytes()
        else:
            if args.offline:
                parser.error('Offline cache missing asset: ' + asset['asset_id'])
            with urllib.request.urlopen(asset['upstream_url'], timeout=90) as response:
                raw = response.read()
            if len(raw) != asset['download_size_bytes'] or sha(raw) != asset['download_sha256']:
                raise ValueError('Official download no longer matches frozen identity: ' + asset['asset_id'])
            if asset['archive_member']:
                with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
                    member = archive.getmember(asset['archive_member'])
                    if not member.isfile():
                        raise ValueError('Expected regular archive member')
                    payload = archive.extractfile(member).read()
            else:
                payload = raw
        if len(payload) != asset['payload_size_bytes'] or sha(payload) != asset['payload_sha256']:
            raise ValueError('Payload does not match frozen source: ' + asset['asset_id'])
        if not blob.exists():
            with blob.open('xb') as output:
                output.write(payload)
        hydrated = []
        if staging:
            for relative in asset['canonical_paths']:
                rel = PurePosixPath(relative)
                if rel.is_absolute() or '..' in rel.parts:
                    raise ValueError('Unsafe manifest path')
                dest = staging.joinpath(*rel.parts)
                if dest.is_symlink() or not dest.resolve().is_relative_to(staging):
                    raise ValueError('Escaping or symlink destination')
                if dest.exists():
                    if not dest.is_file() or sha(dest.read_bytes()) != asset['payload_sha256']:
                        raise ValueError('Existing staging file differs; refusing overwrite: ' + relative)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with dest.open('xb') as output:
                        output.write(payload)
                hydrated.append(relative)
        receipt.append({'asset_id': asset['asset_id'], 'sha256': asset['payload_sha256'],
                        'bytes': len(payload), 'hydrated_paths': hydrated, 'verified': True})
    print(json.dumps({'schema': 'acceleratebench.data-hydration.v1', 'offline': args.offline,
                      'source_files_overwritten': False, 'assets': receipt}, indent=2))


if __name__ == '__main__':
    main()
