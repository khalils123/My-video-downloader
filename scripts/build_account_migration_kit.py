#!/usr/bin/env python3
"""Build the small public-source operator bundle; never includes production files."""
import argparse
import gzip
import hashlib
import io
from pathlib import Path
import tarfile

FILES = ('migrate_service_account.py', 'account_migration_ready.py', 'pause_media_cleanup.py',
         'vidapp_private_canary.py', 'vidapp_release_hooks.py')


def build(output):
    source = Path(__file__).resolve().parent
    payload = {}
    for name in FILES:
        path = source / name
        if path.is_symlink():
            raise ValueError('Source symlinks are not accepted')
        payload[name] = path.read_bytes()
    payload['SHA256SUMS'] = ''.join(hashlib.sha256(value).hexdigest() + '  ' + name + '\n'
                                  for name, value in payload.items()).encode()
    with output.open('xb') as raw:
        with gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode='w') as archive:
                for name, value in payload.items():
                    entry = tarfile.TarInfo('account-migration/' + name)
                    entry.size = len(value)
                    entry.mode = 0o600
                    archive.addfile(entry, io.BytesIO(value))
    return hashlib.sha256(output.read_bytes()).hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(build(args.output))
