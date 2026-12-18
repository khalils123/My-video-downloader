import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch
import pytest
from studio import jobs, media
from studio.cancellation import check, lease_cancelled


def test_lost_capacity_lease_cancels_work_and_resets_context():
    stopped = Mock(); stopped.wait.return_value = False
    cancelled = threading.Event()
    lock = Mock(); lock.acquire.return_value = True
    lock.extend.side_effect = RuntimeError('Redis unavailable')
    conn = Mock(); conn.lock.return_value = lock
    def thread(target, daemon):
        return SimpleNamespace(start=target, join=lambda timeout: None)
    with patch.object(jobs, 'connection', return_value=conn), \
         patch.object(jobs.threading, 'Event', side_effect=[stopped, cancelled]), \
         patch.object(jobs.threading, 'Thread', side_effect=thread):
        with pytest.raises(ValueError, match='capacity lease lost'):
            with jobs.capacity({'slots': 1, 'available_gb': 2}):
                check()
    assert lease_cancelled.get() is None
    lock.release.assert_called_once()


def test_running_media_child_stops_after_lease_loss(tmp_path):
    cancelled = threading.Event()
    token = lease_cancelled.set(cancelled)
    pid_file = tmp_path / 'child.pid'
    timer = threading.Timer(0.4, cancelled.set)
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(ValueError, match='capacity lease lost'):
            media.run([sys.executable, '-c', 'import os,time,pathlib; pathlib.Path(' + repr(str(pid_file)) + ').write_text(str(os.getpid())); time.sleep(30)'], timeout=20)
    finally:
        timer.cancel(); timer.join(); lease_cancelled.reset(token)
    assert time.monotonic() - start < 5
    assert pid_file.is_file()
    process = Path('/proc') / pid_file.read_text()
    if process.exists():
        assert next(line for line in (process / 'status').read_text().splitlines() if line.startswith('State:')).split()[1] == 'Z'
