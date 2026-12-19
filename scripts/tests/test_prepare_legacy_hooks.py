import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from scripts import prepare_legacy_hooks as subject


class PreparationTests(unittest.TestCase):
    def test_repository_publisher_contract(self):
        subject.source_contract(Path('app.py').read_text())

    def test_changed_default_refused(self):
        with self.assertRaises(ValueError):
            subject.source_contract(Path('app.py').read_text().replace('"REDIS_DB", "0"', '"REDIS_DB", "1"'))

    def test_reassigned_queue_refused(self):
        with self.assertRaises(ValueError):
            subject.source_contract(Path('app.py').read_text() + '\njob_queue = other\n')

    def test_nonlocal_endpoint_refused(self):
        with self.assertRaises(ValueError):
            subject.endpoint({'REDIS_HOST': 'outside.invalid'})

    def test_alternative_url_requires_review(self):
        with self.assertRaises(ValueError):
            subject.endpoint({'REDIS_URL': 'redis://secret'})

    def test_effective_database(self):
        self.assertEqual(subject.endpoint({'REDIS_DB': '1'})[2], 1)

    def test_missing_worker_registration_refused(self):
        connection = Mock()
        connection.smembers.return_value = []
        with self.assertRaises(ValueError):
            subject.queue_state(connection, 'video-downloader', [10, 20])
        connection.delete.assert_not_called()

    def test_atomic_config_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            with patch.object(subject, 'CONFIG', path):
                subject.atomic_config(b'{}')
            self.assertEqual(path.read_bytes(), b'{}')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_rollback_preserves_newer_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'legacy-hooks-example'; state.mkdir()
            (state / 'configured.json').write_bytes(b'old')
            (state / 'original.json').write_bytes(b'original')
            config = root / 'config'; config.write_bytes(b'newer')
            with patch.object(subject, 'CONTROL', root), patch.object(subject, 'CONFIG', config), patch.object(subject, 'protected'):
                with self.assertRaises(ValueError):
                    subject.rollback(state)
            self.assertEqual(config.read_bytes(), b'newer')

    def test_rollback_restores_exact_original(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'legacy-hooks-example'; state.mkdir()
            (state / 'configured.json').write_bytes(b'prepared')
            (state / 'original.json').write_bytes(b'original')
            config = root / 'config'; config.write_bytes(b'prepared')
            with patch.object(subject, 'CONTROL', root), patch.object(subject, 'CONFIG', config), patch.object(subject, 'protected'):
                subject.rollback(state)
            self.assertEqual(config.read_bytes(), b'original')
            self.assertTrue((state / 'original.json').exists())

    def test_fixture_real_ffmpeg_without_production_user(self):
        # Only remove runuser in the test: this Cloud machine has no vidapp user.
        original_run = subject.run
        with patch.object(subject, 'run', side_effect=lambda argv: original_run(argv[4:])):
            fixture = subject.generate_fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'canary.mp4'; path.write_bytes(fixture)
            result = subprocess.run(['/usr/bin/ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)], check=True, capture_output=True)
            self.assertEqual({s['codec_type'] for s in json.loads(result.stdout)['streams']}, {'audio', 'video'})
        self.assertLessEqual(len(fixture), 2 * 1024**2)


class MediaResolutionTests(unittest.TestCase):
    def setUp(self):
        import hashlib
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'; self.bin.mkdir()
        self.prefix = self.root / 'prefix'; self.prefix.mkdir()
        self.venv = self.root / 'venv'; self.venv.mkdir()
        self.hashes = {}
        for name in ('ffmpeg', 'ffprobe'):
            file = self.bin / name
            file.write_bytes(b'approved fixture binary ' + name.encode())
            file.chmod(0o755)
            self.hashes[name] = hashlib.sha256(file.read_bytes()).hexdigest()

    def verify(self, path, hashes=None):
        # Test resolution independently of ownership; the temporary workspace
        # is deliberately not root-owned. Protection has separate real tests.
        with patch.object(subject, 'secure_resolution_path'):
            subject.verify_media({'media_sha256': self.hashes if hashes is None else hashes},
                                 {'service': {'PATH': path}}, self.bin, self.venv)

    def test_protected_prefix_without_media_is_valid(self):
        self.verify(str(self.prefix) + ':' + str(self.bin))

    def test_alias_to_approved_directory_is_valid(self):
        alias = self.root / 'alias'; alias.symlink_to(self.bin, target_is_directory=True)
        self.verify(str(alias))

    def test_shadow_binary_is_rejected(self):
        file = self.prefix / 'ffmpeg'; file.write_bytes(b'wrong'); file.chmod(0o755)
        with self.assertRaisesRegex(subject.MediaValidationError, 'PATH_RESOLVES_UNAPPROVED_BINARY_ffmpeg'):
            self.verify(str(self.prefix) + ':' + str(self.bin))

    def test_empty_or_relative_search_entry_rejected(self):
        for path in (':' + str(self.bin), 'relative:' + str(self.bin), str(self.bin) + ':'):
            with self.subTest(path=path), self.assertRaisesRegex(subject.MediaValidationError, 'PATH_EMPTY_OR_RELATIVE'):
                self.verify(path)

    def test_wrong_hash_not_replaced(self):
        wrong = dict(self.hashes, ffmpeg='0' * 64)
        with self.assertRaisesRegex(subject.MediaValidationError, 'APPROVED_HASH_MISMATCH_ffmpeg'):
            self.verify(str(self.bin), wrong)
        self.assertEqual(wrong['ffmpeg'], '0' * 64)

    def test_placeholder_hash_distinguished(self):
        with self.assertRaisesRegex(subject.MediaValidationError, 'APPROVED_HASH_MISSING_OR_INVALID_ffmpeg'):
            self.verify(str(self.bin), {})

    def test_venv_shadow_rejected_even_outside_path(self):
        (self.venv / 'ffprobe').write_bytes(b'wrong')
        with self.assertRaisesRegex(subject.MediaValidationError, 'VENV_SHADOWS_APPROVED_BINARY_ffprobe'):
            self.verify(str(self.bin))

    def test_real_non_root_owned_path_rejected(self):
        with self.assertRaises(subject.MediaValidationError):
            subject.secure_resolution_path(self.prefix)

    def test_real_root_owned_usr_merge_alias_accepted(self):
        subject.secure_resolution_path(Path('/bin'))
        subject.secure_resolution_path(Path('/usr/bin/ffmpeg'))

    def test_existing_preflight_still_requires_first_entry(self):
        import sys
        with patch.object(sys, 'path', [str(Path('scripts').resolve()), *sys.path]):
            from scripts.vidapp_release_preflight import verify_media_path
        with self.assertRaises(ValueError):
            verify_media_path('PATH=/usr/local/bin:/usr/bin', '/usr/bin')

    def test_real_cloud_media_resolution_with_protected_prefix(self):
        import hashlib
        hashes = {name: hashlib.sha256((Path('/usr/bin') / name).read_bytes()).hexdigest()
                  for name in ('ffmpeg', 'ffprobe')}
        subject.verify_media({'media_sha256': hashes}, {'service': {'PATH': '/usr/local/bin:/usr/bin'}},
                             venv_bin=Path('/usr/bin'))

    def test_root_owned_writable_path_rejected(self):
        from types import SimpleNamespace
        with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0, st_mode=0o40777)):
            with self.assertRaisesRegex(subject.MediaValidationError, 'UNTRUSTED_MEDIA_SEARCH_PATH'):
                subject.secure_resolution_path(Path('/example'))
