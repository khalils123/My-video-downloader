#!/usr/bin/env python3
"""Private, additive backup of selected VPS paths; never restore or restart services.

Run as root on the VPS, not on a development computer. See docs/VPS-BACKUP.md.
Python's standard library is sufficient; Redis snapshots require redis-cli and
redis-check-rdb. No application modules or environment files are executed.
"""

import argparse
from contextlib import closing
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import unquote, urlsplit

GIB = 1024**3
DEFAULT_PATHS = (
    "/var/lib/vidcapture",
    "/var/lib/fastvideos-studio",
    "/etc/nginx",
    "/etc/redis",
    "/etc/letsencrypt",
    "/etc/fastvideos",
)
DATA_KEYS = {
    "DOWNLOAD_DIR",
    "STUDIO_DATA_DIR",
    "MEDIA_TOOLS_DIR",
    "MEDIA_TOOLS_DATA_DIR",
    "UPLOAD_DIR",
    "UPLOAD_FOLDER",
    "TOOLS_DIR",
    "TOOLS_DATA_DIR",
    "LIBRARY_DB",
    "DATABASE_PATH",
    "DB_PATH",
}


class BackupError(Exception):
    pass


def run_read(command, timeout=20, env=None):
    result = subprocess.run(command, capture_output=True, timeout=timeout, env=env)
    if result.returncode:
        # Command output can contain credentials: never include it in exceptions.
        raise BackupError("Command failed: " + Path(command[0]).name)
    return result.stdout


def private_write(path, data):
    with open(path, "xb") as output:
        os.chmod(path, 0o600)
        output.write(data if isinstance(data, bytes) else data.encode())


def private_directory(path):
    path = Path(path)
    if path.is_symlink():
        raise BackupError("Backup directory must not be a symlink")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.stat()
    if info.st_uid != os.geteuid():
        raise BackupError("Backup directory must belong to the current user")
    os.chmod(path, 0o700)
    return path.resolve()


def discover_services(out, issues):
    """Capture secrets privately, return data locations and Redis connection settings."""
    paths, environments = [], []
    units = {
        "vidapp.service",
        "vidapp-worker@1.service",
        "vidapp-worker@2.service",
        "nginx.service",
        "redis-server.service",
    }
    try:
        listing = run_read(
            [
                "systemctl",
                "list-units",
                "vidapp*",
                "--all",
                "--plain",
                "--no-legend",
                "--no-pager",
            ]
        )
        units.update(
            line.split()[0]
            for line in listing.decode().splitlines()
            if line.split() and line.split()[0].endswith(".service")
        )
    except (OSError, BackupError, subprocess.TimeoutExpired):
        issues.append(
            "Service discovery failed; service configuration coverage is incomplete"
        )
    for index, unit in enumerate(sorted(units)):
        try:
            raw = run_read(
                [
                    "systemctl",
                    "show",
                    unit,
                    "--no-pager",
                    "--property=MainPID,WorkingDirectory,FragmentPath,DropInPaths,EnvironmentFiles,Environment,ExecStart,User,Group,UnitFileState",
                ]
            )
            private_write(
                out / f"service-{index}.txt", unit + "\n" + raw.decode(errors="replace")
            )
            props = dict(
                line.split("=", 1)
                for line in raw.decode(errors="replace").splitlines()
                if "=" in line
            )
            if not props.get("FragmentPath"):
                issues.append(f"Service definition missing: {unit}")
                continue
            application_service = unit.startswith("vidapp")
            for key in (
                ("FragmentPath", "WorkingDirectory")
                if application_service
                else ("FragmentPath",)
            ):
                name = props.get(key, "")
                if name.startswith("/"):
                    paths.append(Path(name))
            for value in shlex.split(
                props.get("DropInPaths", "").replace("\\x", "\\\\x")
            ):
                name = re.sub(
                    r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), value
                )
                if name.startswith("/"):
                    paths.append(Path(name))
            env_files = props.get("EnvironmentFiles", "")
            matched = list(
                re.finditer(r"(.+?)\s+\(ignore_errors=(?:yes|no)\)(?:\s+|$)", env_files)
            )
            if env_files and not matched:
                issues.append(
                    f"Environment file locations require manual review: {unit}"
                )
            for match in matched:
                name = re.sub(
                    r"\\x([0-9a-fA-F]{2})",
                    lambda m: chr(int(m[1], 16)),
                    match[1].strip(),
                )
                candidate = Path(name)
                if candidate.is_absolute() and candidate.exists():
                    paths.append(candidate)
                else:
                    issues.append(f"An environment file could not be captured: {unit}")
            pid = int(props.get("MainPID", "0"))
            if pid and application_service:
                raw_env = Path(f"/proc/{pid}/environ").read_bytes()
                private_write(out / f"runtime-environment-{index}.bin", raw_env)
                environment = dict(
                    item.decode(errors="replace").split("=", 1)
                    for item in raw_env.split(b"\0")
                    if b"=" in item
                )
                environments.append(environment)
                for key in DATA_KEYS:
                    value = environment.get(key, "")
                    if value.startswith("/"):
                        if Path(value).exists():
                            paths.append(Path(value))
                        else:
                            issues.append(f"Configured data path is missing ({key})")
            elif application_service:
                issues.append(
                    f"Runtime data locations could not be checked for inactive service: {unit}"
                )
        except (OSError, ValueError, BackupError, subprocess.TimeoutExpired):
            issues.append(f"Service capture incomplete: {unit}")
    return paths, environments


