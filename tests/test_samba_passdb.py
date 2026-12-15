import subprocess
import unittest
from unittest.mock import patch
from libs.JBLibs import samba_passdb as s


class SambaPassdbTests(unittest.TestCase):
    def setUp(self):
        self.backend = s.BackendStatus(s.AVAILABLE, "tdbsam")
        self.absent = s.AccountStatus(s.ABSENT, backend="tdbsam")
        self.present = s.AccountStatus(s.PRESENT, 1001, "tdbsam")
        self.disabled = s.AccountStatus(s.DISABLED, 1001, "tdbsam")

    def test_absence_distinct_from_failed_query(self):
        with patch.object(s, "inspect_backend", return_value=self.backend):
            with patch.object(s, "_run", return_value="other:1002:Other\n"):
                self.assertEqual(s.inspect_account("alice"), self.absent)
            with patch.object(s, "_run", side_effect=s.SambaPassdbError("failed")):
                self.assertEqual(s.inspect_account("alice").state, s.UNKNOWN)

    def test_flags_readback_and_case_collision(self):
        with patch.object(s, "inspect_backend", return_value=self.backend):
            with patch.object(s, "_run", side_effect=[
                "alice:1001:Alice\n", "Unix username: alice\nAccount Flags: [DU         ]\n",
            ]):
                self.assertEqual(s.inspect_account("alice"), self.disabled)
            with patch.object(s, "_run", return_value="Alice:1001:Alice\n"):
                self.assertEqual(s.inspect_account("alice").state, s.UNKNOWN)

    def test_backend_fail_closed(self):
        with patch.object(s.shutil, "which", return_value="/usr/bin/tool"), patch.object(s.os, "geteuid", return_value=0):
            for values, expected in [
                (["standalone server", "tdbsam", "No"], s.AVAILABLE),
                (["member server", "tdbsam"], s.UNSUPPORTED),
                (["standalone server", "ldapsam:ldap://example"], s.UNSUPPORTED),
                (["standalone server", "tdbsam", "Yes"], s.AVAILABLE),
                (["standalone server", "tdbsam", "unexpected"], s.UNKNOWN),
            ]:
                with patch.object(s, "_run", side_effect=values):
                    self.assertEqual(s.inspect_backend().state, expected)

    def test_create_update_delete_and_disabled_preservation(self):
        with patch.object(s, "_local_uid", return_value=1001):
            with patch.object(s, "inspect_account", side_effect=[self.absent, self.present]), patch.object(s, "_run") as run:
                self.assertEqual(s.create_account("alice", "fixture", expected_uid=1001, expected=self.absent), self.present)
                run.assert_called_once_with(["pdbedit", "-a", "-t", "-u", "alice"], password="fixture")
            with patch.object(s, "inspect_account", side_effect=[self.present, self.present]), patch.object(s, "_run") as run:
                self.assertEqual(s.change_password("alice", "fixture", expected_uid=1001, expected=self.present), self.present)
                run.assert_called_once_with(["smbpasswd", "-L", "-s", "alice"], password="fixture")
            with patch.object(s, "inspect_account", side_effect=[self.disabled, self.disabled, self.disabled]), patch.object(s, "_run") as run:
                self.assertEqual(s.change_password("alice", "fixture", expected_uid=1001, expected=self.disabled), self.disabled)
                run.assert_called_once_with(["smbpasswd", "-L", "-s", "alice"], password="fixture")
            with patch.object(s, "inspect_account", side_effect=[self.present, self.absent]), patch.object(s, "_run") as run:
                self.assertEqual(s.delete_account("alice", expected_uid=1001, expected=self.present), self.absent)
                run.assert_called_once_with(["pdbedit", "-x", "-u", "alice"])
            with patch.object(s, "inspect_account", return_value=self.present), patch.object(s, "_run") as run:
                with self.assertRaises(s.SambaPassdbError):
                    s.create_account("alice", "fixture", expected_uid=1001, expected=self.absent)
                run.assert_not_called()

    def test_protected_and_secret_stdin_only(self):
        for name in ("root", s.SERVICE_USER, "-bad", "name\nbad"):
            with self.assertRaises(s.SambaPassdbError):
                s._local_uid(name)
        with patch.object(s.shutil, "which", return_value="/usr/bin/smbpasswd"), patch.object(s.subprocess, "run") as run:
            run.return_value.stdout = ""
            s._run(["smbpasswd", "-s", "alice"], password="fixture")
            self.assertEqual(run.call_args.args[0], ["/usr/bin/smbpasswd", "-s", "alice"])
            self.assertEqual(run.call_args.kwargs["input"], "fixture\nfixture\n")
            run.side_effect = subprocess.CalledProcessError(1, ["smbpasswd"], stderr="fixture")
            with self.assertRaises(s.SambaPassdbError) as exc:
                s._run(["smbpasswd", "-s", "alice"], password="fixture")
            self.assertNotIn("fixture", str(exc.exception))
            self.assertIsNone(exc.exception.__cause__)

    def test_uid_mismatch_and_absent_delete_never_mutate(self):
        with patch.object(s, "_local_uid", return_value=1002), patch.object(s, "_run") as run:
            with self.assertRaises(s.SambaPassdbError):
                s.delete_account("alice", expected_uid=1001, expected=self.present)
            run.assert_not_called()
        with patch.object(s, "_local_uid", return_value=1001), patch.object(s, "inspect_account", return_value=self.absent), patch.object(s, "_run") as run:
            self.assertEqual(s.delete_account("alice", expected_uid=1001, expected=self.absent), self.absent)
            run.assert_not_called()

    def test_readback_failure_is_not_reported_as_success(self):
        with patch.object(s, "_local_uid", return_value=1001), patch.object(s, "inspect_account", side_effect=[self.absent, self.absent]), patch.object(s, "_run"):
            with self.assertRaises(s.SambaPassdbError):
                s.create_account("alice", "fixture", expected_uid=1001, expected=self.absent)

    def test_inventory_and_sync_diagnostic(self):
        with patch.object(s.shutil, "which", return_value="/usr/bin/tool"), patch.object(s.os, "geteuid", return_value=0):
            with patch.object(s, "_run", side_effect=["standalone server", "tdbsam", "Yes", "alice:1001:Alice\nbob:1002:Bob\n"]):
                backend, users = s.list_account_uids()
                self.assertEqual(backend.state, s.AVAILABLE)
                self.assertEqual(backend.role, "standalone server")
                self.assertIs(backend.unix_password_sync, True)
                self.assertEqual(users, {"alice": 1001, "bob": 1002})
            with patch.object(s, "_run", side_effect=["standalone server", "tdbsam", "No", "alice:1001:A\nAlice:1002:B\n"]):
                backend, users = s.list_account_uids()
                self.assertEqual(backend.state, s.UNKNOWN)
                self.assertEqual(users, {})
