from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile
import unittest

from libs.JBLibs.managed_fs import (
    ManagedFsError,
    ensure_managed_directory,
    ensure_managed_file,
    restore_managed_path,
    snapshot_managed_path,
)


class ManagedFsTests(unittest.TestCase):
    def test_file_ensure_is_idempotent_and_exact_rollback_restores_bytes_and_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "managed.conf"
            target.write_bytes(b"before\n")
            target.chmod(0o640)

            snapshot = snapshot_managed_path(target)
            self.assertEqual(snapshot.kind, "file")
            self.assertEqual(snapshot.data, b"before\n")
            self.assertEqual(snapshot.mode, 0o640)

            self.assertTrue(
                ensure_managed_file(
                    target,
                    b"after\n",
                    mode=0o600,
                )
            )
            self.assertEqual(target.read_bytes(), b"after\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

            self.assertFalse(
                ensure_managed_file(
                    target,
                    b"after\n",
                    mode=0o600,
                )
            )

            restore_managed_path(snapshot)
            self.assertEqual(target.read_bytes(), b"before\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    def test_missing_file_snapshot_rollback_removes_only_created_leaf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "new.conf"
            snapshot = snapshot_managed_path(target)
            self.assertEqual(snapshot.kind, "missing")

            ensure_managed_file(target, b"value\n", mode=0o600)
            self.assertTrue(target.is_file())

            restore_managed_path(snapshot)
            self.assertFalse(target.exists())

    def test_directory_ensure_and_missing_rollback_are_non_recursive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "managed"
            snapshot = snapshot_managed_path(target)

            self.assertTrue(ensure_managed_directory(target, mode=0o750))
            self.assertFalse(ensure_managed_directory(target, mode=0o750))
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o750)

            child = target / "keep.txt"
            child.write_text("external", encoding="utf-8")
            with self.assertRaises(ManagedFsError):
                restore_managed_path(snapshot)
            self.assertTrue(child.exists())

            child.unlink()
            restore_managed_path(snapshot)
            self.assertFalse(target.exists())

    def test_symlink_leaf_and_symlink_parent_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real"
            real.mkdir()
            outside = root / "outside.conf"
            outside.write_text("outside", encoding="utf-8")

            leaf = real / "managed.conf"
            leaf.symlink_to(outside)
            with self.assertRaises(ManagedFsError):
                snapshot_managed_path(leaf)
            with self.assertRaises(ManagedFsError):
                ensure_managed_file(leaf, b"replace")

            link_parent = root / "linked"
            link_parent.symlink_to(real, target_is_directory=True)
            with self.assertRaises(ManagedFsError):
                snapshot_managed_path(link_parent / "child.conf")
            with self.assertRaises(ManagedFsError):
                ensure_managed_file(link_parent / "child.conf", b"value")

            self.assertEqual(outside.read_text(encoding="utf-8"), "outside")

    def test_refuses_root_relative_traversal_and_type_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "dir"
            directory.mkdir()
            file_path = root / "file"
            file_path.write_text("x", encoding="utf-8")

            with self.assertRaises(ManagedFsError):
                snapshot_managed_path("/")
            with self.assertRaises(ManagedFsError):
                snapshot_managed_path("relative/path")
            with self.assertRaises(ManagedFsError):
                snapshot_managed_path(str(root / ".." / root.name / "file"))
            with self.assertRaises(ManagedFsError):
                ensure_managed_file(directory, b"x")
            with self.assertRaises(ManagedFsError):
                ensure_managed_directory(file_path)

    def test_payload_and_snapshot_limits_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "big"
            target.write_bytes(b"12345")
            with self.assertRaises(ManagedFsError):
                snapshot_managed_path(target, max_file_bytes=4)
            with self.assertRaises(ManagedFsError):
                ensure_managed_file(
                    root / "new",
                    b"12345",
                    max_file_bytes=4,
                )
            with self.assertRaises(TypeError):
                ensure_managed_file(
                    root / "new-type",
                    b"x",
                    max_file_bytes=True,
                )
            with self.assertRaises(ManagedFsError):
                ensure_managed_file(
                    root / "new-zero",
                    b"",
                    max_file_bytes=0,
                )


if __name__ == "__main__":
    unittest.main()
