#!/usr/bin/env python3
"""Package only public recovery tooling/docs; no app data, environments or backups."""
import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import tarfile

FILES = (
    'scripts/recovery_kit.py', 'scripts/worker_budget.py',
    'docs/ADMINISTRATOR-RUNBOOK.md', 'docs/OFF-HOST-RESTORE.md',
    'docs/RELEASE-CHECKPOINT-2026-12-12.md', 'docs/ROLLBACK.md',
)


def build(repository, output):
    revision = subprocess.check_output(['git', '-C', str(repository), 'rev-parse', 'HEAD'], text=True).strip()
    if subprocess.check_output(['git', '-C', str(repository), 'status', '--porcelain'], text=True).strip():
        raise ValueError('Build from a clean committed checkout')
    payload = {}
    for name in FILES:
        path = repository / name
        if path.is_symlink():
            raise ValueError('Kit inputs must not be symlinks')
        payload[name] = subprocess.check_output(['git', '-C', str(repository), 'show', f'{revision}:{name}'])
    payload['REVISION'] = (revision + '\n').encode()
    payload['SHA256SUMS'] = ''.join(
        hashlib.sha256(data).hexdigest() + '  ' + name + '\n'
        for name, data in payload.items()).encode()
    with output.open('xb') as raw:
        with tarfile.open(fileobj=raw, mode='w:gz') as archive:
            for name, data in payload.items():
                member = tarfile.TarInfo('fastvideos-recovery-kit/' + name)
                member.size = len(data)
                member.mode = 0o600
                archive.addfile(member, io.BytesIO(data))
    return hashlib.sha256(output.read_bytes()).hexdigest()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    print(build(Path(__file__).resolve().parents[1], args.output))
