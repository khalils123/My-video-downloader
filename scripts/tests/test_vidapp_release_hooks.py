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
            with self.assertRaises(OSError):
                site.hooks(settings, "leave", [])
            self.assertTrue(gate.exists())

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


class CutoverUnitContractTests(unittest.TestCase):
    def settings(self, work):
        return {'gate': str(Path(work) / 'maintenance'), 'units': ['web.service', 'worker.service'],
                'queues': [{'name': 'legacy'}], 'nginx_test': ['nginx', '-t'], 'verify_release': ['preflight']}

    def test_mismatched_units_refused_before_nginx_or_preflight(self):
        with tempfile.TemporaryDirectory() as work, patch.object(site, 'check_ingress') as nginx, patch.object(site, 'run') as preflight:
            with self.assertRaisesRegex(ValueError, 'Cutover services differ'):
                site.hooks(self.settings(work), 'preflight', ['/old', '/new', '["web.service"]'])
            nginx.assert_not_called(); preflight.assert_not_called()

    def test_exact_units_verified_and_only_paths_forwarded(self):
        with tempfile.TemporaryDirectory() as work, patch.object(site, 'check_ingress'), patch.object(site, 'run') as preflight:
            site.hooks(self.settings(work), 'preflight', ['/old', '/new', '["worker.service", "web.service"]'])
            preflight.assert_called_once_with(['preflight', '/old', '/new'])

    def test_old_interface_and_duplicate_units_fail_closed(self):
        with tempfile.TemporaryDirectory() as work:
            for args in (['/old', '/new'], ['/old', '/new', '["web.service", "web.service", "worker.service"]']):
                with self.assertRaises(ValueError):
                    site.hooks(self.settings(work), 'preflight', args)


class AdmissionReceiptTests(unittest.TestCase):
    def test_smoke_receipt_reopens_only_matching_gate_and_processes(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as work:
            gate = Path(work) / 'maintenance'
            settings = {'gate': str(gate), 'units': ['web.service'], 'verify_release': ['preflight'], 'smoke': ['canary']}
            site.hooks(settings, 'enter', [])
            with patch.object(site, 'run'), patch.object(site.subprocess, 'run', return_value=CompletedProcess([], 0, '123\n', '')):
                site.hooks(settings, 'smoke', ['candidate'])
                site.hooks(settings, 'leave', [])
            self.assertFalse(gate.exists())

    def test_restarted_service_prevents_reopening(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as work:
            gate = Path(work) / 'maintenance'; gate.touch()
            settings = {'gate': str(gate), 'units': ['web.service'], 'verify_release': ['preflight']}
            with patch.object(site.subprocess, 'run', return_value=CompletedProcess([], 0, '123\n', '')):
                site.save_smoke_receipt(settings, gate)
            with patch.object(site.subprocess, 'run', return_value=CompletedProcess([], 0, '124\n', '')):
                with self.assertRaises(ValueError):
                    site.hooks(settings, 'leave', [])
            self.assertTrue(gate.exists())

    def test_expired_receipt_keeps_gate_closed(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as work:
            gate = Path(work) / 'maintenance'; gate.touch()
            settings = {'gate': str(gate), 'units': ['web.service']}
            with patch.object(site.subprocess, 'run', return_value=CompletedProcess([], 0, '123\n', '')):
                with patch.object(site.time, 'time', return_value=100):
                    site.save_smoke_receipt(settings, gate)
                with patch.object(site.time, 'time', return_value=221):
                    with self.assertRaises(ValueError):
                        site.validate_smoke_receipt(settings, gate)
            self.assertTrue(gate.exists())


class ProtocolHandshakeTests(unittest.TestCase):
    def test_contract_verifies_exact_units_without_running_commands(self):
        with tempfile.TemporaryDirectory() as work, patch.object(site, 'run') as run:
            settings = {'gate': str(Path(work) / 'maintenance'), 'units': ['web.service']}
            site.hooks(settings, 'contract', ['["web.service"]'])
            with self.assertRaises(ValueError):
                site.hooks(settings, 'contract', ['["other.service"]'])
            run.assert_not_called()
            self.assertFalse(Path(settings['gate']).exists())


class FailedSmokeTests(unittest.TestCase):
    def test_failed_smoke_invalidates_prior_success(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as work:
            gate = Path(work) / 'maintenance'; gate.touch()
            settings = {'gate': str(gate), 'units': ['web.service'], 'verify_release': ['preflight'], 'smoke': ['canary']}
            with patch.object(site.subprocess, 'run', return_value=CompletedProcess([], 0, '123', '')):
                site.save_smoke_receipt(settings, gate)
                with patch.object(site, 'run', side_effect=ValueError('failed canary')):
                    with self.assertRaises(ValueError):
                        site.hooks(settings, 'smoke', [])
                with self.assertRaises(OSError):
                    site.hooks(settings, 'leave', [])
            self.assertTrue(gate.exists())

    def test_process_change_during_smoke_refuses_receipt(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as work:
            gate = Path(work) / 'maintenance'; gate.touch()
            settings = {'gate': str(gate), 'units': ['web.service'], 'verify_release': ['preflight'], 'smoke': ['canary']}
            with patch.object(site, 'run'), patch.object(site.subprocess, 'run', side_effect=[CompletedProcess([], 0, '123', ''), CompletedProcess([], 0, '124', '')]):
                with self.assertRaises(ValueError):
                    site.hooks(settings, 'smoke', [])
            self.assertFalse((gate.parent / '.verified-smoke.json').exists())
            self.assertTrue(gate.exists())
