import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from scripts import recovery_kit as kit
from scripts.worker_budget import budget


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.incoming = self.root / 'incoming'
        self.incoming.mkdir(mode=0o700)
        self.destination = self.root / 'restored'

    def bundle(self, members=None):
        db = self.root / 'fixture.db'
        with sqlite3.connect(db) as conn:
            conn.execute('create table fixture (value text)')
            conn.execute("insert into fixture values ('permitted synthetic fixture')")
        with tarfile.open(self.incoming / 'files.tar.gz', 'w:gz') as archive:
            archive.add(db, arcname='filesystem/var/lib/fixture.db')
            for name, kind, value in members or []:
                member = tarfile.TarInfo(name)
                if kind == 'link':
                    member.type = tarfile.SYMTYPE
                    member.linkname = value
                    archive.addfile(member)
                else:
                    member.size = len(value)
                    archive.addfile(member, io.BytesIO(value))
        report = {'status': 'VERIFIED_FOR_LISTED_PATHS', 'issues': [],
                  'sqlite_snapshots': ['/var/lib/fixture.db'], 'redis_snapshots': []}
        (self.incoming / 'manifest.json').write_text(json.dumps(report))
        (self.incoming / 'SHA256SUMS').write_text(''.join(
            kit.digest(self.incoming / name) + '  ' + name + '\n'
            for name in ('files.tar.gz', 'manifest.json')))
        return kit.digest(self.incoming / 'SHA256SUMS')

    def run_recovery(self, digest):
        return kit.recover(self.incoming, self.destination, digest, 1024**3, 100, 'redis-check-rdb')

    def test_real_sqlite_restore_and_no_link_creation(self):
        digest = self.bundle([('filesystem/venv/python', 'link', '/usr/bin/python3')])
        result = self.run_recovery(digest)
        self.assertEqual(result['sqlite_checked'], 1)
        self.assertEqual(len(result['links_not_restored']), 1)
        self.assertFalse((self.destination / 'filesystem/venv/python').exists())
        self.assertEqual((self.destination / 'filesystem/var/lib/fixture.db').stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.run_recovery(digest)

    def test_untrusted_manifest_rejected(self):
        self.bundle()
        with self.assertRaises(ValueError):
            self.run_recovery('0' * 64)
        self.assertFalse(self.destination.exists())

    def test_corrupt_payload_rejected_before_extraction(self):
        digest = self.bundle()
        with (self.incoming / 'files.tar.gz').open('ab') as out:
            out.write(b'tamper')
        with self.assertRaises(ValueError):
            self.run_recovery(digest)
        self.assertFalse(self.destination.exists())

    def test_traversal_refused_before_destination_created(self):
        digest = self.bundle([('filesystem/../../escape', 'file', b'bad')])
        with self.assertRaises(ValueError):
            self.run_recovery(digest)
        self.assertFalse(self.destination.exists())

    def test_expansion_budget(self):
        self.bundle()
        with self.assertRaises(ValueError):
            kit.extract(self.incoming / 'files.tar.gz', self.destination, 1, 100)
        self.assertFalse(self.destination.exists())

    def test_root_refused(self):
        digest = self.bundle()
        with patch.object(os, 'geteuid', return_value=0), self.assertRaises(ValueError):
            self.run_recovery(digest)

    def test_symlink_artifact_refused(self):
        digest = self.bundle()
        original = self.incoming / 'files.tar.gz'
        moved = self.root / 'moved'
        original.rename(moved)
        original.symlink_to(moved)
        with self.assertRaises(ValueError):
            self.run_recovery(digest)

    def test_budget_preserves_web_reserve(self):
        self.assertEqual(budget(4, 8192)['memory_max_mib'], 4096)
        self.assertEqual(budget(2, 6144)['cpu_quota_percent'], 100)
        for cpus, memory in ((1, 8192), (4, 4096)):
            with self.assertRaises(ValueError):
                budget(cpus, memory)

    def test_duplicate_member_refused(self):
        digest = self.bundle([('filesystem/var/lib/fixture.db', 'file', b'bad')])
        with self.assertRaises(ValueError):
            self.run_recovery(digest)
        self.assertFalse(self.destination.exists())

    def test_redis_checker_failure_is_not_success(self):
        import subprocess
        digest = self.bundle()
        with patch.object(kit, 'verify_bundle', return_value={'redis_snapshots': [{'file': 'fixture.rdb'}]}), \
             patch.object(kit.shutil, 'which', return_value='/fixture/checker'), \
             patch.object(kit.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'checker')):
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_recovery(digest)
        self.assertFalse(self.destination.exists())

    def test_packager_allowlist_and_dirty_checkout_refusal(self):
        import subprocess
        from scripts.build_recovery_kit import build, FILES
        repo = self.root / 'repo'
        repo.mkdir()
        for name in FILES:
            path = repo / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text('public fixture\n')
        (repo / '.env').write_text('FAKE_SECRET=must-not-be-packaged\n')
        def git(*args):
            return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True)
        git('init')
        git('config', 'user.email', 'fixture@example.invalid')
        git('config', 'user.name', 'Fixture')
        git('add', '.')
        git('commit', '-m', 'fixture')
        output = self.root / 'kit.tar.gz'
        digest = build(repo, output)
        self.assertEqual(digest, kit.digest(output))
        with tarfile.open(output) as archive:
            self.assertNotIn('fastvideos-recovery-kit/.env', archive.getnames())
            self.assertEqual(len(archive.getnames()), len(FILES) + 2)
        with self.assertRaises(FileExistsError):
            build(repo, output)
        (repo / FILES[0]).write_text('changed\n')
        with self.assertRaises(ValueError):
            build(repo, self.root / 'dirty.tar.gz')
