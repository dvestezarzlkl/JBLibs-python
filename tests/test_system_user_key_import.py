"""Exercise the actual JBLibs import prompts and public-only storage without a live user."""

import base64
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import pwd
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch

from libs.JBLibs import input as prompts
from libs.JBLibs import systemUserManager as users


# Synthetic OpenSSH public record, with the same two fields as jbssh clipboard export.
PUBLIC = "ssh-ed25519 " + base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))
).decode("ascii")


@unittest.skipUnless(shutil.which("ssh-keygen"), "requires OpenSSH")
class PublicKeyImportTests(unittest.TestCase):
    def setUp(self) -> None:
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        home = Path(root.name)
        self.directory = home / ".ssh/sshManager"
        self.directory.mkdir(mode=0o700, parents=True)
        self.active = home / ".ssh/authorized_keys"
        self.active.write_bytes(b"# unchanged\n")
        self.user = pwd.struct_passwd(("import_test", "x", os.getuid(), os.getgid(), "", str(home), "/bin/bash"))
        self.marker = self.directory / "moje_pc"
        self.pub = self.directory / "moje_pc.pub"

    def run_import(self, *answers: str) -> str | None:
        with (
            patch.object(users.pwd, "getpwnam", return_value=self.user),
            patch.object(prompts, "reset"), patch.object(prompts, "printBlock"),
            patch.object(prompts, "restoreAndClearDown"), patch.object(users, "anyKey"),
            patch("builtins.input", side_effect=answers) as read,
            redirect_stdout(io.StringIO()),
        ):
            result = users.sshMng.import_certificate(self.user.pw_name)
        self.assertEqual(read.call_count, len(answers))
        self.assertEqual(self.active.read_bytes(), b"# unchanged\n")
        return result

    def test_jbssh_export_and_name(self) -> None:
        self.assertIsNone(self.run_import("moje_pc", PUBLIC))
        self.assertEqual(self.pub.read_text(), PUBLIC + "\n")
        self.assertEqual(self.marker.read_text(), "DUMMY PRIVATE KEY - IMPORTED PUBLIC KEY ONLY\n")
        for path, mode in ((self.marker, 0o600), (self.pub, 0o644)):
            details = path.stat()
            self.assertEqual((stat.S_IMODE(details.st_mode), details.st_uid, details.st_gid),
                             (mode, self.user.pw_uid, self.user.pw_gid))
        self.assertEqual(self.run_import("moje_pc"), users.TXT_SSH_MNG_009.format(key="moje_pc"))
        self.assertEqual(self.pub.read_text(), PUBLIC + "\n")

    def test_repeat_invalid_input_and_preserve_optional_comment(self) -> None:
        line = PUBLIC + " machine@example.test"
        self.assertIsNone(self.run_import("", "../invalid", "wrong.pub", "a" * 252, "moje_pc",
                                          "bad", "ssh-ed25519 invalid", PUBLIC + "\n" + PUBLIC, line))
        self.assertEqual(self.pub.read_text(), line + "\n")

    def test_cancel_at_either_prompt(self) -> None:
        self.assertEqual(self.run_import("q"), users.TXT_ABORTED)
        self.assertEqual(self.run_import("moje_pc", "q"), users.TXT_ABORTED)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_partial_pair_and_dangling_link_cannot_be_overwritten(self) -> None:
        for path in (self.pub, self.marker):
            path.write_bytes(b"existing")
            self.assertEqual(self.run_import("moje_pc"), users.TXT_SSH_MNG_009.format(key="moje_pc"))
            self.assertEqual(path.read_bytes(), b"existing")
            path.unlink()
        self.pub.symlink_to(self.directory.parent / "missing")
        self.assertEqual(self.run_import("moje_pc"), users.TXT_SSH_MNG_009.format(key="moje_pc"))
        self.assertTrue(self.pub.is_symlink())
        self.assertFalse(self.marker.exists())

    def test_competing_public_file_preserved_and_marker_rolled_back(self) -> None:
        validate = users.sshMng._validate_ssh_public_key

        def race(line: str) -> bool:
            self.pub.write_bytes(b"concurrent")
            return validate(line)

        with patch.object(users.sshMng, "_validate_ssh_public_key", race):
            self.assertEqual(self.run_import("moje_pc", PUBLIC), users.TXT_SSH_MNG_009.format(key="moje_pc"))
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.pub.read_bytes(), b"concurrent")

    def test_directory_replaced_during_input(self) -> None:
        def replace_dir(line: str) -> bool:
            self.directory.rename(self.directory.with_name("old"))
            self.directory.mkdir()
            return True

        with patch.object(users.sshMng, "_validate_ssh_public_key", replace_dir):
            self.assertEqual(self.run_import("moje_pc", PUBLIC), users.TXT_INP_PUB_KEY_CHANGED)
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(list(self.directory.with_name("old").iterdir()), [])

    def test_parent_link_is_refused(self) -> None:
        other = self.directory.with_name("other")
        self.directory.rename(other)
        self.directory.symlink_to(other, target_is_directory=True)
        with patch.object(users.log, "error"):
            self.assertEqual(self.run_import("moje_pc"), users.TXT_INP_PUB_KEY_WRITE_ERR)
        self.assertEqual(list(other.iterdir()), [])
