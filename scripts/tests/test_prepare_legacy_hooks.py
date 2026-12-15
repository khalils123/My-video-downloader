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
