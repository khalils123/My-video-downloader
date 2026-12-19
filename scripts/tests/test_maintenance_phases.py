import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare_maintenance_phases as prep
import install_prepared_gate as gate
import apply_worker_cpu_pilot as cpu
import observe_legacy_drain as drain

SITE = '''# preserve verification route
server { listen 80; server_name fastvideosdownloader.com; return 301 https://$host$request_uri; }
server {
 listen 443 ssl;
 server_name fastvideosdownloader.com www.fastvideosdownloader.com;
 ssl_certificate /etc/letsencrypt/live/example/fullchain.pem;
 location / { proxy_pass http://127.0.0.1:8000; }
 location = /verification.html { return 200 "brace { and ; preserved"; }
}
'''
GATE = '/var/lib/fastvideos-release/maintenance'


class GateTests(unittest.TestCase):
    def test_only_https_block_changed_and_routes_preserved(self):
        candidate = prep.gate_candidate(SITE, GATE)
        self.assertEqual(candidate.count('if (-f'), 1)
        self.assertIn('return 301 https://$host$request_uri;', candidate)
        self.assertIn('return 200 "brace { and ; preserved";', candidate)
        self.assertTrue(candidate.startswith(SITE[:SITE.index('server {\n')]))

    def test_existing_gate_refused(self):
        with self.assertRaises(ValueError):
            prep.gate_candidate(prep.gate_candidate(SITE, GATE), GATE)

    def test_shared_vhost_refused(self):
        with self.assertRaises(ValueError):
            prep.gate_candidate(SITE.replace('www.fastvideosdownloader.com;', 'unrelated.example;'), GATE)

    def test_ambiguous_https_blocks_refused(self):
        with self.assertRaises(ValueError):
            prep.gate_candidate(SITE + SITE, GATE)

    def test_server_include_refused(self):
        with self.assertRaises(ValueError):
            prep.gate_candidate(SITE.replace('listen 443 ssl;', 'listen 443 ssl; include /private/extra;'), GATE)

    def test_unbalanced_syntax_refused(self):
        with self.assertRaises(ValueError):
            prep.gate_candidate(SITE + '{', GATE)

    def test_auth_checks_no_mutating_http_methods(self):
        session = Mock()
        session.get.side_effect = [Mock(status_code=n) for n in (401, 401, 404)]
        with patch.object(prep.requests, 'Session') as factory:
            factory.return_value.__enter__.return_value = session
            prep.auth_check({'canary_auth': ['test', 'private']}, 'http://127.0.0.1:8000')
        self.assertEqual(session.get.call_count, 3)
        session.post.assert_not_called()
        self.assertFalse(session.trust_env)

    def test_auth_anonymous_bypass_fails(self):
        session = Mock()
        session.get.side_effect = [Mock(status_code=n) for n in (200, 401, 404)]
        with patch.object(prep.requests, 'Session') as factory:
            factory.return_value.__enter__.return_value = session
            with self.assertRaises(ValueError):
                prep.auth_check({'canary_auth': ['test', 'private']}, 'http://127.0.0.1:8000')

    def test_nginx_failure_restores_original_without_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            target = state / 'site'
            target.write_text(SITE)
            candidate = prep.gate_candidate(SITE, GATE)
            (state / 'nginx-site.original').write_text(SITE)
            (state / 'nginx-site.candidate').write_text(candidate)
            (state / 'summary.json').write_text(json.dumps({'status': 'PREPARATION_COMPLETE_REVIEW_REQUIRED',
                'nginx': {'resolved_target': str(target), 'original_sha256': gate.digest(SITE.encode()),
                          'candidate_sha256': gate.digest(candidate.encode())}}))
            # Separate temp gate path; candidate verification is already tested.
            with patch.object(gate.os, 'geteuid', return_value=0), patch.object(gate, 'protected'), \
                 patch.object(gate, 'SITE', target), patch.object(gate, 'private_config', return_value={'gate': str(state / 'maintenance')}), \
                 patch.object(gate, 'gate_candidate', return_value=candidate), patch.object(gate, 'health'), \
                 patch.object(gate.os, 'fstat', return_value=Mock(st_uid=0, st_mode=0o100600)), \
                 patch.object(gate, 'nginx_test', side_effect=[ValueError('test'), None]), \
                 patch.object(gate, 'reload_nginx') as reload:
                with self.assertRaises(ValueError):
                    gate.apply(state)
                reload.assert_not_called()
            self.assertEqual(target.read_text(), SITE)


