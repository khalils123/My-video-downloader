import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location(
    "release_vps", Path(__file__).resolve().parents[1] / "release_vps.py"
)
release_vps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_vps)


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.previous = self.root / "old"
        self.candidate = self.root / "new"
        self.previous.mkdir()
        self.candidate.mkdir()
        self.current = self.root / "current"
        self.current.symlink_to(self.previous)
        self.backup = Mock()

    def cutover(self):
        release_vps.cutover(
            self.current, self.previous, self.candidate, ["app.service"],
            Path("/fixture/hooks"), "http://127.0.0.1:8080/healthz", self.backup,
        )

    @patch.object(release_vps, "health")
    @patch.object(release_vps, "command")
    def test_backup_failure_prevents_switch(self, command, health):
        self.backup.side_effect = release_vps.ReleaseError("unverified")
        with self.assertRaisesRegex(release_vps.ReleaseError, "unverified"):
            self.cutover()
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertFalse(any(call.args[0] == "systemctl" for call in command.call_args_list))

    @patch.object(release_vps, "health")
    @patch.object(release_vps, "command")
    def test_verified_candidate_switches(self, command, health):
        self.cutover()
        self.assertEqual(self.current.resolve(), self.candidate)
        self.backup.assert_called_once()
        self.assertEqual(health.call_count, 2)
        command.assert_any_call("/fixture/hooks", "smoke", "candidate", timeout=120)

    @patch.object(release_vps, "health")
    @patch.object(release_vps, "command")
    def test_unhealthy_candidate_restores_previous(self, command, health):
        health.side_effect = [None, release_vps.ReleaseError("candidate failed"), None]
        with self.assertRaisesRegex(release_vps.ReleaseError, "candidate failed"):
            self.cutover()
        self.assertEqual(self.current.resolve(), self.previous)
        command.assert_any_call("/fixture/hooks", "quarantine", timeout=1800)
        command.assert_any_call("/fixture/hooks", "smoke", "previous", timeout=120)
        self.assertEqual(command.call_args.args, ("/fixture/hooks", "leave"))

    @patch.object(release_vps, "health")
    @patch.object(release_vps, "command")
    def test_failed_rollback_keeps_maintenance(self, command, health):
        health.side_effect = [None, release_vps.ReleaseError(), release_vps.ReleaseError()]
        with self.assertRaisesRegex(release_vps.ReleaseError, "Rollback failed"):
            self.cutover()
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertFalse(any("leave" in call.args for call in command.call_args_list))

    def test_backup_checksum_rejects_tampering(self):
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({
            "status": "VERIFIED_FOR_LISTED_PATHS",
            "issues": [], "sqlite_snapshots": [{}], "redis_snapshots": [{"file": "redis.rdb"}],
        }))
        import hashlib
        for name in ("files.tar.gz", "redis.rdb"):
            (self.root / name).write_bytes(b"fixture")
        checksums = []
        for path in (manifest, self.root / "files.tar.gz", self.root / "redis.rdb"):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            checksums.append(f"{digest}  {path.name}\n")
        (self.root / "SHA256SUMS").write_text("".join(checksums))
        release_vps.verify_backup(self.root)
        manifest.write_text(manifest.read_text() + "\n")
        with self.assertRaises(release_vps.subprocess.CalledProcessError):
            release_vps.verify_backup(self.root)

    @patch.object(release_vps, 'health')
    def test_old_hook_protocol_refused_before_maintenance(self, health):
        def command(*args, **kwargs):
            if args[1] == 'contract':
                raise release_vps.subprocess.CalledProcessError(1, args)
            raise AssertionError('No subsequent command should execute')
        with patch.object(release_vps, 'command', side_effect=command):
            with self.assertRaises(release_vps.subprocess.CalledProcessError):
                self.cutover()
        self.backup.assert_not_called()
        health.assert_not_called()
        self.assertEqual(self.current.resolve(), self.previous)
