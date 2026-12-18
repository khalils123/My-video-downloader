#!/usr/bin/env python3
"""Offline, non-root backup verifier/extractor. Never starts restored code/services."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import tarfile


def digest(path):
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
        return digest.hexdigest()


def checked_name(name):
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or not p.parts or '\\' in name:
        raise ValueError('Unsafe archive or manifest path')
    return p


def verify_bundle(source, trusted_digest):
    sums = source / 'SHA256SUMS'
    if not re.fullmatch('[a-f0-9]{64}', trusted_digest) or sums.is_symlink() or digest(sums) != trusted_digest:
        raise ValueError('Trusted SHA256SUMS digest mismatch')
    names = set()
    for line in sums.read_text().splitlines():
        match = re.fullmatch(r'([a-f0-9]{64})  ([A-Za-z0-9_.-]+)', line)
        if not match or match[2] in ('.', '..') or match[2] in names:
            raise ValueError('Invalid or duplicate checksum entry')
        name = match[2]
        path = source / name
        if path.is_symlink() or not path.is_file() or digest(path) != match[1]:
            raise ValueError('Artifact checksum mismatch')
        names.add(name)
    if not {'manifest.json', 'files.tar.gz'} <= names:
        raise ValueError('Missing required checksums')
    report = json.loads((source / 'manifest.json').read_text())
    if report.get('status') != 'VERIFIED_FOR_LISTED_PATHS' or report.get('issues'):
        raise ValueError('Backup inventory is incomplete')
    for item in report.get('redis_snapshots', []):
        if item['file'] not in names:
            raise ValueError('Redis artifact missing from checksums')
    return report


def extract(source, destination, max_bytes, max_members):
    """Two passes; reject special files/traversal, inventory links without creating them."""
    total = 0
    names = set()
    links = []
    with tarfile.open(source, 'r:gz') as archive:
        for member in archive:
            name = checked_name(member.name)
            if name.parts[0] != 'filesystem' or str(name) in names:
                raise ValueError('Unexpected archive layout or duplicate member')
            names.add(str(name))
            if len(names) > max_members:
                raise ValueError('Archive member limit exceeded')
            if member.issym() or member.islnk():
                links.append({'path': member.name, 'target': member.linkname})
            elif not (member.isfile() or member.isdir()):
                raise ValueError('Special archive member refused')
            total += member.size
            if total > max_bytes:
                raise ValueError('Expanded archive size limit exceeded')
    if shutil.disk_usage(destination.parent).free < total + 1024**3:
        raise ValueError('Insufficient extraction space plus 1 GiB reserve')
    destination.mkdir(mode=0o700)  # Never overwrite or reuse an existing destination.
    with tarfile.open(source, 'r:gz') as archive:
        for member in archive:
            if member.issym() or member.islnk():
                continue
            target = destination.joinpath(*checked_name(member.name).parts)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if member.isdir():
                target.mkdir(exist_ok=True, mode=0o700)
            else:
                with archive.extractfile(member) as src, target.open('xb') as out:
                    shutil.copyfileobj(src, out, 1024**2)
                target.chmod(0o600)  # No archived owner, setuid or executable bits.
    return links


def validate_sqlite(root, snapshots):
    for name in snapshots:
        relative = checked_name('filesystem/' + name.lstrip('/'))
        database = root.joinpath(*relative.parts)
        if not database.is_file() or database.is_symlink():
            raise ValueError('SQLite snapshot missing')
        connection = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)
        try:
            if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('SQLite integrity check failed')
        finally:
            connection.close()


def recover(source, destination, trusted_digest, max_bytes, max_members, checker):
    if os.geteuid() == 0:
        raise ValueError('Run as a dedicated unprivileged recovery account')
    if source.is_symlink() or not source.is_dir() or source.stat().st_uid != os.geteuid() or source.stat().st_mode & 0o077:
        raise ValueError('Incoming directory must be private and owned by this account')
    if destination.exists() or destination.is_symlink():
        raise ValueError('Destination must not exist')
    if destination.parent.stat().st_uid != os.geteuid() or destination.parent.stat().st_mode & 0o077:
        raise ValueError('Destination parent must be private and owned by this account')
    report = verify_bundle(source, trusted_digest)
    if report.get('redis_snapshots') and not shutil.which(checker):
        raise ValueError('Install a version-compatible redis-check-rdb first')
    for item in report.get('redis_snapshots', []):
        subprocess.run([checker, str(source / item['file'])], check=True, timeout=300,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    links = extract(source / 'files.tar.gz', destination, max_bytes, max_members)
    validate_sqlite(destination, report.get('sqlite_snapshots', []))
    evidence = {'status': 'EXTRACTED_AND_CHECKED_NOT_APPLICATION_RESTORED',
                'sqlite_checked': len(report.get('sqlite_snapshots', [])),
                'redis_checked': len(report.get('redis_snapshots', [])),
                'links_not_restored': links,
                'external_symlinks': report.get('external_symlinks', [])}
    (destination / 'recovery-evidence.json').write_text(json.dumps(evidence, indent=2) + '\n')
    return evidence


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--incoming', type=Path, required=True)
    p.add_argument('--destination', type=Path, required=True)
    p.add_argument('--trusted-sums-sha256', required=True)
    p.add_argument('--max-expanded-gib', type=int, default=50)
    p.add_argument('--max-members', type=int, default=200000)
    p.add_argument('--redis-checker', default='redis-check-rdb')
    args = p.parse_args()
    os.umask(0o077)
    try:
        if args.max_expanded_gib <= 0 or args.max_members <= 0:
            raise ValueError('Limits must be positive')
        evidence = recover(args.incoming.absolute(), args.destination.absolute(), args.trusted_sums_sha256,
                           args.max_expanded_gib * 1024**3, args.max_members, args.redis_checker)
        print(evidence['status'])
        print('Private link mappings and coverage gaps require operator review before application recovery.')
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, sqlite3.Error, subprocess.SubprocessError) as error:
        print('Recovery stopped:', type(error).__name__)
        print('Keep originals and any partial destination for private diagnosis; use a new destination on retry.')
        raise SystemExit(1)


if __name__ == '__main__':
    main()
