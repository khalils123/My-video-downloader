from unittest import TestCase
from unittest.mock import Mock, patch
from scripts import account_migration_ready as ready


class ReadyTests(TestCase):
    def test_endpoint_defaults_match_legacy_app(self):
        self.assertEqual(ready.endpoint({}), ('localhost', 6379, 0, 'video-downloader'))

    def test_nonlocal_or_nonstandard_configuration_refused(self):
        for environment in ({'REDIS_HOST': 'remote.invalid'}, {'REDIS_URL': 'secret'},
                            {'REDIS_PASSWORD': 'secret'}, {'REDIS_PORT': '0'}, {'RQ_QUEUE_NAME': ''}):
            with self.assertRaises(ValueError):
                ready.endpoint(environment)

    def connection(self, extra_queue=False, missing=False):
        import socket
        connection = Mock()
        rows = {
            b'rq:worker:a': {b'pid': b'10', b'hostname': socket.gethostname().encode(),
                             b'queues': b'video-downloader,other' if extra_queue else b'video-downloader',
                             b'current_job': b'private-job-id'},
            b'rq:worker:b': {b'pid': b'20', b'hostname': socket.gethostname().encode(), b'queues': b'video-downloader'},
            b'rq:worker:stale': {},
        }
        if missing:
            rows.pop(b'rq:worker:b')
        connection.smembers.return_value = set(rows)
        connection.hgetall.side_effect = rows.__getitem__
        return connection

    def test_missing_expected_worker_blocks_migration(self):
        with self.assertRaises(ValueError):
            ready.queue_state(self.connection(missing=True), 'video-downloader', [10, 20])

    def test_extra_queue_on_worker_blocks_migration(self):
        with self.assertRaises(ValueError):
            ready.queue_state(self.connection(extra_queue=True), 'video-downloader', [10, 20])

    def test_counts_are_read_without_registry_cleanup_or_job_deserialization(self):
        connection = self.connection()
        with patch.object(ready, 'Queue', return_value=Mock(count=2)), \
             patch.object(ready, 'StartedJobRegistry') as started, \
             patch.object(ready, 'ScheduledJobRegistry') as scheduled, \
             patch.object(ready, 'DeferredJobRegistry') as deferred:
            for registry in (started, scheduled, deferred):
                registry.return_value.get_job_count.return_value = 1
            result = ready.queue_state(connection, 'video-downloader', [10, 20])
            self.assertEqual(result, {'queued': 2, 'started': 1, 'scheduled': 1,
                                     'deferred': 1, 'workers_with_current_job': 1})
            self.assertNotIn('private-job-id', str(result))
            for registry in (started, scheduled, deferred):
                registry.return_value.get_job_count.assert_called_once_with(cleanup=False)
            self.assertEqual({call[0] for call in connection.mock_calls}, {'smembers', 'hgetall'})
