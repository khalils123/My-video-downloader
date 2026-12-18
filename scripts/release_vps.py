#!/usr/bin/env python3
"""Cut over a prepared release. Install and review the hooks before use."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class ReleaseError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def command(*args, timeout=60, **kwargs):
    return subprocess.run(args, check=True, timeout=timeout, **kwargs)


def root_owned(path):
    if any(p.stat().st_uid != 0 or p.stat().st_mode & 0o022 for p in (path, *path.parents)):
        raise ReleaseError("Release controls must be root-owned and protected")


def switch(current, release):
    # The temporary symlink lives on the same filesystem as current.
    with tempfile.TemporaryDirectory(prefix=".cutover-", dir=current.parent) as temp:
        link = Path(temp) / "current"
        link.symlink_to(release)
        os.replace(link, current)


def health(url, attempts=20):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    for attempt in range(attempts):
        try:
            with opener.open(url, timeout=3) as response:
                data = json.loads(response.read(16384))
            checks = data.get("checks", {})
            if data.get("status") == "ok" and all(
                checks.get(key) == "ok" for key in ("redis", "disk", "database")
            ):
                return
        except (OSError, ValueError, AttributeError):
            pass
        if attempt + 1 < attempts:
            time.sleep(2)
    raise ReleaseError("Application health check did not pass")


def verify_backup(directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("status") != "VERIFIED_FOR_LISTED_PATHS" or manifest.get("issues"):
        raise ReleaseError("Backup scope verification failed")
    if not manifest.get("sqlite_snapshots") or not manifest.get("redis_snapshots"):
        raise ReleaseError("Backup is missing SQLite or Redis evidence")
    required = {"manifest.json", "files.tar.gz"}
    required.update(item["file"] for item in manifest["redis_snapshots"])
    listed = set()
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        match = re.fullmatch(r"[a-f0-9]{64}  ([A-Za-z0-9_.-]+)", line)
        if not match or match[1] in (".", "..") or (directory / match[1]).is_symlink():
            raise ReleaseError("Invalid backup checksum entry")
        listed.add(match[1])
    if not required <= listed:
        raise ReleaseError("Backup checksums omit required files")
    command("sha256sum", "--check", "--strict", "--quiet", "SHA256SUMS", cwd=directory)


def backup(previous, helper, backup_root, includes):
    before = set(backup_root.iterdir())
    args = [sys.executable, str(helper), "--app-dir", str(previous), "--output-dir", str(backup_root)]
    for path in includes:
        args.extend(("--include", str(path)))
    command(*args, timeout=7200, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    new = [p for p in set(backup_root.iterdir()) - before if p.is_dir() and not p.is_symlink()]
    if len(new) != 1:
        raise ReleaseError("Cannot identify the fresh backup directory")
    verify_backup(new[0])
    print("Fresh backup verified:", new[0], flush=True)


def cutover(current, previous, release, services, hooks, health_url, create_backup):
    # Hooks share the site's reviewed maintenance mechanism. The health URL
    # and canary must remain reachable through a private path during maintenance.
    # Old hooks reject this action, preventing a silent partial protocol upgrade.
    command(str(hooks), "contract", json.dumps(sorted(services)), timeout=30)
    command(str(hooks), "preflight", str(previous), str(release), json.dumps(sorted(services)), timeout=120)
    command(str(hooks), "enter", timeout=60)
    switching = False
    try:
        command(str(hooks), "drain", timeout=1800)
        health(health_url)
        create_backup()
        switching = True
        command("systemctl", "stop", *services, timeout=120)
        switch(current, release)
        command("systemctl", "start", *services, timeout=120)
        health(health_url)
        command(str(hooks), "smoke", "candidate", timeout=120)
        command(str(hooks), "leave", timeout=60)
    except BaseException:
        if switching:
            try:
                command(str(hooks), "enter", timeout=60)
                command(str(hooks), "quarantine", timeout=1800)
                command("systemctl", "stop", *services, timeout=120)
                switch(current, previous)
                command("systemctl", "start", *services, timeout=120)
                health(health_url)
                command(str(hooks), "smoke", "previous", timeout=120)
                command(str(hooks), "leave", timeout=60)
                print("Previous release restored and verified.", file=sys.stderr)
            except BaseException as error:
                raise ReleaseError("Rollback failed. Confirm maintenance isolation and recover manually.") from error
        else:
            print("No cutover attempted. Review the failure before leaving maintenance.", file=sys.stderr)
        raise


def interrupted(_signum, _frame):
    raise ReleaseError("Cutover interrupted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/opt/fastvideos"))
    parser.add_argument("--apply-revision", required=True, help="Approved full Git commit SHA")
    parser.add_argument("--hooks", required=True, type=Path)
    parser.add_argument("--backup-root", type=Path, default=Path("/root/fastvideos-backups"))
    parser.add_argument("--include", type=Path, action="append", required=True)
    parser.add_argument("--service", action="append", required=True)
    parser.add_argument("--health-url", required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Operator execution requires root")
    if not re.fullmatch(r"[a-f0-9]{40}", args.apply_revision):
        parser.error("Use a full approved revision SHA")
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}/healthz", args.health_url):
        parser.error("Use a private 127.0.0.1 health URL")
    if any(not re.fullmatch(r"[a-zA-Z0-9_.@-]+\.service", service)
           or service.startswith("-") for service in args.service):
        parser.error("Specify explicit systemd service unit names")
    if not args.root.is_absolute() or not args.backup_root.is_absolute():
        parser.error("Use absolute paths")

    root = args.root.resolve(strict=True)
    releases = (root / "releases").resolve(strict=True)
    current = root / "current"
    if not current.is_symlink():
        raise ReleaseError("Install the immutable release layout before using cutover")
    release = (releases / args.apply_revision).resolve(strict=True)
    hooks = args.hooks.resolve(strict=True)
    backup_root = args.backup_root.resolve(strict=True)
    if backup_root.stat().st_mode & 0o077:
        raise ReleaseError("Backup root must be private")
    for path in (root, releases, release, hooks, backup_root):
        root_owned(path)
    if release.parent != releases or not (release / ".venv/bin/python").is_file():
        raise ReleaseError("Prepared candidate is missing or outside releases")
    if (release / ".release-revision").read_text().strip() != args.apply_revision:
        raise ReleaseError("Prepared release revision does not match approval")
    helper = (release / "scripts/backup_vps.py").resolve(strict=True)
    root_owned(helper)
    if not helper.is_relative_to(release):
        raise ReleaseError("Backup helper must be inside the release")
    if any(not path.is_absolute() or not path.exists() for path in args.include):
        raise ReleaseError("Verify explicit backup paths before the cutover")
    os.umask(0o077)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupted)
    with (root / ".release.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = current.resolve(strict=True)
        if previous == release or previous.parent != releases:
            raise ReleaseError("Previous release must be a distinct immutable directory")
        root_owned(previous)
        cutover(
            current, previous, release, args.service, hooks, args.health_url,
            lambda: backup(previous, helper, backup_root, args.include),
        )
    print("Candidate services and smoke checks passed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, ReleaseError, subprocess.SubprocessError) as exc:
        print(f"Cutover failed: {exc if isinstance(exc, ReleaseError) else type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
