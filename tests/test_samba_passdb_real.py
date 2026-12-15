"""Opt-in real Samba test; only on the dedicated disposable CI runner."""
import os
import pwd
import secrets
import subprocess
import unittest

from libs.JBLibs import samba_passdb as s


@unittest.skipUnless(os.environ.get("JBLIBS_TEST_REAL_SAMBA") == "1", "isolated Samba fixture only")
class RealSambaPassdbTests(unittest.TestCase):
    def test_create_update_disabled_delete(self):
        username = "jb_samba_ci_user"
        uid = pwd.getpwnam(username).pw_uid
        self.assertEqual(os.geteuid(), 0)
        self.assertEqual(s.inspect_backend(), s.BackendStatus(s.AVAILABLE, "tdbsam"))
        before = s.inspect_account(username)
        self.assertEqual(before.state, s.ABSENT)
        try:
            created = s.create_account(username, secrets.token_urlsafe(24), expected_uid=uid, expected=before)
            self.assertEqual(created.state, s.PRESENT)
            self.assertEqual(created.uid, uid)
            changed = s.change_password(username, secrets.token_urlsafe(24), expected_uid=uid, expected=created)
            self.assertEqual(changed.state, s.PRESENT)
            subprocess.run(["smbpasswd", "-d", username], check=True, capture_output=True)
            disabled = s.inspect_account(username)
            self.assertEqual(disabled.state, s.DISABLED)
            still_disabled = s.change_password(username, secrets.token_urlsafe(24), expected_uid=uid, expected=disabled)
            self.assertEqual(still_disabled.state, s.DISABLED)
            deleted = s.delete_account(username, expected_uid=uid, expected=still_disabled)
            self.assertEqual(deleted.state, s.ABSENT)
            self.assertEqual(pwd.getpwnam(username).pw_uid, uid)
        finally:
            subprocess.run(["pdbedit", "-x", "-u", username], capture_output=True)
