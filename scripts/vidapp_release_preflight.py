#!/usr/bin/env python3
"""Check prepared FastVideos unit paths, reviewed media binaries and disk reserve."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

from vidapp_release_hooks import read_config


def verify(settings, previous, candidate):
    current = Path(settings["current"])
    if not current.is_symlink() or current.resolve() != previous:
        raise ValueError("Current release does not match the preflight baseline")
    if previous.parent != candidate.parent:
        raise ValueError("Both releases must be in the same immutable directory")
    for service in settings["units"]:
        if service.startswith("-") or not service.endswith(".service"):
            raise ValueError("Use literal service names")
        props = subprocess.run(
            ["systemctl", "show", service, "-p", "WorkingDirectory", "-p", "ExecStart", "-p", "User"],
            capture_output=True, text=True, check=True, timeout=5,
        ).stdout.splitlines()
        values = dict(line.split("=", 1) for line in props if "=" in line)
        if values.get("User", "") in ("", "root", "0"):
            raise ValueError("Web and media workers must use a dedicated unprivileged user")
        if values.get("WorkingDirectory") != str(current):
            raise ValueError("Unit must use the current symlink")
        if f"path={current}/.venv/bin/" not in values.get("ExecStart", ""):
            raise ValueError("Unit must use an executable inside the active release")
    for name in ("ffmpeg", "ffprobe"):
        binary = Path(settings["media_bin_dir"]) / name
        resolved = binary.resolve(strict=True)
        if any(path.stat().st_uid != 0 or path.stat().st_mode & 0o022
               for path in (resolved, *resolved.parents)):
            raise ValueError("Media tools must live on a protected operator path")
        with resolved.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        shadow = candidate / ".venv/bin" / name
        if shadow.exists() and shadow.resolve() != resolved:
            raise ValueError("Candidate virtual environment shadows the approved media tool")
        if not os.access(resolved, os.X_OK) or digest != settings["media_sha256"][name]:
            raise ValueError("Media executable does not match the approved build")
    for path in settings["disk_paths"]:
        if shutil.disk_usage(path).free < settings.get("min_free_gib", 4) * 1024**3:
            raise ValueError("Insufficient deployment disk reserve")


if __name__ == "__main__":
    try:
        verify(read_config(Path(os.environ["FASTVIDEOS_HOOK_CONFIG"])),
               Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, KeyError, ValueError, IndexError, subprocess.SubprocessError) as error:
        print("Release preflight refused:", type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