def inventory(roots, destination, max_files=200000):
    """Preserve symlinks without traversing arbitrary targets. Resolve top-level roots."""
    entries = {}
    sources = []
    destination = Path(destination).resolve()
    for source in roots:
        source = Path(os.path.abspath(source))
        resolved = source.resolve(strict=True)
        if len(resolved.parts) < 3 or resolved in (
            Path("/var/lib"),
            Path("/var/lib/redis"),
        ):
            raise BackupError(
                "Refusing an overly broad source or raw Redis persistence directory"
            )
        if (
            resolved == destination
            or resolved in destination.parents
            or destination in resolved.parents
        ):
            raise BackupError("Source and backup directory must not overlap")
        if source != resolved:
            # Capture each link in a release-style /opt/vidapp -> releases/... chain.
            cursor = source
            seen = set()
            while cursor.is_symlink():
                if cursor in seen:
                    raise BackupError("Symlink loop in source")
                seen.add(cursor)
                entries[cursor] = cursor.lstat()
                target = Path(os.readlink(cursor))
                cursor = (
                    target
                    if target.is_absolute()
                    else Path(os.path.abspath(cursor.parent / target))
                )
        sources.append(resolved)
        todo = [resolved]
        while todo:
            path = todo.pop()
            if path in entries:
                continue
            info = path.lstat()
            entries[path] = info
            if len(entries) > max_files:
                raise BackupError(
                    "Too many files; use an operator-managed volume snapshot"
                )
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as children:
                    todo.extend(Path(entry.path) for entry in children)
    return entries, sorted(set(sources))


def is_sqlite(path):
    with open(path, "rb") as source:
        return source.read(16) == b"SQLite format 3\0"


def snapshot_sqlite(source, destination, timeout=180, reserve=0, max_bytes=None):
    deadline = time.monotonic() + timeout

    def progress(*_):
        if time.monotonic() > deadline:
            raise BackupError("SQLite snapshot exceeded its time limit")
        if shutil.disk_usage(Path(destination).parent).free < reserve:
            raise BackupError("SQLite snapshot stopped to preserve free disk space")
        if max_bytes is not None and Path(destination).stat().st_size > max_bytes:
            raise BackupError("SQLite snapshot exceeded its size limit")

    with closing(
        sqlite3.connect(
            Path(source).resolve().as_uri() + "?mode=ro", uri=True, timeout=5
        )
    ) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst, pages=256, progress=progress, sleep=0.05)
            dst.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
            if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise BackupError("SQLite verification failed")


class CheckedWriter:
    def __init__(self, stream, directory, max_bytes, reserve):
        self.stream, self.directory = stream, directory
        self.max_bytes, self.reserve = max_bytes, reserve
        self.written = 0
        self.next_check = 0

    def write(self, data):
        self.written += len(data)
        if self.written > self.max_bytes:
            raise BackupError("Archive size limit exceeded")
        if self.written >= self.next_check:
            if shutil.disk_usage(self.directory).free < self.reserve:
                raise BackupError("Backup stopped to preserve free disk space")
            self.next_check = self.written + 8 * 1024**2
        return self.stream.write(data)


