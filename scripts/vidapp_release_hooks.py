#!/usr/bin/env python3
"""FastVideos cutover hooks. Use a protected operator configuration file."""

import fcntl
import hashlib
import tempfile
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlsplit

from redis import Redis
from rq import Queue
from rq.registry import DeferredJobRegistry, ScheduledJobRegistry, StartedJobRegistry


def assert_idle(queues):
    for item in queues:
        endpoint = urlsplit(item["redis_url"])
        if endpoint.scheme not in ("redis", "rediss") or endpoint.hostname not in (
            "127.0.0.1", "::1", "localhost",
        ):
            raise ValueError("Configure local Redis endpoints only")
        redis = Redis.from_url(item["redis_url"], socket_timeout=3, socket_connect_timeout=3)
        try:
            queue = Queue(item["name"], connection=redis)
            registries = (StartedJobRegistry, ScheduledJobRegistry, DeferredJobRegistry)
            if queue.count or any(registry(queue=queue).get_job_count(cleanup=False) for registry in registries):
                return False
        finally:
            redis.close()
    return True


def run(argv):
    subprocess.run(argv, check=True, timeout=100, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


def check_ingress(argv, names):
    result = subprocess.run(argv, check=True, timeout=100, capture_output=True, text=True)
    for line in result.stderr.splitlines():
        if "conflicting server name" in line and any(f'"{name}"' in line for name in names):
            raise ValueError("Duplicate FastVideos Nginx server name")


def read_config(path):
    if path.is_symlink() or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
        raise ValueError("Hook config must be private and operator-owned")
    return json.loads(path.read_text())


def smoke_receipt(config, gate):
    metadata = gate.stat()
    pids = {}
    for unit in config['units']:
        result = subprocess.run(['systemctl', 'show', unit, '-p', 'MainPID', '--value'],
                                capture_output=True, text=True, check=True, timeout=5)
        pid = int(result.stdout.strip())
        if pid <= 0:
            raise ValueError('Required service is inactive')
        pids[unit] = pid
    return {'gate': [metadata.st_dev, metadata.st_ino, metadata.st_mtime_ns],
            'config': hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
            'pids': pids}


def save_smoke_receipt(config, gate, expected=None):
    current = smoke_receipt(config, gate)
    if expected is not None and current != expected:
        raise ValueError("Services or gate changed during smoke verification")
    receipt = dict(current, verified_at=time.time())
    fd, temporary = tempfile.mkstemp(prefix='.smoke-', dir=gate.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(receipt, stream)
        os.replace(temporary, gate.parent / '.verified-smoke.json')
    finally:
        Path(temporary).unlink(missing_ok=True)


def validate_smoke_receipt(config, gate):
    receipt_path = gate.parent / '.verified-smoke.json'
    receipt = read_config(receipt_path)
    age = time.time() - receipt.pop('verified_at')
    if not 0 <= age <= 120 or receipt != smoke_receipt(config, gate):
        raise ValueError('Fresh smoke verification required before reopening admission')


def verify_units(config, value):
    requested = json.loads(value)
    configured = config.get("units", [])
    if (not isinstance(requested, list) or not requested
            or any(not isinstance(unit, str) for unit in requested)
            or len(set(requested)) != len(requested)
            or sorted(requested) != sorted(configured)):
        raise ValueError("Cutover services differ from the protected hook configuration")


def hooks(config, action, args):
    gate = Path(config["gate"])
    if (not gate.is_absolute() or gate.is_symlink()
            or gate.parent.stat().st_uid != os.geteuid()
            or gate.parent.stat().st_mode & 0o022):
        raise ValueError("Use a protected absolute maintenance gate path")
    if action == "contract":
        if len(args) != 1:
            raise ValueError('Contract requires the exact cutover service list as JSON')
        verify_units(config, args[0])
    elif action == "preflight":
        if len(args) != 3:
            raise ValueError("Preflight requires OLD NEW and the exact cutover service list as JSON")
        verify_units(config, args[2])
        if not config.get("queues"):
            raise ValueError("Configure every active processing queue")
        check_ingress(config["nginx_test"], config.get("nginx_names", [
            "fastvideosdownloader.com", "www.fastvideosdownloader.com",
        ]))
        run([*config["verify_release"], *args[:2]])
    elif action == "enter":
        # The public Nginx vhost uses the file's existence, without a reload.
        (gate.parent / '.verified-smoke.json').unlink(missing_ok=True)
        gate.touch(mode=0o600, exist_ok=True)
    elif action in ("drain", "quarantine"):
        if not gate.is_file():
            raise ValueError("Close public admission first")
        deadline = time.monotonic() + (config.get("drain_seconds", 1200) if action == "drain" else 0)
        while not assert_idle(config["queues"]):
            if time.monotonic() >= deadline:
                raise RuntimeError("Queues are not idle; preserve maintenance and inspect outstanding jobs")
            time.sleep(2)
    elif action == "smoke":
        (gate.parent / ".verified-smoke.json").unlink(missing_ok=True)
        before = smoke_receipt(config, gate) if gate.is_file() else None
        run([*config["verify_release"], "--runtime"])
        run([*config["smoke"], *args])
        if gate.is_file():
            save_smoke_receipt(config, gate, expected=before)
    elif action == "leave":
        if gate.exists():
            validate_smoke_receipt(config, gate)
            run([*config["verify_release"], "--runtime"])
            gate.unlink()
            (gate.parent / '.verified-smoke.json').unlink(missing_ok=True)
    else:
        raise ValueError("Unknown release hook")


def main():
    try:
        # Put a stable wrapper outside current so both revisions share the hooks.
        path = Path(os.environ["FASTVIDEOS_HOOK_CONFIG"])
        config = read_config(path)
        with (Path(config["gate"]).parent / ".hook.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            hooks(config, sys.argv[1], sys.argv[2:])
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        # Redis URLs and protected argv must never appear in operator output.
        print("Release hook refused:", type(error).__name__, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
