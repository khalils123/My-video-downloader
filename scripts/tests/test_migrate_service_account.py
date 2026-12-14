from contextlib import ExitStack, redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parents[1]))
import migrate_service_account as migration


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / 'state'
        self.state.mkdir()
        self.data = self.root / 'data'
        self.data.mkdir()
        self.home = self.root / 'private'
        self.home.mkdir()
        self.cookie = self.root / 'original-cookie'
        self.cookie.write_text('private synthetic cookie fixture')
        self.env = self.root / 'etc/migration.env'
        self.dropins = [self.root / 'etc' / (unit + '.d') / 'migration.conf' for unit in migration.UNITS]
        self.cron_state = self.root / 'cron'
        self.cron_state.mkdir()
        (self.cron_state / 'crontab.paused').write_text('paused fixture')
        self.record = {'status': 'PREPARED', 'created_configs': [], 'ownership_started': False, 'cron_state': str(self.cron_state)}
        self.user = SimpleNamespace(pw_uid=999, pw_gid=987)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in [('DATA', self.data), ('HOME', self.home), ('ENV', self.env), ('DROPINS', self.dropins), ('SOURCE_COOKIE', self.cookie)]:
            self.stack.enter_context(patch.object(migration, name, value))
        self.command = self.stack.enter_context(patch.object(migration, 'command', return_value='fixture ACL'))
        self.drain = self.stack.enter_context(patch.object(migration, 'drain'))
        self.verify = self.stack.enter_context(patch.object(migration, 'verify_identity'))
        self.health = self.stack.enter_context(patch.object(migration, 'baseline_health'))
        self.canary = self.stack.enter_context(patch.object(migration, 'media_canary'))
        self.chown = self.stack.enter_context(patch.object(migration.os, 'chown'))
        self.stack.enter_context(patch.object(migration, 'pid', return_value=0))
        self.stack.enter_context(patch.object(migration, 'original_web_environment', return_value={}))
        self.stack.enter_context(patch.object(migration.cron, 'cleanup_pids', return_value=[]))
        self.stack.enter_context(patch.object(migration.cron, 'read_crontab', return_value='paused fixture'))
        self.restore_cron = self.stack.enter_context(patch.object(migration.cron, 'restore'))
        self.output = io.StringIO()
        self.stack.enter_context(redirect_stdout(self.output))

    def apply(self):
        migration.switch_account(self.state, self.record, self.user, {'canary_fixture': str(self.home / 'fixture.mp4')})

    def test_success_applies_only_expected_configs_and_private_copy(self):
        self.apply()
        self.assertEqual(self.record['status'], 'MIGRATED_AND_CANARY_PASSED')
        self.assertEqual(self.env.read_text(), migration.ENV_TEXT)
        self.assertEqual((self.home / 'cookies.txt').read_text(), self.cookie.read_text())
        self.assertEqual(self.cookie.stat().st_mode & 0o777, 0o600)
        self.verify.assert_any_call(999, 987, True)
        self.restore_cron.assert_called_once()
        self.assertNotIn('private synthetic', self.output.getvalue())
        self.assertFalse(any('nginx' in str(call) or 'redis-server' in str(call) for call in self.command.call_args_list))

    def test_drain_timeout_resumes_baseline_without_chown(self):
        self.drain.side_effect = TimeoutError('busy')
        with self.assertRaises(TimeoutError):
            self.apply()
        self.assertEqual(self.record['status'], 'ABORTED_BEFORE_ACCOUNT_CHANGE')
        self.chown.assert_not_called()
        self.canary.assert_not_called()
        self.health.assert_called_once()
        self.command.assert_any_call('systemctl', 'start', *migration.UNITS)

    def test_failed_new_canary_restores_original_permissions_and_configs(self):
        self.canary.side_effect = [RuntimeError('candidate failure'), None]
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertEqual(self.record['status'], 'ROLLED_BACK_AND_CANARY_PASSED')
        self.assertFalse(self.env.exists())
        self.assertTrue(all(not path.exists() for path in self.dropins))
        self.command.assert_any_call('setfacl', '--restore=' + str(self.state / 'data.acl'))
        self.verify.assert_any_call(0, 0, False)

    def test_failed_rollback_keeps_web_stopped_and_cron_paused(self):
        self.canary.side_effect = RuntimeError('failure')
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertEqual(self.record['status'], 'MANUAL_RECOVERY_REQUIRED')
        self.assertEqual(self.command.call_args.args, ('systemctl', 'stop', migration.UNITS[0]))
        self.restore_cron.assert_not_called()

    def test_cron_restore_conflict_does_not_undo_verified_migration(self):
        self.restore_cron.side_effect = ValueError('concurrent cron edit')
        self.apply()
        self.assertEqual(self.record['status'], 'MIGRATED_AND_CANARY_PASSED')
        self.assertIn('CLEANUP_RESTORE_PENDING', self.output.getvalue())
        self.assertTrue(self.env.exists())

    def test_data_symlink_refused_before_permission_changes(self):
        (self.data / 'outside').symlink_to(self.root)
        with self.assertRaises(ValueError):
            migration.data_entries()
        self.chown.assert_not_called()

    def test_manual_rollback_refuses_untrusted_state_path(self):
        with self.assertRaises(ValueError):
            migration.manual_rollback(self.state)
        self.command.assert_not_called()

    def test_newer_config_edit_blocks_removal_during_rollback(self):
        self.record['ownership_started'] = True
        self.record['created_configs'] = [str(self.dropins[0])]
        self.dropins[0].parent.mkdir(parents=True)
        self.dropins[0].write_text('new operator setting')
        with self.assertRaises(ValueError):
            migration.rollback(self.state, self.record, {})
        self.assertEqual(self.dropins[0].read_text(), 'new operator setting')

    def test_health_wait_allows_startup_and_is_bounded(self):
        self.health.side_effect = [ValueError('starting'), None]
        with patch.object(migration.time, 'sleep') as sleep:
            migration.wait_for_health({}, attempts=2)
            sleep.assert_called_once_with(1)
        self.health.side_effect = ValueError('not ready')
        with patch.object(migration.time, 'sleep'), self.assertRaisesRegex(ValueError, 'Health did not become ready'):
            migration.wait_for_health({}, attempts=2)

    def test_completed_rollback_cannot_be_reapplied(self):
        import json
        from unittest.mock import MagicMock
        state = MagicMock(spec=Path)
        state.is_absolute.return_value = True
        state.is_symlink.return_value = False
        state.resolve.return_value = state
        state.parent = Path('/root')
        state.name = 'fastvideos-account-switch.fixture'
        state.__truediv__.return_value.read_text.return_value = json.dumps({'status': 'ROLLED_BACK_AND_CANARY_PASSED'})
        with patch.object(migration, 'private'), self.assertRaisesRegex(ValueError, 'Baseline already restored'):
            migration.manual_rollback(state)
        self.command.assert_not_called()
        self.restore_cron.assert_not_called()

    def test_canary_uses_existing_site_or_media_auth_without_changing_it(self):
        settings = migration.canary_settings({'SITE_USER': ' operator ', 'SITE_PASSWORD': ' fixture ',
                                              'MEDIA_TOOLS_PASSWORD': 'other'}, self.home / 'fixture.mp4')
        self.assertEqual(settings['canary_auth'], ['operator', 'fixture'])
        settings = migration.canary_settings({'MEDIA_TOOLS_REQUIRE_AUTH': '1', 'MEDIA_TOOLS_PASSWORD': 'fixture'}, self.home / 'fixture.mp4')
        self.assertEqual(settings['canary_auth'], ['media', 'fixture'])
        self.assertNotIn('canary_auth', migration.canary_settings({}, self.home / 'fixture.mp4'))

    def test_baseline_probe_failure_never_starts_switch(self):
        self.canary.side_effect = RuntimeError('baseline API mismatch')
        with patch.object(migration, 'switch_account') as switch:
            with self.assertRaises(RuntimeError):
                migration.validated_switch(self.state, self.record, self.user, {})
            switch.assert_not_called()
        self.command.assert_not_called()
        self.chown.assert_not_called()
