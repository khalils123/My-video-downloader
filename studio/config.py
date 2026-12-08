"""Configuration is read by both Flask and standalone RQ workers."""
import os
from pathlib import Path
import redis


def root():
    return Path(os.getenv('STUDIO_DATA_DIR', '/var/lib/fastvideos-studio')).resolve()


def connection():
    url = os.getenv('STUDIO_REDIS_URL')
    if url:
        return redis.Redis.from_url(url)
    return redis.Redis(host=os.getenv('REDIS_HOST', 'localhost'),
                       port=int(os.getenv('REDIS_PORT', '6379')),
                       db=int(os.getenv('STUDIO_REDIS_DB', '1')))


def setting(name, default):
    return int(os.getenv('STUDIO_' + name, str(default)))


def project_dir(pid):
    import re
    if not re.fullmatch(r'[a-f0-9]{32}', pid):
        raise ValueError('Invalid project ID')
    return root() / 'projects' / pid
