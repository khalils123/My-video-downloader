#!/usr/bin/env python3
"""Observe already-authorized maintenance drain. Never changes gate or queues."""
import json
import os
from pathlib import Path
import socket
import time
import uuid
from urllib.parse import urlsplit

import requests
from redis import Redis
from rq import Queue
from rq.registry import DeferredJobRegistry, ScheduledJobRegistry, StartedJobRegistry
from prepare_maintenance_phases import UNITS, private_config, service_properties


def counts(connection, expected_pids):
    workers = []
    for key in connection.smembers('rq:workers'):
        row = {k.decode(): v.decode() for k, v in connection.hgetall(key).items()}
        if row and row.get('hostname') == socket.gethostname() and int(row.get('pid', '0')) in expected_pids:
            workers.append(row)
    if len(workers) != 2 or {int(w['pid']) for w in workers} != set(expected_pids):
        raise ValueError('Both expected worker registrations required')
    if any(w.get('queues') != 'video-downloader' for w in workers):
        raise ValueError('Unexpected worker queue')
    queue = Queue('video-downloader', connection=connection)
    result = {'queued': queue.count, 'workers_with_current_job': sum(bool(w.get('current_job')) for w in workers)}
    for label, registry in [('started', StartedJobRegistry), ('scheduled', ScheduledJobRegistry), ('deferred', DeferredJobRegistry)]:
        result[label] = registry(queue=queue).get_job_count(cleanup=False)
    return result


def observe():
    if os.geteuid() != 0:
        raise ValueError('Root required')
    settings = private_config()
    gate = Path(settings['gate'])
    endpoint = settings['queues']
    if len(endpoint) != 1 or endpoint[0]['name'] != 'video-downloader':
        raise ValueError('Legacy queue only')
    url = urlsplit(endpoint[0]['redis_url'])
    if url.scheme != 'redis' or url.hostname not in ('localhost', '127.0.0.1', '::1') or url.path != '/0':
        raise ValueError('Expected local Redis DB0')
    pids = [int(service_properties(unit)['MainPID']) for unit in UNITS[1:]]
    if min(pids) <= 0:
        raise ValueError('Both workers must remain running')
    deadline = time.monotonic() + min(int(settings.get('drain_seconds', 1200)), 1200)
    stable = 0
    with Redis.from_url(endpoint[0]['redis_url'], socket_timeout=3, socket_connect_timeout=3) as connection, requests.Session() as session:
        session.trust_env = False
        while time.monotonic() < deadline:
            if not gate.is_file() or gate.is_symlink():
                raise ValueError('Existing authorized maintenance gate required')
            # Check actual public rejection on every observation; file presence
            # alone does not prove Nginx is using the gate.
            response = session.get('https://fastvideosdownloader.com/tools/api/status/' + uuid.uuid4().hex,
                                   allow_redirects=False, timeout=(3, 10))
            if response.status_code != 503:
                raise ValueError('Public admission not closed')
            response.close()
            current = counts(connection, pids)
            stable = stable + 1 if not any(current.values()) else 0
            if stable == 3:
                print(json.dumps({'status': 'THREE_IDLE_OBSERVATIONS', 'counts': current,
                    'condition': 'Valid only while ingress stays closed and all other publishers remain paused'}))
                return
            time.sleep(2)
    raise RuntimeError('Drain deadline exceeded; preserve gate and inspect jobs without killing workers')


if __name__ == '__main__':
    try:
        import sys
        if sys.argv[1:] != ['--observe-authorized-drain']:
            raise ValueError('Separate maintenance authorization and publisher pause required')
        observe()
    except Exception as error:
        print('Drain observation failed: ' + type(error).__name__ + '; gate and queues unchanged')
        raise SystemExit(1)
