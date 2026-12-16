#!/usr/bin/env python3
"""Build a deterministic public-code-only administrator packet."""
import gzip
import hashlib
import io
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]
FILES = ['prepare_maintenance_phases.py', 'install_prepared_gate.py',
         'apply_worker_cpu_pilot.py', 'observe_legacy_drain.py', 'record_public_access.py']


def build():
    files = {name: (ROOT / 'scripts' / name).read_bytes() for name in FILES}
    files['RUNBOOK.md'] = (ROOT / 'docs/MAINTENANCE-PHASES.md').read_bytes()
    files['SHA256SUMS'] = ''.join(hashlib.sha256(data).hexdigest() + '  ' + name + '\n'
                                 for name, data in sorted(files.items())).encode()
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode='wb', mtime=0, filename='') as zipped:
        with tarfile.open(fileobj=zipped, mode='w') as archive:
            for name, data in sorted(files.items()):
                item = tarfile.TarInfo(name)
                item.size = len(data); item.mode = 0o600; item.mtime = 0
                archive.addfile(item, io.BytesIO(data))
    target = ROOT / 'deploy/maintenance-phase-kit.tar.gz'
    target.write_bytes(output.getvalue())
    print(hashlib.sha256(output.getvalue()).hexdigest(), target.name)


if __name__ == '__main__':
    build()
