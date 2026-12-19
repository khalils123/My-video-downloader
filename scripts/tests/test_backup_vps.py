"""Run without touching production or requiring the web app: python -m unittest discover -s scripts/tests -v."""

from contextlib import closing, redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "backup_vps", Path(__file__).parents[1] / "backup_vps.py"
)
b = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(b)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "application"
        self.source.mkdir()
        self.out = self.root / "backups"
        self.out.mkdir(mode=0o700)

    def tearDown(self):
        self.temporary.cleanup()

    def test_existing_backup_retained_and_private(self):
        previous = self.out / "previous.tar.gz"
        previous.write_bytes(b"keep this")
        b.private_directory(self.out)
        self.assertEqual(previous.read_bytes(), b"keep this")
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        b.private_write(self.out / "new", "secret fixture")
        self.assertEqual((self.out / "new").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            b.private_write(previous, "overwrite attempt")

    def test_reject_backup_directory_symlink(self):
        link = self.root / "link"
        link.symlink_to(self.out)
        with self.assertRaises(b.BackupError):
            b.private_directory(link)

    def test_reject_source_destination_overlap(self):
        for source, destination in (
            (self.root, self.out),
            (self.out, self.out),
            (self.out / "child", self.out),
        ):
            if not source.exists():
                source.mkdir()
            with self.assertRaises(b.BackupError):
                b.inventory([source], destination)

    def test_reject_broad_root(self):
        with self.assertRaises(b.BackupError):
            b.inventory([Path("/")], self.out)

    def test_source_release_symlink_preserved_and_external_links_not_followed(self):
        (self.source / "app.py").write_text("print('fixture')")
        link = self.root / "current"
        link.symlink_to(self.source, target_is_directory=True)
        external = self.root / "outside"
        external.mkdir()
        (external / "not-selected").write_text("private")
        (self.source / "external").symlink_to(external, target_is_directory=True)
        entries, _ = b.inventory([link], self.out)
        self.assertIn(link, entries)
        self.assertIn(self.source / "app.py", entries)
        self.assertNotIn(external / "not-selected", entries)

    def test_sqlite_wal_backup_and_file_restore(self):
        database = self.source / "library.db"
        with closing(sqlite3.connect(database)) as live:
            live.execute("PRAGMA journal_mode=WAL")
            live.execute("PRAGMA wal_autocheckpoint=0")
            live.execute("CREATE TABLE saved (value TEXT)")
            live.execute("INSERT INTO saved VALUES ('committed in WAL')")
            live.commit()
            self.assertTrue(Path(str(database) + "-wal").exists())
            (self.source / ".env").write_text("SECRET=private-test-value\n")
            (self.source / ".env").chmod(0o600)
            entries, _ = b.inventory([self.source], self.out)
            archive = self.out / "files.tar.gz"
            issues = []
            snapshots, _ = b.archive_files(entries, archive, issues, 10 * 1024**2, 0)
            self.assertEqual(snapshots, [str(database)])
            self.assertEqual(issues, [])
            with tarfile.open(archive, "r:gz") as saved:
                names = saved.getnames()
                self.assertFalse(any(name.endswith(("-wal", "-shm")) for name in names))
                restored = self.root / "restored.db"
                restored.write_bytes(
                    saved.extractfile("filesystem/" + str(database).lstrip("/")).read()
                )
                member = saved.getmember(
                    "filesystem/" + str(self.source / ".env").lstrip("/")
                )
                self.assertEqual(member.mode, 0o600)
                self.assertEqual(
                    saved.extractfile(member).read(), b"SECRET=private-test-value\n"
                )
            with closing(sqlite3.connect(restored)) as check:
                self.assertEqual(
                    check.execute("SELECT value FROM saved").fetchone(),
                    ("committed in WAL",),
                )
                self.assertEqual(
                    check.execute("PRAGMA quick_check").fetchone(), ("ok",)
                )
            self.assertEqual(
                live.execute("SELECT COUNT(*) FROM saved").fetchone(), (1,)
            )

    def test_corrupted_database_is_not_reported_as_valid(self):
        database = self.source / "broken.sqlite3"
        database.write_bytes(b"SQLite format 3\0" + b"broken data" * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            b.snapshot_sqlite(database, self.out / "copy")

    def test_sqlite_snapshot_preserves_disk_reserve(self):
        database = self.source / "library.db"
        with closing(sqlite3.connect(database)) as live:
            live.execute("CREATE TABLE saved (value TEXT)")
            live.commit()
        with patch.object(
            b.shutil, "disk_usage", return_value=type("Disk", (), {"free": 10})()
        ):
            with self.assertRaises(b.BackupError):
                b.snapshot_sqlite(database, self.out / "partial", reserve=20)
        with closing(sqlite3.connect(database)) as live:
            self.assertEqual(live.execute("PRAGMA quick_check").fetchone(), ("ok",))

    def test_detects_file_mutation_during_backup(self):
        source = self.source / "app.py"
        source.write_text("before")
        entries, _ = b.inventory([self.source], self.out)
        original_add = tarfile.TarFile.add

        def mutate(archive, name, **kwargs):
            original_add(archive, name, **kwargs)
            if Path(name) == source:
                source.write_text("after changed content")

        issues = []
        with patch.object(tarfile.TarFile, "add", mutate):
            b.archive_files(entries, self.out / "files.tar.gz", issues, 1024**2, 0)
        self.assertTrue(any("changed during backup" in issue for issue in issues))

    def test_stream_aborts_on_low_disk_or_size_limit(self):
        writer = b.CheckedWriter(io.BytesIO(), self.out, 100, 20)
        with patch.object(
            b.shutil, "disk_usage", return_value=type("Disk", (), {"free": 10})()
        ):
            with self.assertRaises(b.BackupError):
                writer.write(b"data")
        writer = b.CheckedWriter(io.BytesIO(), self.out, 3, 0)
        with self.assertRaises(b.BackupError):
            writer.write(b"data")

    def test_redis_missing_tools_reports_incomplete(self):
        issues = []
        with patch.object(b.shutil, "which", return_value=None):
            self.assertEqual(b.snapshot_redis(self.out, [], issues, 0, 1024**2), [])
        self.assertIn("NOT backed up", issues[0])

    def test_redis_credentials_are_parsed_without_logging(self):
        endpoints = b.redis_settings(
            [{"REDIS_URL": "rediss://operator:p%40ss@127.0.0.1:6380/4"}]
        )
        self.assertEqual(endpoints, {("127.0.0.1", 6380): ("operator", "p@ss", True)})

    def test_redis_known_credentials_not_erased_by_another_service_defaults(self):
        endpoints = b.redis_settings(
            [{"REDIS_URL": "redis://:fixture@localhost:6379/1"}, {}]
        )
        self.assertEqual(endpoints, {("localhost", 6379): (None, "fixture", False)})
        with self.assertRaises(b.BackupError):
            b.redis_settings(
                [
                    {"REDIS_URL": "redis://:fixture@localhost:6379"},
                    {"REDIS_URL": "redis://:different@localhost:6379"},
                ]
            )

    def test_remote_redis_not_contacted(self):
        issues = []
        with patch.object(
            b.shutil, "which", return_value="/fixture/tool"
        ), patch.object(b, "run_read") as run:
            self.assertEqual(
                b.snapshot_redis(
                    self.out,
                    [{"REDIS_URL": "redis://example.invalid:6379"}],
                    issues,
                    0,
                    1024**2,
                ),
                [],
            )
            run.assert_not_called()
        self.assertIn("Remote Redis", issues[0])

    def test_discovery_captures_secret_config_privately_and_handles_spaces(self):
        config = self.root / "service secrets.env"
        config.write_text("PASSWORD=unit-test-secret")
        fragment = self.root / "unit file.service"
        fragment.write_text("[Service]\n")
        raw = f"MainPID=0\nFragmentPath={fragment}\nWorkingDirectory={self.source}\nEnvironmentFiles={config} (ignore_errors=no)\nEnvironment=PASSWORD=unit-test-secret\n"
        with patch.object(
            b,
            "run_read",
            side_effect=lambda cmd: b"" if "list-units" in cmd else raw.encode(),
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                paths, _ = b.discover_services(self.out, [])
        self.assertIn(config, paths)
        self.assertIn(fragment, paths)
        self.assertNotIn("unit-test-secret", output.getvalue())
        self.assertEqual((self.out / "service-0.txt").stat().st_mode & 0o777, 0o600)

    def test_main_incomplete_status_unique_destinations_no_secret_stdout_and_checksums(
        self,
    ):
        (self.source / ".env").write_text("PASSWORD=hidden-fixture-secret")
        uid = os.geteuid()
        old_umask = os.umask(0o077)
        try:
            for _ in range(2):

                def missing_redis(out, environments, issues, *args):
                    issues.append("Redis was NOT backed up in this test")
                    return []

                with patch.object(b.os, "geteuid", side_effect=[0, uid]), patch.object(
                    b, "DEFAULT_PATHS", ()
                ), patch.object(
                    b, "discover_services", return_value=([], [])
                ), patch.object(
                    b, "snapshot_redis", side_effect=missing_redis
                ), patch.object(
                    b, "run_read", return_value=b"fixture-package\t1.0\n"
                ):
                    output = io.StringIO()
                    with redirect_stdout(output):
                        result = b.main(
                            [
                                "--app-dir",
                                str(self.source),
                                "--output-dir",
                                str(self.out),
                                "--reserve-gib",
                                "0.25",
                            ]
                        )
                self.assertEqual(result, 2)
                self.assertIn("STATUS: INCOMPLETE", output.getvalue())
                self.assertNotIn("hidden-fixture-secret", output.getvalue())
        finally:
            os.umask(old_umask)
        backups = [p for p in self.out.iterdir() if p.is_dir()]
        self.assertEqual(len(backups), 2)
        for directory in backups:
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            report = json.loads((directory / "manifest.json").read_text())
            self.assertEqual(report["status"], "INCOMPLETE")
            for line in (directory / "SHA256SUMS").read_text().splitlines():
                expected, name = line.split("  ")
                self.assertEqual(
                    hashlib.sha256((directory / name).read_bytes()).hexdigest(),
                    expected,
                )


if __name__ == "__main__":
    unittest.main()
