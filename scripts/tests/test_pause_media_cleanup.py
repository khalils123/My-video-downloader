from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts import pause_media_cleanup as cron


class CronPauseTests(unittest.TestCase):
    def setUp(self):
        self.line = '*/5 * * * * /opt/vidapp/venv/bin/python /opt/vidapp/cleanup_media_tools.py >> /var/log/private.log 2>&1\n'
        self.original = '# comment\nMAILTO=private@example.invalid\n0 3 * * * /usr/bin/true\n' + self.line

    def test_changes_only_target_entry(self):
        expected = self.original.replace(self.line, cron.MARKER + self.line)
        self.assertEqual(cron.paused_crontab(self.original), expected)

    def test_missing_duplicate_and_already_paused_refused(self):
        for text in ('# no target\n', self.original + self.line, cron.paused_crontab(self.original)):
            with self.assertRaises(ValueError):
                cron.paused_crontab(text)

    def test_compound_job_refused(self):
        with self.assertRaises(ValueError):
            cron.paused_crontab(self.line.rstrip() + '; /usr/bin/other-job\n')

    def test_concurrent_edit_never_installed_over(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cron, 'read_crontab', return_value='changed'), patch.object(cron, 'install_crontab') as install:
            with self.assertRaises(ValueError):
                cron.pause(Path(tmp), self.original)
            install.assert_not_called()
            self.assertEqual((Path(tmp) / 'crontab.before').read_text(), self.original)

    def test_pause_saves_private_pair_and_verifies(self):
        after = cron.paused_crontab(self.original)
        with tempfile.TemporaryDirectory() as tmp, patch.object(cron, 'read_crontab', side_effect=[self.original, after]), patch.object(cron, 'install_crontab') as install, patch.object(cron, 'cleanup_pids', return_value=[123]):
            self.assertEqual(cron.pause(Path(tmp), self.original), [123])
            install.assert_called_once_with(after)
            self.assertEqual((Path(tmp) / 'crontab.before').stat().st_mode & 0o777, 0o600)

    def test_restore_rejects_untrusted_state_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                cron.restore(Path(tmp))

    def test_restore_preserves_newer_cron_edits(self):
        with patch.object(cron, 'read_crontab', return_value='newer operator edit\n'), patch.object(cron, 'install_crontab') as install:
            with self.assertRaises(ValueError):
                cron.restore_contents(self.original, cron.paused_crontab(self.original))
            install.assert_not_called()

    def test_restore_exact_saved_original_and_idempotency(self):
        after = cron.paused_crontab(self.original)
        with patch.object(cron, 'read_crontab', side_effect=[after, self.original]), patch.object(cron, 'install_crontab') as install:
            self.assertEqual(cron.restore_contents(self.original, after), 'CLEANUP_SCHEDULE_RESTORED')
            install.assert_called_once_with(self.original)
        with patch.object(cron, 'read_crontab', return_value=self.original), patch.object(cron, 'install_crontab') as install:
            self.assertEqual(cron.restore_contents(self.original, after), 'ALREADY_RESTORED')
            install.assert_not_called()

    def test_restore_rejects_tampered_pair(self):
        with patch.object(cron, 'install_crontab') as install:
            with self.assertRaises(ValueError):
                cron.restore_contents(self.original, 'incorrect saved content\n')
            install.assert_not_called()
