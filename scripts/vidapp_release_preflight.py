#!/usr/bin/env python3
"""Check prepared FastVideos unit paths, reviewed media binaries and disk reserve."""
import hashlib
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys

from vidapp_release_hooks import read_config


def verify_media_path(environment, media_dir):
    """systemctl Environment is shell-quoted; never print its secret values."""
    values = dict(item.split("=", 1) for item in shlex.split(environment) if "=" in item)
    entries = values.get("PATH", "").split(":")
    if entries[0] != str(media_dir) or any(not p.startswith("/") for p in entries):
        raise ValueError("Units must put the approved media directory first in an absolute PATH")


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
            ["systemctl", "show", service, "-p", "WorkingDirectory", "-p", "ExecStart", "-p", "User", "-p", "Environment", "-p", "MainPID"],
            capture_output=True, text=True, check=True, timeout=5,
        ).stdout.splitlines()
        values = dict(line.split("=", 1) for line in props if "=" in line)
        if values.get("User", "") in ("", "root", "0"):
            raise ValueError("Web and media workers must use a dedicated unprivileged user")
        if values.get("WorkingDirectory") != str(current):
            raise ValueError("Unit must use the current symlink")
        if f"path={current}/.venv/bin/" not in values.get("ExecStart", ""):
            raise ValueError("Unit must use an executable inside the active release")
        verify_media_path(values.get("Environment", ""), settings["media_bin_dir"])
        # EnvironmentFile can override Environment. Inspect only PATH without
        # printing the process environment (which can contain credentials).
        pid = int(values.get("MainPID", "0"))
        if pid <= 0:
            if service not in settings.get("baseline_inactive_units", []):
                raise ValueError("Baseline unit is unexpectedly inactive")
            # Deliberately stopped pilot units need a baseline exception and a
            # post-start verification before admission can be reopened.
        else:
            verify_process_media_path(pid, settings["media_bin_dir"])
    for name in ("ffmpeg", "ffprobe"):
        binary = Path(settings["media_bin_dir"]) / name
        resolved = binary.resolve(strict=True)
        if any(path.stat().st_uid != 0 or path.stat().st_mode & 0o022
               for path in (binary, *binary.parents, resolved, *resolved.parents)):
            raise ValueError("Media tools must live on a protected operator path")
        with resolved.open("rb") as stream:
            checksum = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                checksum.update(block)
            digest = checksum.hexdigest()
        for release in (previous, candidate):
            shadow = release / ".venv/bin" / name
            if shadow.is_symlink() or shadow.exists():
                if shadow.resolve() != resolved:
                    raise ValueError("Release virtual environment shadows the approved media tool")
        if not os.access(resolved, os.X_OK) or digest != settings["media_sha256"][name]:
            raise ValueError("Media executable does not match the approved build")
    for path in settings["disk_paths"]:
        if shutil.disk_usage(path).free < settings.get("min_free_gib", 4) * 1024**3:
            raise ValueError("Insufficient deployment disk reserve")


def verify_process_media_path(pid, media_dir):
    environment = dict(entry.split(b"=", 1) for entry in
                       Path(f"/proc/{pid}/environ").read_bytes().split(b"\0") if b"=" in entry)
    verify_media_path("PATH=" + shlex.quote(environment.get(b"PATH", b"").decode()), media_dir)


def verify_runtime(settings):
    for service in settings["units"]:
        result = subprocess.run(["systemctl", "show", service, "-p", "MainPID", "--value"],
                                capture_output=True, text=True, check=True, timeout=5)
        pid = int(result.stdout.strip())
        if pid <= 0:
            raise ValueError("Required release service is inactive")
        verify_process_media_path(pid, settings["media_bin_dir"])


if __name__ == "__main__":
    try:
        settings = read_config(Path(os.environ["FASTVIDEOS_HOOK_CONFIG"]))
        if sys.argv[1:] == ["--runtime"]:
            verify_runtime(settings)
        else:
            verify(settings, Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, KeyError, ValueError, IndexError, subprocess.SubprocessError) as error:
        print("Release preflight refused:", type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