class CpuTests(unittest.TestCase):
    def inventory(self):
        path = '/sys/fs/cgroup/system.slice/workers.slice'
        return {'cpu_affinity_count': 4, 'slice': {'ControlGroup': '/system.slice/workers.slice'},
                'services': {u: {'User': 'vidapp', 'ActiveState': 'active'} for u in prep.UNITS},
                'populated_cgroups': list(prep.UNITS[1:]),
                'ancestors': {path: {'cpu.max': 'max 100000', 'cpuset.cpus.effective': '0-3'},
                              '/sys/fs/cgroup/system.slice': {'cpu.max': 'max 100000', 'cpuset.cpus.effective': '0-3'}}}

    def test_four_core_shared_slice_accepted(self):
        cpu.validate_capacity(self.inventory())

    def test_ancestor_cap_refused(self):
        value = self.inventory()
        value['ancestors']['/sys/fs/cgroup/system.slice']['cpu.max'] = '200000 100000'
        with self.assertRaises(ValueError):
            cpu.validate_capacity(value)

    def test_other_workload_refused(self):
        value = self.inventory(); value['populated_cgroups'].append('unrelated.service')
        with self.assertRaises(ValueError):
            cpu.validate_capacity(value)

    def test_existing_stricter_cap_not_relaxed(self):
        value = self.inventory()
        value['ancestors']['/sys/fs/cgroup/system.slice/workers.slice']['cpu.max'] = '150000 100000'
        with self.assertRaises(ValueError):
            cpu.validate_capacity(value)

    def test_fractional_quota_restoration_value(self):
        self.assertEqual(cpu.cpu_quota('125000 100000'), '125%')
        self.assertEqual(cpu.cpu_quota('max 100000'), 'infinity')

    def test_no_worker_removal_or_root_identity(self):
        value = self.inventory(); value['services'][prep.UNITS[2]]['User'] = 'root'
        with self.assertRaises(ValueError):
            cpu.validate_capacity(value)


class DrainTests(unittest.TestCase):
    def test_requires_both_registered_workers(self):
        connection = Mock(); connection.smembers.return_value = []
        with self.assertRaises(ValueError):
            drain.counts(connection, [1, 2])
        connection.delete.assert_not_called()

    def test_active_worker_counts_even_with_empty_registries(self):
        connection = Mock(); connection.smembers.return_value = [b'a', b'b']
        connection.hgetall.side_effect = [
            {b'hostname': drain.socket.gethostname().encode(), b'pid': str(pid).encode(),
             b'queues': b'video-downloader', b'current_job': b'job' if pid == 1 else b''}
            for pid in (1, 2)]
        with patch.object(drain, 'Queue') as queue, patch.object(drain, 'StartedJobRegistry') as started, \
             patch.object(drain, 'ScheduledJobRegistry') as scheduled, patch.object(drain, 'DeferredJobRegistry') as deferred:
            queue.return_value.count = 0
            for registry in (started, scheduled, deferred):
                registry.return_value.get_job_count.return_value = 0
            result = drain.counts(connection, [1, 2])
            self.assertEqual(result['workers_with_current_job'], 1)
            for registry in (started, scheduled, deferred):
                registry.return_value.get_job_count.assert_called_once_with(cleanup=False)


class CpuRollbackTests(unittest.TestCase):
    def test_health_failure_restores_original_effective_quota(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory); group = state / 'group'; group.mkdir()
            control = group / 'cpu.max'; control.write_text('max 100000')
            reviewed = {'status': 'PREPARATION_COMPLETE_REVIEW_REQUIRED', 'resources': {
                'shared_slice': 'workers.slice', 'ancestors': {str(group): {'cpu.max': 'max 100000'}}}}
            (state / 'summary.json').write_text(json.dumps(reviewed))
            calls = []
            def quota(unit, value):
                calls.append((unit, value))
                control.write_text('300000 100000' if value == '300%' else 'max 100000')
            with patch.object(cpu.os, 'geteuid', return_value=0), patch.object(cpu, 'protected'), \
                 patch.object(cpu, 'resource_inventory', return_value={'shared_slice': 'workers.slice'}), \
                 patch.object(cpu, 'validate_capacity', return_value=str(group)), patch.object(cpu, 'private_config', return_value={}), \
                 patch.object(cpu, 'health', side_effect=[None, ValueError('health')]), patch.object(cpu, 'set_quota', side_effect=quota):
                with self.assertRaises(ValueError):
                    cpu.apply(state)
            self.assertEqual(calls, [('workers.slice', '300%'), ('workers.slice', 'infinity')])
            self.assertEqual(control.read_text(), 'max 100000')
            self.assertTrue((state / 'cpu-pilot-before.json').is_file())


