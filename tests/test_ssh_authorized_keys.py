from __future__ import annotations

from pathlib import Path
import pwd
import tempfile
import unittest
from unittest.mock import patch

from libs.JBLibs import ssh_authorized_keys as keys


class AuthorizedKeysTransactionTests(unittest.TestCase):
    def _entry(self, home: Path):
        return type("Pw", (), {
            "pw_name": "alice",
            "pw_dir": str(home),
            "pw_uid": 1000,
            "pw_gid": 1000,
        })()

    def test_ensure_is_additive_and_preserves_existing_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ssh = home / ".ssh"
            ssh.mkdir()
            path = ssh / "authorized_keys"
            existing = (
                "# external recovery key\n"
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICi4TestRecovery recovery\n"
            )
            path.write_text(existing, encoding="utf-8")
            entry = self._entry(home)
            new = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEi4TestSecond second"
            with (
                patch.object(keys.pwd, "getpwnam", return_value=entry),
                patch.object(keys.os, "chown"),
                patch.object(keys.os, "fchown"),
            ):
                added = keys.ensure_authorized_keys("alice", (new,))

            self.assertEqual(added, (new,))
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith(existing))
            self.assertTrue(text.endswith(new + "\n"))

    def test_duplicate_key_is_no_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ssh = home / ".ssh"
            ssh.mkdir()
            path = ssh / "authorized_keys"
            line = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICi4TestRecovery recovery"
            path.write_text(line + "\n", encoding="utf-8")
            entry = self._entry(home)
            with (
                patch.object(keys.pwd, "getpwnam", return_value=entry),
                patch.object(keys.os, "chown"),
                patch.object(keys.os, "fchown"),
            ):
                added = keys.ensure_authorized_keys("alice", (line,))
            self.assertEqual(added, ())
            self.assertEqual(path.read_text(encoding="utf-8"), line + "\n")

    def test_snapshot_restore_returns_exact_original_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ssh = home / ".ssh"
            ssh.mkdir()
            path = ssh / "authorized_keys"
            original = b"# note\nssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICi4TestRecovery recovery\n"
            path.write_bytes(original)
            entry = self._entry(home)
            new = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEi4TestSecond second"
            with (
                patch.object(keys.pwd, "getpwnam", return_value=entry),
                patch.object(keys.os, "chown"),
                patch.object(keys.os, "fchown"),
            ):
                snapshot = keys.snapshot_authorized_keys("alice")
                keys.ensure_authorized_keys("alice", (new,))
                keys.restore_authorized_keys(snapshot)
            self.assertEqual(path.read_bytes(), original)

    def test_restore_removes_file_created_after_missing_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            entry = self._entry(home)
            line = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICi4TestRecovery recovery"
            with (
                patch.object(keys.pwd, "getpwnam", return_value=entry),
                patch.object(keys.os, "chown"),
                patch.object(keys.os, "fchown"),
            ):
                snapshot = keys.snapshot_authorized_keys("alice")
                keys.ensure_authorized_keys("alice", (line,))
                self.assertTrue((home / ".ssh" / "authorized_keys").exists())
                keys.restore_authorized_keys(snapshot)
            self.assertFalse((home / ".ssh" / "authorized_keys").exists())

    def test_rejects_multiline_or_invalid_public_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._entry(Path(tmp))
            with patch.object(keys.pwd, "getpwnam", return_value=entry):
                with self.assertRaises(keys.AuthorizedKeysError):
                    keys.ensure_authorized_keys("alice", ("ssh-ed25519 AAAA\nother",))
                with self.assertRaises(keys.AuthorizedKeysError):
                    keys.ensure_authorized_keys("alice", ("not-a-key",))

    def test_symlink_authorized_keys_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ssh = home / ".ssh"
            ssh.mkdir()
            real = home / "real"
            real.write_text("", encoding="utf-8")
            (ssh / "authorized_keys").symlink_to(real)
            entry = self._entry(home)
            with patch.object(keys.pwd, "getpwnam", return_value=entry):
                with self.assertRaises(keys.AuthorizedKeysError):
                    keys.snapshot_authorized_keys("alice")


if __name__ == "__main__":
    unittest.main()
