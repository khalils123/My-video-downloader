"""Configuration is read by both Flask and standalone RQ workers."""

import os
from pathlib import Path
import redis
from functools import lru_cache


def root():
    return Path(os.getenv("STUDIO_DATA_DIR", "/var/lib/fastvideos-studio")).resolve()


@lru_cache(maxsize=8)
def _connection(url, host, port, database):
    if url:
        return redis.Redis.from_url(url, socket_connect_timeout=5, health_check_interval=30)
    return redis.Redis(
        host=host, port=port, db=database, socket_connect_timeout=5, health_check_interval=30
    )


def connection():
    return _connection(
        os.getenv("STUDIO_REDIS_URL"),
        os.getenv("REDIS_HOST", "localhost"),
        int(os.getenv("REDIS_PORT", "6379")),
        int(os.getenv("STUDIO_REDIS_DB", "1")),
    )


def setting(name, default):
    return int(os.getenv("STUDIO_" + name, str(default)))


def project_dir(pid):
    import re

    if not re.fullmatch(r"[a-f0-9]{32}", pid):
        raise ValueError("Invalid project ID")
    return root() / "projects" / pid