def archive_files(entries, output, issues, max_bytes, reserve):
    databases = set()
    for path, info in entries.items():
        if stat.S_ISREG(info.st_mode) and is_sqlite(path):
            databases.add(path)
    sidecars = {
        Path(str(path) + suffix)
        for path in databases
        for suffix in ("-wal", "-shm", "-journal")
    }
    snapshots = []
    external_links = []
    with open(output, "xb") as raw:
        os.chmod(output, 0o600)
        writer = CheckedWriter(raw, output.parent, max_bytes, reserve)
        with gzip.GzipFile(
            fileobj=writer, mode="wb", compresslevel=1, mtime=0
        ) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|") as archive:
                for path, before in sorted(entries.items()):
                    if path in sidecars:
                        continue
                    archive_name = "filesystem/" + str(path).lstrip("/")
                    if path in databases:
                        temporary = output.parent / f"sqlite-{len(snapshots)}.partial"
                        snapshot_sqlite(
                            path, temporary, reserve=reserve, max_bytes=max_bytes
                        )
                        # Keep the source's mode/owner when restoring the logical DB snapshot.
                        member = archive.gettarinfo(str(path), arcname=archive_name)
                        member.size = temporary.stat().st_size
                        with open(temporary, "rb") as database:
                            archive.addfile(member, database)
                        temporary.unlink()
                        snapshots.append(str(path))
                    elif stat.S_ISREG(before.st_mode):
                        if path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                            issues.append(f"Database format not verified: {path}")
                        archive.add(str(path), arcname=archive_name, recursive=False)
                        after = path.stat()
                        if (
                            before.st_size,
                            before.st_mtime_ns,
                            before.st_ctime_ns,
                            before.st_ino,
                        ) != (
                            after.st_size,
                            after.st_mtime_ns,
                            after.st_ctime_ns,
                            after.st_ino,
                        ):
                            issues.append(f"File changed during backup: {path}")
                    elif stat.S_ISDIR(before.st_mode) or stat.S_ISLNK(before.st_mode):
                        archive.add(str(path), arcname=archive_name, recursive=False)
                        if path.is_symlink() and path.resolve() not in entries:
                            external_links.append(str(path))
                    else:
                        issues.append(f"Special file skipped: {path}")
    # Read through the gzip trailer to verify the complete compressed stream.
    with gzip.open(output, "rb") as check:
        while check.read(1024**2):
            pass
    return snapshots, external_links


def redis_settings(environments):
    endpoints = {}

    def remember(endpoint, credentials):
        previous = endpoints.get(endpoint)
        if previous is not None and previous != credentials:
            if previous[2] != credentials[2] or (
                any(previous[:2]) and any(credentials[:2])
            ):
                raise BackupError(
                    "Conflicting Redis identities require operator review"
                )
            if any(previous[:2]):
                return
        endpoints[endpoint] = credentials

    for env in environments or [{}]:
        urls = [
            env[name] for name in ("REDIS_URL", "STUDIO_REDIS_URL") if env.get(name)
        ]
        if not env.get("REDIS_URL"):
            host, port = env.get("REDIS_HOST", "localhost"), int(
                env.get("REDIS_PORT", "6379")
            )
            remember(
                (host, port),
                (
                    env.get("REDIS_USERNAME"),
                    env.get("REDIS_PASSWORD"),
                    False,
                ),
            )
        for value in urls:
            parsed = urlsplit(value)
            if parsed.scheme not in ("redis", "rediss") or not parsed.hostname:
                raise BackupError("Unsupported Redis connection configuration")
            remember(
                (parsed.hostname, parsed.port or 6379),
                (
                    unquote(parsed.username) if parsed.username else None,
                    unquote(parsed.password) if parsed.password else None,
                    parsed.scheme == "rediss",
                ),
            )
    return endpoints