class AuthenticationPolicyTests(unittest.TestCase):
    def test_unused_password_does_not_enable_guard(self):
        env = {b'MEDIA_TOOLS_PASSWORD': b'private', b'MEDIA_TOOLS_REQUIRE_AUTH': b'0'}
        self.assertEqual(prep.authentication_policy([env, env]), 'disabled')

    def test_media_guard_enabled(self):
        self.assertEqual(prep.authentication_policy([{b'MEDIA_TOOLS_REQUIRE_AUTH': b'1'}]), 'enforced')

    def test_site_guard_enabled(self):
        self.assertEqual(prep.authentication_policy([{b'SITE_USER': b'user', b'SITE_PASSWORD': b'private'}]), 'enforced')

    def test_partial_site_guard_refused(self):
        with self.assertRaises(ValueError):
            prep.authentication_policy([{b'SITE_PASSWORD': b'private'}])

    def test_inconsistent_workers_refused(self):
        with self.assertRaises(ValueError):
            prep.authentication_policy([{}, {b'MEDIA_TOOLS_REQUIRE_AUTH': b'1'}])

    def test_empty_process_set_refused(self):
        with self.assertRaises(ValueError):
            prep.authentication_policy([])

    def test_unresolved_auth_blocks_gate_apply(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'summary.json').write_text(json.dumps({'status': 'PREPARATION_COMPLETE_AUTH_REVIEW_REQUIRED'}))
            with patch.object(gate.os, 'geteuid', return_value=0), patch.object(gate, 'protected'), patch.object(gate, 'atomic') as write:
                with self.assertRaises(ValueError):
                    gate.apply(state)
                write.assert_not_called()

    def test_unresolved_auth_blocks_cpu_apply(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'summary.json').write_text(json.dumps({'status': 'PREPARATION_COMPLETE_AUTH_REVIEW_REQUIRED'}))
            with patch.object(cpu.os, 'geteuid', return_value=0), patch.object(cpu, 'protected'), patch.object(cpu, 'set_quota') as write:
                with self.assertRaises(ValueError):
                    cpu.apply(state)
                write.assert_not_called()


class PublicPolicyTests(unittest.TestCase):
    def report(self):
        return {'status': 'PREPARATION_COMPLETE_AUTH_REVIEW_REQUIRED', 'live_changes': False,
                'authentication': {'status': 'NOT_ENFORCED_REQUIRES_POLICY_REVIEW'},
                'blocked': ['authentication policy decision (guard currently disabled)', 'publisher completeness', 'full nginx test']}

    def test_only_policy_blocker_removed_original_preserved(self):
        import record_public_access as public
        original = self.report()
        updated = public.review_public_policy(original)
        self.assertEqual(len(original['blocked']), 3)
        self.assertEqual(updated['blocked'], ['publisher completeness', 'full nginx test'])
        self.assertFalse(updated['authentication']['authentication_verified'])
        self.assertFalse(updated['live_action_authorized'])
        self.assertEqual(updated['visitor_access_policy'], 'public')

    def test_failed_preparation_cannot_be_approved(self):
        import record_public_access as public
        report = self.report(); report['status'] = 'PREPARATION_FAILED_NO_LIVE_CHANGES'
        with self.assertRaises(ValueError):
            public.review_public_policy(report)

    def test_unexpected_authentication_status_refused(self):
        import record_public_access as public
        report = self.report(); report['authentication']['status'] = 'unknown'
        with self.assertRaises(ValueError):
            public.review_public_policy(report)

    def test_generated_commands_use_new_state_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            prep.write_future_commands(path)
            text = (path / 'future-commands.txt').read_text()
            self.assertIn(str(path), text)
            self.assertIn('separate authorization required', text)
