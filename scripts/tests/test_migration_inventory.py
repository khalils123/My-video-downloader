from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from scripts import migration_inventory as inventory


class InventoryTests(unittest.TestCase):
    def test_environment_allowlist_never_exposes_credentials(self):
        value = inventory.selected_environment(
            b'SITE_PASSWORD=secret\0REDIS_URL=redis://:secret@localhost\0HOME=/root\0DOWNLOAD_DIR=/var/lib/vidcapture\0YTDLP_PROXY_URL=secret\0')
        self.assertEqual(value, {'HOME': '/root', 'DOWNLOAD_DIR': '/var/lib/vidcapture'})
        self.assertNotIn('secret', str(value))

    def test_invalid_path_value_is_redacted(self):
        self.assertEqual(inventory.selected_environment(b'HOME=secret\0')['HOME'], '<non-absolute path; inspect privately>')

    def test_tree_does_not_follow_symlinks_or_emit_child_names(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            data = root / 'data'
            data.mkdir()
            (data / 'private-customer-filename').write_text('secret content')
            (data / 'outside').symlink_to(root)
            result = inventory.tree_summary(data)
            self.assertEqual(result['entries'], 2)
            self.assertEqual(result['symlinks'], 1)
            self.assertNotIn('private-customer', str(result))
            self.assertTrue(inventory.tree_summary(data, limit=1)['truncated'])

    def test_unit_output_drops_exec_arguments(self):
        values = [subprocess.CompletedProcess([], 0, 'Id=vidapp.service\nMainPID=0\nUser=root\n', ''),
                  subprocess.CompletedProcess([], 0, '{ path=/nonexistent/venv/bin/gunicorn ; argv[]=/nonexistent/venv/bin/gunicorn --password secret ; }', '')]
        with patch.object(inventory.subprocess, 'run', side_effect=values):
            result = inventory.unit_inventory('vidapp.service')
        self.assertEqual(result['configured_executable'], '/nonexistent/venv/bin/gunicorn')
        self.assertNotIn('secret', str(result))

    def test_invalid_unit_is_rejected_before_command(self):
        with patch.object(inventory.subprocess, 'run') as run:
            for unit in ('--help', 'bad;command.service', 'x.service\nsecret'):
                with self.assertRaises(ValueError):
                    inventory.unit_inventory(unit)
            run.assert_not_called()

    def test_missing_permission_target_is_explicit(self):
        with tempfile.TemporaryDirectory() as work:
            self.assertEqual(inventory.metadata(Path(work) / 'missing')['error'], 'FileNotFoundError')