def snapshot_redis(out, environments, issues, reserve, max_bytes):
    cli, checker = shutil.which("redis-cli"), shutil.which("redis-check-rdb")
    if not cli or not checker:
        issues.append(
            "Redis was NOT backed up: redis-cli / redis-check-rdb unavailable"
        )
        return []
    saved = []
    for index, ((host, port), (user, password, tls)) in enumerate(
        redis_settings(environments).items()
    ):
        if host not in ("localhost", "127.0.0.1", "::1"):
            issues.append("Remote Redis requires its own approved backup procedure")
            continue
        command = [cli, "-h", host, "-p", str(port)]
        if user:
            command += ["--user", user]
        if tls:
            command += ["--tls"]
        env = os.environ.copy()
        env.pop("REDISCLI_AUTH", None)
        if password:
            env["REDISCLI_AUTH"] = password
        rdb = out / f"redis-{index}.rdb"
        try:
            memory = run_read(command + ["--raw", "INFO", "memory"], env=env).decode()
            match = re.search(r"^used_memory_rss:(\d+)", memory, re.M)
            if not match:
                raise BackupError(
                    "Redis memory preflight failed (possibly authentication)"
                )
            used = int(match[1])
            available = re.search(
                r"^MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text(), re.M
            )
            if not available or int(available[1]) * 1024 < 2 * used + 256 * 1024**2:
                raise BackupError(
                    "Insufficient free RAM for a Redis background snapshot"
                )
            if 2 * used > max_bytes or shutil.disk_usage(out).free < 2 * used + reserve:
                raise BackupError("Insufficient disk budget for Redis")
            # --rdb requests a fresh replication snapshot; never use SAVE/FLUSH/CONFIG SET.
            with open(out / f"redis-{index}.log", "xb") as log:
                os.chmod(log.name, 0o600)
                process = subprocess.Popen(
                    command + ["--rdb", str(rdb)], stdout=log, stderr=log, env=env
                )
                deadline = time.monotonic() + 300
                try:
                    while process.poll() is None:
                        if (
                            time.monotonic() > deadline
                            or shutil.disk_usage(out).free < reserve
                            or (rdb.exists() and rdb.stat().st_size > max_bytes)
                        ):
                            raise BackupError(
                                "Redis snapshot exceeded its time/disk budget"
                            )
                        time.sleep(0.2)
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                if process.returncode:
                    raise BackupError("Redis snapshot failed")
                os.chmod(rdb, 0o600)
                checked = subprocess.run(
                    [checker, str(rdb)], stdout=log, stderr=log, timeout=120
                )
                if checked.returncode:
                    raise BackupError("Redis RDB verification failed")
            saved.append(
                {
                    "file": rdb.name,
                    "host": host,
                    "port": port,
                    "scope": "all databases on this Redis instance",
                }
            )
        except (OSError, BackupError, subprocess.TimeoutExpired) as error:
            issues.append(
                f"Redis snapshot {index} incomplete ({type(error).__name__}); private logs may have details"
            )
    return saved


