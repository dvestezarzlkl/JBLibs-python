from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from libs.JBLibs import logrotate as rotation
from libs.JBLibs.managed_fs import ManagedFsError, inspect_managed_path


@unittest.skipUnless(os.name == "posix", "Linux managed files")
class LogrotateTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.logs = self.root / "logs"
        self.rules = self.root / "rules"
        self.logs.mkdir(mode=0o700)
        self.rules.mkdir(mode=0o700)
        self.log = self.logs / "server.log"
        self.log.write_text("test log\n")
        self.destination = self.rules / "managed"
        self.policy = rotation.LogrotatePolicy((self.log,))

    def review(self) -> rotation.LogrotatePlan:
        return rotation.review_logrotate(self.destination, self.policy, audit_paths=(self.rules,))

    def test_metadata_does_not_read_large_file_and_rejects_symlink(self) -> None:
        with self.log.open("ab") as stream:
            stream.truncate(128 * 1024 * 1024)
        info = inspect_managed_path(self.log)
        self.assertEqual(info.size, 128 * 1024 * 1024)
        self.assertFalse(hasattr(info, "data"))
        alias = self.logs / "alias"
        alias.symlink_to(self.log)
        with self.assertRaises(ManagedFsError):
            inspect_managed_path(alias)
        self.assertGreaterEqual(self.review().required_bytes, 256 * 1024 * 1024)

    def test_protects_status_inode_and_unmanaged_or_competing_rules(self) -> None:
        alias = self.logs / "status.log"
        os.link(self.log, alias)
        with self.assertRaises(rotation.LogrotateError):
            rotation.review_logrotate(self.destination, self.policy, forbidden=(alias,), audit_paths=())
        self.destination.write_text("unmanaged\n")
        with self.assertRaises(rotation.LogrotateError):
            self.review()
        self.destination.unlink()
        other = self.rules / "distro"
        other.write_text(str(self.logs / "*.log") + " { daily }\n")
        plan = self.review()
        self.assertEqual(plan.conflicts, (other,))
        with self.assertRaises(rotation.LogrotateError):
            rotation.dry_run_logrotate(plan)

    @unittest.skipUnless(shutil.which("logrotate"), "logrotate executable")
    @unittest.skipUnless(getattr(os, "geteuid", lambda: -1)() == 0, "root-owned logrotate policy")
    def test_debug_apply_drift_and_rollback_leave_log_unchanged(self) -> None:
        before = self.log.read_bytes()
        plan = self.review()
        self.assertIn("reading config", rotation.dry_run_logrotate(plan))
        rotation.apply_logrotate(plan)
        self.assertTrue(self.destination.read_bytes().startswith(rotation.MARKER))
        self.assertEqual(self.log.read_bytes(), before)
        with self.assertRaises(rotation.LogrotateError):
            rotation.apply_logrotate(plan)
        current = self.review()
        with self.assertRaises(rotation.LogrotateError):
            rotation.dry_run_logrotate(replace(current, free_bytes=1))
        with patch.object(rotation, "ensure_managed_file", side_effect=OSError("test")):
            with self.assertRaises(OSError):
                rotation.apply_logrotate(current)
        self.assertEqual(self.destination.read_bytes(), current.before.data)

    def test_no_wildcards_scripts_or_invalid_policy(self) -> None:
        for policy in (replace(self.policy, paths=(Path("/tmp/*.log"),)),
                       replace(self.policy, paths=(Path("/tmp/log\npostrotate"),)),
                       replace(self.policy, copies=True), replace(self.policy, max_bytes=0)):
            with self.assertRaises(rotation.LogrotateError):
                rotation.render_logrotate(policy)
