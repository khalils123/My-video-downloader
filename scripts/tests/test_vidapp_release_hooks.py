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