def write_checksums(out):
    lines = []
    for path in sorted(out.iterdir()):
        if path.is_file() and path.name != "SHA256SUMS":
            digest = hashlib.sha256()
            with open(path, "rb") as stream:
                for data in iter(lambda: stream.read(1024**2), b""):
                    digest.update(data)
            lines.append(f"{digest.hexdigest()}  {path.name}\n")
    private_write(out / "SHA256SUMS", "".join(lines))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, default=Path("/opt/vidapp"))
    parser.add_argument(
        "--output-dir", type=Path, default=Path("/root/fastvideos-backups")
    )
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        type=Path,
        help="Additional known application data/configuration path; repeatable",
    )
    parser.add_argument(
        "--max-gib",
        type=float,
        default=20,
        help="Maximum uncompressed source size (default 20 GiB)",
    )
    parser.add_argument(
        "--reserve-gib",
        type=float,
        default=2,
        help="Free disk space to preserve (default 2 GiB)",
    )
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error("Run as root on the VPS to read protected configuration")
    if not (0 < args.max_gib <= 1024 and 0.25 <= args.reserve_gib <= 1024):
        parser.error("Invalid disk limits")
    os.umask(0o077)
    base = private_directory(args.output_dir)
    # flock prevents simultaneous backups competing for disk and Redis snapshot resources.
    with open(base / ".lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError("Another backup is already running")
        out = Path(
            tempfile.mkdtemp(
                prefix=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-"),
                dir=base,
            )
        )
        issues = []
        report = {
            "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "scope": "Selected application paths, configurations, individual SQLite snapshots and local Redis instances. Not a full VPS or cross-service atomic snapshot.",
            "issues": issues,
        }
        print("Private backup directory:", out, flush=True)
        print(
            "No services will be stopped/restarted. Existing backups will be retained.",
            flush=True,
        )
        try:
            if not args.app_dir.is_dir():
                raise BackupError("Application directory does not exist")
            service_paths, environments = discover_services(out, issues)
            roots = (
                [args.app_dir]
                + [Path(p) for p in DEFAULT_PATHS if Path(p).exists()]
                + args.include
                + service_paths
            )
            entries, sources = inventory(roots, base)
            report["sources"] = [str(p) for p in sources]
            size = sum(
                info.st_size for info in entries.values() if stat.S_ISREG(info.st_mode)
            )
            maximum, reserve = int(args.max_gib * GIB), int(args.reserve_gib * GIB)
            if size > maximum or shutil.disk_usage(out).free < size * 2 + reserve:
                raise BackupError(
                    "Disk preflight failed: need twice the selected file size plus the free-space reserve"
                )
            print(
                f"Selected {len(entries)} filesystem entries; {size / GIB:.2f} GiB before compression.",
                flush=True,
            )
            for source in sources:
                print("  Source:", source, flush=True)
            report["sqlite_snapshots"], report["external_symlinks"] = archive_files(
                entries, out / "files.tar.gz", issues, maximum, reserve
            )
            # Detect creations/removals during the live file backup, except SQLite sidecars.
            after, _ = inventory(roots, base)
            changed = set(after) ^ set(entries)
            changed = {
                p
                for p in changed
                if not any(
                    str(p) == d + suffix
                    for d in report["sqlite_snapshots"]
                    for suffix in ("-wal", "-shm", "-journal")
                )
            }
            if changed:
                issues.append(
                    "Filesystem entries were created/removed during backup; repeat while jobs are idle"
                )
            for link in report["external_symlinks"]:
                # Venv links to the OS interpreter are expected; other external targets need review.
                target = Path(link).resolve()
                if not str(target).startswith(("/usr/", "/bin/", "/lib/", "/lib64/")):
                    issues.append(
                        f"External symlink target requires separate backup: {link}"
                    )
            report["redis_snapshots"] = snapshot_redis(
                out, environments, issues, reserve, maximum
            )
            try:
                private_write(
                    out / "packages.txt",
                    run_read(
                        ["dpkg-query", "-W", "-f=${binary:Package}\t${Version}\n"]
                    ),
                )
            except (OSError, BackupError, subprocess.TimeoutExpired):
                issues.append("OS package inventory unavailable")
            report["status"] = "INCOMPLETE" if issues else "VERIFIED_FOR_LISTED_PATHS"
        except Exception as error:
            # Only exception class is public: OS errors may embed sensitive command arguments.
            issues.append("Backup interrupted: " + type(error).__name__)
            report["status"] = "INCOMPLETE"
            if isinstance(error, BackupError):
                issues.append(str(error))
        private_write(out / "manifest.json", json.dumps(report, indent=2) + "\n")
        write_checksums(out)
        print("STATUS:", report["status"], flush=True)
        print(
            "SQLite snapshots:",
            len(report.get("sqlite_snapshots", [])),
            "Redis snapshots:",
            len(report.get("redis_snapshots", [])),
            flush=True,
        )
        for issue in issues:
            print("Needs attention:", issue, flush=True)
        print(
            "Coverage is limited to the listed paths. Custom data directories, Docker volumes and external databases need separate review.",
            flush=True,
        )
        print(
            "Keep this backup private: it contains credentials. Send only this terminal summary, never the backup or private logs.",
            flush=True,
        )
        return 2 if issues else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, BackupError) as error:
        print(
            "Backup could not start:",
            str(error) if isinstance(error, BackupError) else type(error).__name__,
        )
        raise SystemExit(2)
