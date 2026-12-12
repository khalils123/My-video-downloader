from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import vidapp_release_hooks as site


class SiteHookTests(unittest.TestCase):
    def test_refuses_to_quarantine_pending_jobs_and_keeps_gate_closed(self):
        with tempfile.TemporaryDirectory() as work:
            gate = Path(work) / "maintenance"
            settings = {"gate": str(gate), "queues": [{"name": "legacy"}]}
            site.hooks(settings, "enter", [])
            self.assertTrue(gate.is_file())
            with patch.object(site, "assert_idle", return_value=False):
                with self.assertRaisesRegex(RuntimeError, "Queues are not idle"):
                    site.hooks(settings, "quarantine", [])
            self.assertTrue(gate.is_file())
            site.hooks(settings, "leave", [])
            self.assertFalse(gate.exists())

    def test_refuses_non_loopback_redis_before_connecting(self):
        with patch.object(site.Redis, "from_url") as open_redis:
            with self.assertRaisesRegex(ValueError, "local Redis"):
                site.assert_idle([{"name": "legacy", "redis_url": "redis://example.test/0"}])
        open_redis.assert_not_called()


    def test_ingress_rejects_duplicate_name_even_when_nginx_exits_successfully(self):
        from subprocess import CompletedProcess

        result = CompletedProcess(
            ["nginx", "-t"], 0, "",
            '[warn] conflicting server name "fastvideosdownloader.com" on 0.0.0.0:443, ignored',
        )
        with patch.object(site.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(ValueError, "Duplicate FastVideos"):
                site.check_ingress(result.args, ["fastvideosdownloader.com"])


class MediaPathTests(unittest.TestCase):
    def test_absolute_approved_path_required(self):
        import sys
        with patch.dict(sys.modules, {'vidapp_release_hooks': site}):
            from scripts.vidapp_release_preflight import verify_media_path
        verify_media_path('PATH=/opt/media:/usr/bin OTHER=value', '/opt/media')
        for value in ('', 'PATH=/usr/bin:/opt/media', 'PATH=/opt/media::/usr/bin', 'PATH=/opt/media:relative'):
            with self.assertRaises(ValueError):
                verify_media_path(value, '/opt/media')

    def test_running_process_environment_override_refused(self):
        import sys
        with patch.dict(sys.modules, {'vidapp_release_hooks': site}):
            from scripts import vidapp_release_preflight as preflight
        with patch.object(Path, 'read_bytes', return_value=b'PATH=/usr/bin\0SECRET=do-not-log\0'):
            with self.assertRaises(ValueError):
                preflight.verify_process_media_path(123, '/opt/media')
        with patch.object(Path, 'read_bytes', return_value=b'PATH=/opt/media:/usr/bin\0'):
            preflight.verify_process_media_path(123, '/opt/media')

    def test_smoke_checks_runtime_before_media_canary(self):
        with tempfile.TemporaryDirectory() as work:
            settings = {'gate': str(Path(work) / 'maintenance'),
                        'verify_release': ['/fixture/preflight'], 'smoke': ['/fixture/canary']}
            with patch.object(site, 'run', side_effect=ValueError('runtime invalid')) as run:
                with self.assertRaises(ValueError):
                    site.hooks(settings, 'smoke', ['candidate'])
                run.assert_called_once_with(['/fixture/preflight', '--runtime'])
