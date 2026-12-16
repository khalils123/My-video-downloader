#!/usr/bin/env python3
"""Future authorized gate installation; --apply required. Never creates the gate."""
import fcntl
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

import requests
from prepare_maintenance_phases import CONFIG, SITE, private_config, gate_candidate


def digest(data):
    return hashlib.sha256(data).hexdigest()


def protected(path):
    for item in (path, *path.parents):
        metadata = item.lstat()
        if metadata.st_uid != 0 or metadata.st_mode & 0o022 or stat.S_ISLNK(metadata.st_mode):
            raise ValueError('Unprotected preparation state')


def atomic(path, content, mode):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.fastvideos-gate-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content); stream.flush(); os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        metadata = path.stat()
        os.chown(temporary, metadata.st_uid, metadata.st_gid)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def nginx_test():
    result = subprocess.run(['/usr/sbin/nginx', '-t'], capture_output=True, timeout=30)
    if result.returncode or b'conflicting server name' in result.stderr:
        raise ValueError('Nginx validation failed; output withheld')


def reload_nginx():
    subprocess.run(['systemctl', 'reload', 'nginx'], capture_output=True, check=True, timeout=30)


def health(settings):
    with requests.Session() as session:
        session.trust_env = False
        auth = tuple(settings['canary_auth'])
        for path in ('/healthz', '/tools/'):
            response = session.get('https://fastvideosdownloader.com' + path, auth=auth,
                                   allow_redirects=False, timeout=(3, 10))
            if response.status_code != 200:
                raise ValueError('Public route validation failed')
            if path == '/healthz' and response.json().get('status') != 'ok':
                raise ValueError('Health body validation failed')
            response.close()


@contextmanager
def maintenance_lock():
    settings = private_config()
    directory = Path(settings['gate']).parent
    protected(directory)
    descriptor = os.open(directory / '.hook.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'r+') as stream:
        metadata = os.fstat(stream.fileno())
        if metadata.st_uid != 0 or not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
            raise ValueError('Unsafe maintenance lock')
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def apply(state):
    if os.geteuid() != 0:
        raise ValueError('Root required')
    os.umask(0o077)
    protected(state)
    for name in ('summary.json', 'nginx-site.original', 'nginx-site.candidate'):
        protected(state / name)
    summary = json.loads((state / 'summary.json').read_bytes())
    if summary['status'] != 'PREPARATION_COMPLETE_REVIEW_REQUIRED':
        raise ValueError('Preparation incomplete')
    settings = private_config()
    gate = Path(settings['gate'])
    protected(gate.parent)
    if os.path.lexists(gate):
        raise ValueError('Gate must remain absent')
    descriptor = os.open(gate.parent / '.hook.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'r+') as lock:
        metadata = os.fstat(lock.fileno())
        if metadata.st_uid != 0 or not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
            raise ValueError('Unsafe maintenance lock')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = SITE.resolve(strict=True)
        protected(target)
        before = target.read_bytes()
        original = (state / 'nginx-site.original').read_bytes()
        candidate = (state / 'nginx-site.candidate').read_bytes()
        if (str(target) != summary['nginx']['resolved_target'] or before != original
                or digest(before) != summary['nginx']['original_sha256']
                or digest(candidate) != summary['nginx']['candidate_sha256']
                or candidate.decode() != gate_candidate(original.decode(), str(gate))):
            raise ValueError('Nginx target or candidate changed since preparation')
        health(settings)
        mode = stat.S_IMODE(target.stat().st_mode)
        changed, reloaded = False, False
        try:
            atomic(target, candidate, mode); changed = True
            nginx_test()
            if os.path.lexists(gate):
                raise ValueError('Gate appeared; refuse reload')
            reloaded = True  # Even a failed reload may have partly succeeded.
            reload_nginx()
            health(settings)
            print('INACTIVE_GATE_INSTALLED; maintenance remains off; workers unchanged')
        except Exception:
            if changed:
                if target.read_bytes() != candidate:
                    raise RuntimeError('ROLLBACK_BLOCKED: concurrent Nginx edit; inspect privately') from None
                atomic(target, original, mode)
                nginx_test()
                if reloaded:
                    reload_nginx()
                    health(settings)
                print('AUTOMATIC_ROLLBACK_COMPLETED; original site restored')
            raise


def rollback(state):
    if os.geteuid() != 0:
        raise ValueError('Root required')
    protected(state)
    for name in ('summary.json', 'nginx-site.original', 'nginx-site.candidate'):
        protected(state / name)
    summary = json.loads((state / 'summary.json').read_bytes())
    settings = private_config()
    if os.path.lexists(settings['gate']):
        raise ValueError('Do not remove gate wiring during active maintenance')
    target = SITE.resolve(strict=True); protected(target)
    original = (state / 'nginx-site.original').read_bytes()
    candidate = (state / 'nginx-site.candidate').read_bytes()
    if (str(target) != summary['nginx']['resolved_target'] or target.read_bytes() != candidate
            or digest(original) != summary['nginx']['original_sha256']):
        raise ValueError('Configuration changed since installation')
    mode = stat.S_IMODE(target.stat().st_mode)
    atomic(target, original, mode)
    try:
        nginx_test(); reload_nginx(); health(settings)
    except Exception:
        # Preserve the last working inactive-gate configuration if restoring
        # the original cannot be validated. Never overwrite concurrent edits.
        if target.read_bytes() != original:
            raise RuntimeError('ROLLBACK_BLOCKED: concurrent edit') from None
        atomic(target, candidate, mode)
        nginx_test(); reload_nginx()
        raise
    print('INACTIVE_GATE_ROLLED_BACK; original site restored; backup retained')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in ('--apply', '--rollback'):
            raise ValueError('Explicit --apply STATE required after separate authorization')
        if sys.argv[1] == '--rollback':
            with maintenance_lock():
                rollback(Path(sys.argv[2]))
        else:
            apply(Path(sys.argv[2]))
    except Exception as error:
        print('Inactive gate installation refused/failed: ' + type(error).__name__)
        raise SystemExit(1)
