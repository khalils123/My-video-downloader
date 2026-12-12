#!/usr/bin/env python3
"""FastVideos cutover hooks. Use a protected operator configuration file."""

import fcntl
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


def hooks(config, action, args):
    gate = Path(config["gate"])
    if (not gate.is_absolute() or gate.is_symlink()
            or gate.parent.stat().st_uid != os.geteuid()
            or gate.parent.stat().st_mode & 0o022):
        raise ValueError("Use a protected absolute maintenance gate path")
    if action == "preflight":
        check_ingress(config["nginx_test"], config.get("nginx_names", [
            "fastvideosdownloader.com", "www.fastvideosdownloader.com",
        ]))
        run([*config["verify_release"], *args])
        if not config["queues"]:
            raise ValueError("Configure both legacy and Studio queues")
    elif action == "enter":
        # The public Nginx vhost uses the file's existence, without a reload.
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
        run([*config["verify_release"], "--runtime"])
        run([*config["smoke"], *args])
    elif action == "leave":
        gate.unlink(missing_ok=True)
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
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        # Redis URLs and protected argv must never appear in operator output.
        print("Release hook refused:", type(error).__name__, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
