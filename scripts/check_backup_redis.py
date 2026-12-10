#!/usr/bin/env python3
"""Optional Redis integration check; creates/removes only its own disposable containers.

Run from the repository root with python3 scripts/check_backup_redis.py.
Set BACKUP_TEST_DOCKER_SOCKET for a different explicitly selected local socket.
"""

import importlib.util, os, pathlib, shlex, subprocess, tempfile, time, uuid


def main():
    spec = importlib.util.spec_from_file_location(
        "backup_vps", pathlib.Path(__file__).with_name("backup_vps.py")
    )
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    root = pathlib.Path(tempfile.mkdtemp(prefix="fv-backup-redis-"))
    bin_dir = root / "bin"
    bin_dir.mkdir()
    out = root / "backup"
    out.mkdir(mode=0o700)
    bad_out = root / "wrong-auth"
    bad_out.mkdir(mode=0o700)
    name = "fv-backup-review-" + uuid.uuid4().hex[:10]
    restored_name = name + "-restore"
    docker = [
        "env",
        "-u",
        "DOCKER_HOST",
        "-u",
        "DOCKER_CONTEXT",
        "-u",
        "DOCKER_TLS",
        "-u",
        "DOCKER_TLS_VERIFY",
        "-u",
        "DOCKER_CERT_PATH",
        "docker",
        "--host="
        + os.environ.get("BACKUP_TEST_DOCKER_SOCKET", "unix:///var/run/docker.sock"),
    ]
    password = "disposable-test-" + uuid.uuid4().hex

    def run(args, env=None):
        r = subprocess.run(docker + args, capture_output=True, check=True, env=env)
        return r.stdout.decode().strip()

    def redis(container, *args):
        env = dict(os.environ, REDISCLI_AUTH=password)
        return run(
            ["exec", "-e", "REDISCLI_AUTH", container, "redis-cli", "--raw", *args],
            env=env,
        )

    try:
        run(
            [
                "run",
                "-d",
                "--name",
                name,
                "--network",
                "none",
                "--mount",
                f"type=bind,source={root},target={root}",
                "redis:7-alpine",
                "redis-server",
                "--save",
                "",
                "--appendonly",
                "no",
                "--requirepass",
                password,
            ]
        )
        for _ in range(30):
            try:
                if redis(name, "PING") == "PONG":
                    break
            except subprocess.CalledProcessError:
                pass
            time.sleep(0.2)
        assert (
            redis(name, "SETEX", "fastvideos:fixture", "3600", "source value") == "OK"
        )
        assert (
            redis(name, "-n", "1", "HSET", "studio:fixture", "status", "ready") == "1"
        )
        for tool in ("redis-cli", "redis-check-rdb"):
            path = bin_dir / tool
            command = docker + [
                "exec",
                "--user",
                str(os.getuid()) + ":" + str(os.getgid()),
                "-e",
                "REDISCLI_AUTH",
                name,
                tool,
            ]
            path.write_text(
                "#!/bin/sh\nexec "
                + " ".join(shlex.quote(v) for v in command)
                + ' "$@"\n'
            )
            path.chmod(0o700)
        os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]
        issues = []
        snapshots = b.snapshot_redis(
            out,
            [{"REDIS_URL": "redis://:" + password + "@localhost:6379/0"}],
            issues,
            0,
            1024**3,
        )
        assert len(snapshots) == 1 and not issues, issues
        rdb = out / snapshots[0]["file"]
        assert rdb.read_bytes().startswith(b"REDIS")
        assert rdb.stat().st_mode & 0o777 == 0o600
        assert redis(name, "GET", "fastvideos:fixture") == "source value"
        run(
            [
                "run",
                "-d",
                "--name",
                restored_name,
                "--network",
                "none",
                "--user",
                "0:0",
                "--entrypoint",
                "redis-server",
                "--mount",
                f"type=bind,source={out},target=/data,readonly",
                "redis:7-alpine",
                "--dir",
                "/data",
                "--dbfilename",
                rdb.name,
                "--save",
                "",
                "--appendonly",
                "no",
                "--requirepass",
                password,
            ]
        )
        for _ in range(30):
            try:
                if redis(restored_name, "PING") == "PONG":
                    break
            except subprocess.CalledProcessError:
                pass
            time.sleep(0.2)
        assert redis(restored_name, "GET", "fastvideos:fixture") == "source value"
        assert (
            redis(restored_name, "-n", "1", "HGET", "studio:fixture", "status")
            == "ready"
        )
        assert 0 < int(redis(restored_name, "TTL", "fastvideos:fixture")) <= 3600
        bad_issues = []
        assert (
            b.snapshot_redis(
                bad_out,
                [{"REDIS_URL": "redis://:wrong-test-password@localhost:6379/0"}],
                bad_issues,
                0,
                1024**3,
            )
            == []
        )
        assert bad_issues and not list(bad_out.glob("*.rdb"))
        print(
            "PASS: authenticated live Redis snapshot, redis-check-rdb, independent restore of DB 0 and DB 1, preserved expiry, source unchanged, incorrect password reported incomplete."
        )
        print("Local test artifacts:", root)
    finally:
        for container in (name, restored_name):
            subprocess.run(docker + ["rm", "-f", container], capture_output=True)


if __name__ == "__main__":
    main()
