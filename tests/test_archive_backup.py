from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from libs.JBLibs import archive_backup


class DirectoryBackupTests(unittest.TestCase):
    def test_creates_timestamped_archive_with_source_directory_as_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "alice"
            destination = base / "backups" / "alice"
            source.mkdir()
            (source / "config.txt").write_text("data", encoding="utf-8")
            timestamp = datetime(2026, 8, 11, 10, 37, 5)

            commands = []

            def fake_run(command, **kwargs):
                commands.append((command, kwargs))
                Path(command[3]).write_bytes(b"fake-archive")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch.object(
                archive_backup.shutil, "which", return_value="/usr/bin/7z"
            ), patch.object(
                archive_backup.subprocess, "run", side_effect=fake_run
            ):
                result = archive_backup.create_directory_backup(
                    source,
                    destination,
                    archive_label="alice",
                    timestamp=timestamp,
                )

            archive = Path(result.path)
            self.assertEqual(
                archive.name,
                "2026-08-11_103705_alice_backup.7z",
            )
            self.assertEqual(result.size_bytes, len(b"fake-archive"))
            self.assertTrue(archive.is_file())
            command, kwargs = commands[0]
            self.assertEqual(command[:3], ["/usr/bin/7z", "a", "-t7z"])
            self.assertEqual(command[4], "alice")
            self.assertEqual(kwargs["cwd"], str(source.parent.resolve()))
            self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
            self.assertEqual(destination.stat().st_mode & 0o777, 0o700)

    def test_existing_timestamped_name_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "alice"
            destination = base / "backups"
            source.mkdir()
            destination.mkdir()
            existing = destination / "2026-08-11_103705_alice_backup.7z"
            existing.write_bytes(b"old")

            def fake_run(command, **kwargs):
                Path(command[3]).write_bytes(b"new")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch.object(
                archive_backup.shutil, "which", return_value="/usr/bin/7z"
            ), patch.object(
                archive_backup.subprocess, "run", side_effect=fake_run
            ):
                result = archive_backup.create_directory_backup(
                    source,
                    destination,
                    archive_label="alice",
                    timestamp=datetime(2026, 8, 11, 10, 37, 5),
                )

            self.assertEqual(existing.read_bytes(), b"old")
            self.assertEqual(
                Path(result.path).name,
                "2026-08-11_103705_alice_backup_01.7z",
            )

    def test_rejects_backup_destination_inside_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "alice"
            source.mkdir()
            with self.assertRaisesRegex(ValueError, "must not be inside"):
                archive_backup.create_directory_backup(
                    source,
                    source / "backups",
                )

    def test_missing_7z_fails_before_creating_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "alice"
            source.mkdir()
            with patch.object(archive_backup.shutil, "which", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "7z"):
                    archive_backup.create_directory_backup(
                        source,
                        Path(tmp) / "backups",
                    )

    @unittest.skipUnless(shutil.which("7z"), "requires 7z")
    def test_encrypted_single_payload_is_bounded_and_secret_is_not_an_argument(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "snapshot"
            stage.mkdir()
            (stage / "manifest.json").write_bytes(b"fixture")
            password = "disposable-pass-12345"
            with patch.object(subprocess, "run", wraps=subprocess.run) as run:
                result = archive_backup.create_directory_backup(stage, root / "out", password=password)
                path = Path(result.path)
                read = archive_backup.read_encrypted_member
                self.assertEqual(read(path, "snapshot/manifest.json", password=password, max_bytes=7), b"fixture")
                for call in run.call_args_list:
                    self.assertNotIn(password, repr(call.args))
                    probing_header = call.args[0][1] == "l" and "-bso0" in call.args[0]
                    self.assertEqual(call.kwargs["input"], b"" if probing_header else (password + "\n").encode())
            listing = subprocess.run(["7z", "l", str(path)], input=b"", capture_output=True)
            self.assertNotEqual(listing.returncode, 0)
            self.assertNotIn(b"manifest.json", listing.stdout)
            with self.assertRaises(RuntimeError):
                archive_backup.verify_archive(path, password="incorrect")
            for name in ("../manifest.json", "snapshot/manifest.json", "missing"):
                with self.assertRaises(ValueError):
                    read(path, name, password=password, max_bytes=6)
            plain = archive_backup.create_directory_backup(stage, path.parent)
            with self.assertRaises(ValueError):
                read(plain.path, "snapshot/manifest.json", password=password, max_bytes=50)
            (path.parent / ".partial.7z").touch()
            self.assertEqual(set(archive_backup.list_directory_backups(path.parent)), {path, Path(plain.path)})
            with self.assertRaises(ValueError):
                archive_backup.create_directory_backup(stage, path.parent, password="bad\nline")

    def test_backup_stats_are_recursive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "sftpusers"
            (root / "alice").mkdir(parents=True)
            (root / "bob").mkdir()
            (root / "alice" / "a.7z").write_bytes(b"1234")
            (root / "bob" / "b.7z").write_bytes(b"123456")
            (root / "bob" / "ignore.txt").write_bytes(b"123456789")

            stats = archive_backup.get_backup_stats(root)

            self.assertEqual(stats.count, 2)
            self.assertEqual(stats.size_bytes, 10)


if __name__ == "__main__":
    unittest.main()
