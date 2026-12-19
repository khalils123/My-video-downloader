#!/usr/bin/env python3
"""Capture private rollback unit definitions and check live RQ metadata. No restarts."""
import json
import os
from pathlib import Path
import pwd
import subprocess
import socket
import tempfile

from redis import Redis
from rq import Queue
from rq.registry import DeferredJobRegistry, ScheduledJobRegistry, StartedJobRegistry

UNITS = ('vidapp.service', 'vidapp-worker@1.service', 'vidapp-worker@2.service')


def run(*argv):
    return subprocess.run(argv, capture_output=True, text=True, check=True, timeout=15).stdout


def endpoint(environment):
    # Matches the legacy app's separate Redis/RQ connection, without importing app.
    if any(environment.get(key) for key in ('REDIS_URL', 'RQ_REDIS_URL', 'REDIS_PASSWORD')):
        raise ValueError('Nonstandard Redis configuration needs private review')
    host = environment.get('REDIS_HOST', 'localhost')
    if host not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Local Redis required')
    port, database = int(environment.get('REDIS_PORT', '6379')), int(environment.get('REDIS_DB', '0'))
    if not 1 <= port <= 65535 or not 0 <= database <= 1024:
        raise ValueError('Invalid Redis configuration')
    name = environment.get('RQ_QUEUE_NAME', 'video-downloader')
    if not name or len(name) > 200:
        raise ValueError('Invalid queue name')
    return host, port, database, name


def environment_for(pid):
    return {key.decode(): value.decode() for key, value in
            (item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in item)}


def queue_state(connection, name, expected_pids):
    # Worker.all() can remove stale registrations. Read hashes directly instead.
    workers = []
    for key in connection.smembers('rq:workers'):
        row = connection.hgetall(key)
        if not row:  # Preserve stale registration; this is not a cleanup task.
            continue
        data = {k.decode(): v.decode() for k, v in row.items()}
        pid = int(data.get('pid') or 0)
        if pid in expected_pids and data.get('hostname') == socket.gethostname():
            workers.append(data)
    if {int(worker['pid']) for worker in workers} != set(expected_pids) or len(workers) != len(expected_pids):
        raise ValueError('RQ worker PID metadata does not match systemd workers')
    if any(worker.get('queues', '').split(',') != [name] for worker in workers):
        raise ValueError('Worker queue configuration requires review')
    queue = Queue(name, connection=connection)
    counts = {'queued': queue.count}
    for label, registry in (('started', StartedJobRegistry), ('scheduled', ScheduledJobRegistry),
                            ('deferred', DeferredJobRegistry)):
        counts[label] = registry(queue=queue).get_job_count(cleanup=False)
    counts['workers_with_current_job'] = sum(bool(w.get('current_job')) for w in workers)
    return counts


def publisher_candidates():
    roots = [Path('/etc/crontab'), Path('/etc/cron.d'), Path('/var/spool/cron/crontabs'),
             Path('/etc/cron.hourly'), Path('/etc/cron.daily'), Path('/etc/cron.weekly'), Path('/etc/cron.monthly')]
    found = []
    needles = (b'vidapp', b'vidcapture', b'fastvideos', b'cleanup_media_tools')
    for root in roots:
        files = list(root.iterdir()) if root.is_dir() else [root]
        for file in files:
            if file.is_file() and not file.is_symlink():
                if any(needle in file.read_bytes().lower() for needle in needles):
                    found.append(str(file))
    return found


def inspect(directory):
    summary = {'phase': 'PRE_MIGRATION_READINESS_ONLY', 'evidence_directory': str(directory),
               'services': {}, 'queues': [], 'configuration_or_service_changes': False}
    user = pwd.getpwnam('vidapp')
    if user.pw_uid == 0 or user.pw_dir != '/var/lib/vidapp-private':
        raise ValueError('Unexpected migration account')
    pids = {}
    endpoints = {}
    for unit in UNITS:
        properties = run('systemctl', 'show', unit, '-p', 'ActiveState', '-p', 'MainPID', '-p', 'User')
        values = dict(line.split('=', 1) for line in properties.splitlines() if '=' in line)
        pid = int(values.get('MainPID', '0'))
        if values.get('ActiveState') != 'active' or pid <= 0 or values.get('User', '') not in ('root', '', '0'):
            raise ValueError('Baseline service is not active with the expected root identity')
        pids[unit] = pid
        # Full definitions can contain secrets; files stay in this root-only directory.
        (directory / (unit + '.before.txt')).write_text(run('systemctl', 'cat', unit))
        (directory / (unit + '.state.txt')).write_text(properties)
        endpoints[unit] = endpoint(environment_for(pid))
        summary['services'][unit] = {'active': True, 'pid': pid}
    if len(set(endpoints.values())) != 1:
        raise ValueError('Web and workers use different queues or Redis connections')
    host, port, database, name = endpoints[UNITS[0]]
    redis = Redis(host=host, port=port, db=database, socket_timeout=3, socket_connect_timeout=3)
    try:
        counts = queue_state(redis, name, [pids[u] for u in UNITS[1:]])
        summary['queues'].append({'database': database, 'name': name, 'counts': counts})
    finally:
        redis.close()
    summary['possible_local_publishers'] = publisher_candidates()
    timers = run('systemctl', 'list-units', '--type=timer', '--all', '--plain', '--no-legend', '--no-pager')
    summary['timer_units_for_review'] = [line.split()[0] for line in timers.splitlines() if line.strip()]
    summary['decision'] = 'REVIEW_BEFORE_MAINTENANCE'
    summary['note'] = ('Queue counts are a snapshot while admission remains open, not proof of drain. '
                       'No jobs deserialized/executed; no queue cleanup or deletion requested. '
                       'Review local publishers and capture final ACLs after drain before ownership changes. '
                       'Share only this summary, never the private unit-definition files.')
    (directory / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    return summary


if __name__ == '__main__':
    os.umask(0o077)
    directory = None
    try:
        if os.geteuid() != 0:
            raise ValueError('Run with the existing production venv as root for private process metadata')
        directory = Path(tempfile.mkdtemp(prefix='fastvideos-migration-ready.', dir='/root'))
        print(json.dumps(inspect(directory), indent=2))
    except Exception as error:
        # Deliberately omit exception text: connection/command errors may include secrets.
        print(json.dumps({'decision': 'STOP_NO_MIGRATION', 'error_type': type(error).__name__,
                          'private_evidence_directory': str(directory) if directory else None,
                          'configuration_or_service_changes': False}))
        raise SystemExit(1)
