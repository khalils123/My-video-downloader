#!/usr/bin/env python3
"""Run the legacy Media Tools contract through a private loopback origin."""
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

import requests

from vidapp_release_hooks import read_config


def run(settings):
    origin = settings["canary_origin"]
    url = urlsplit(origin)
    if (url.scheme not in ("http", "https") or url.hostname != "127.0.0.1"
            or url.username or url.password or url.path or url.query or url.fragment):
        raise ValueError("Use a private loopback origin")
    fixture = Path(settings["canary_fixture"])
    if not fixture.is_file() or fixture.stat().st_size > 2 * 1024**2:
        raise ValueError("Use a short known fixture under 2 MiB")
    with requests.Session() as session:
        session.trust_env = False
        session.verify = settings.get("canary_ca", True)
        if settings.get("canary_auth"):
            session.auth = tuple(settings["canary_auth"])

        def request(method, path, status, **kwargs):
            result = session.request(method, origin + path, allow_redirects=False,
                                     timeout=(3, 10), **kwargs)
            if result.status_code != status:
                raise RuntimeError("Unexpected canary HTTP status")
            return result

        for path in ("/healthz", "/", "/tools/"):
            request("GET", path, 200)
        with fixture.open("rb") as media:
            task = request("POST", "/tools/api/process", 202, data={"operation": "compress"},
                           files={"file": (fixture.name, media)}).json()["id"]
        if not isinstance(task, str) or len(task) != 32 or any(c not in "0123456789abcdef" for c in task):
            raise RuntimeError("Invalid canary task identifier")
        deadline = time.monotonic() + 70
        while time.monotonic() < deadline:
            status = request("GET", f"/tools/api/status/{task}", 200).json()["status"]
            if status == "done":
                with request("GET", f"/tools/api/file/{task}", 200, stream=True) as download:
                    if not download.headers.get("Content-Type", "").startswith("video/"):
                        raise RuntimeError("Canary output is not video")
                    if next(download.iter_content(64), b""):
                        return
                break
            if status == "error":
                break
            time.sleep(1)
        raise RuntimeError("Canary media operation failed or exceeded its time budget")


if __name__ == "__main__":
    try:
        run(read_config(Path(os.environ["FASTVIDEOS_HOOK_CONFIG"])))
    except (OSError, KeyError, ValueError, RuntimeError, TypeError, requests.RequestException) as error:
        print("Private canary failed:", type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
