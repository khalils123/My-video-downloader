"""Linux child launcher: kill orphaned media/download processes when their worker dies."""

import ctypes
import os
import signal
import sys
import subprocess


def main():
    parent = os.getppid()
    if parent == 1:
        raise SystemExit(1)
    if os.getpgrp() != os.getpid():
        os.setsid()

    def terminate(*_):
        os.killpg(os.getpgrp(), signal.SIGKILL)

    signal.signal(signal.SIGTERM, terminate)
    if sys.platform.startswith("linux"):
        # Keep a guardian alive so parent death also kills grandchildren in this process group.
        if ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "Cannot protect child lifetime")
        if os.getppid() != parent:
            raise SystemExit(1)
    child = subprocess.Popen(sys.argv[1:])
    code = child.wait()
    raise SystemExit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
