from __future__ import annotations

from types import SimpleNamespace
import subprocess
import unittest
from unittest.mock import patch

from libs.JBLibs import systemUserManager as users


class SystemUserGroupTests(unittest.TestCase):
    def _pwd(self, gid=1000):
        return SimpleNamespace(
            pw_name="alice",
            pw_gid=gid,
        )

    def test_get_user_groups_includes_primary_and_secondary(self):
        groups = [
            SimpleNamespace(gr_name="users", gr_gid=1000, gr_mem=[]),
            SimpleNamespace(gr_name="dialout", gr_gid=20, gr_mem=["alice"]),
            SimpleNamespace(gr_name="docker", gr_gid=999, gr_mem=[]),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=self._pwd()),
            patch.object(users.grp, "getgrall", return_value=groups),
        ):
            self.assertEqual(
                users.get_user_groups("alice"),
                ("dialout", "users"),
            )

    def test_ensure_user_group_is_idempotent(self):
        groups = [
            SimpleNamespace(gr_name="users", gr_gid=1000, gr_mem=[]),
            SimpleNamespace(gr_name="dialout", gr_gid=20, gr_mem=["alice"]),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=self._pwd()),
            patch.object(users.grp, "getgrall", return_value=groups),
            patch.object(users.grp, "getgrnam", return_value=groups[1]),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertFalse(users.ensure_user_group("alice", "dialout"))
        run.assert_not_called()

    def test_ensure_user_group_adds_missing_membership(self):
        groups = [
            SimpleNamespace(gr_name="users", gr_gid=1000, gr_mem=[]),
            SimpleNamespace(gr_name="dialout", gr_gid=20, gr_mem=[]),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=self._pwd()),
            patch.object(users.grp, "getgrall", return_value=groups),
            patch.object(users.grp, "getgrnam", return_value=groups[1]),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertTrue(users.ensure_user_group("alice", "dialout"))
        run.assert_called_once_with(
            ["usermod", "-aG", "dialout", "alice"],
            check=True,
        )

    def test_remove_user_group_refuses_primary_group(self):
        groups = [
            SimpleNamespace(gr_name="users", gr_gid=1000, gr_mem=[]),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=self._pwd()),
            patch.object(users.grp, "getgrall", return_value=groups),
            patch.object(users.grp, "getgrnam", return_value=groups[0]),
        ):
            with self.assertRaises(users.SystemUserGroupError):
                users.remove_user_group("alice", "users")

    def test_remove_user_group_is_idempotent_when_missing(self):
        groups = [
            SimpleNamespace(gr_name="users", gr_gid=1000, gr_mem=[]),
            SimpleNamespace(gr_name="dialout", gr_gid=20, gr_mem=[]),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=self._pwd()),
            patch.object(users.grp, "getgrall", return_value=groups),
            patch.object(users.grp, "getgrnam", return_value=groups[1]),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertFalse(users.remove_user_group("alice", "dialout"))
        run.assert_not_called()

    def test_remove_user_group_removes_secondary_membership(self):
        groups = [
            SimpleNamespace(gr_name="users", gr_gid=1000, gr_mem=[]),
            SimpleNamespace(gr_name="dialout", gr_gid=20, gr_mem=["alice"]),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=self._pwd()),
            patch.object(users.grp, "getgrall", return_value=groups),
            patch.object(users.grp, "getgrnam", return_value=groups[1]),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertTrue(users.remove_user_group("alice", "dialout"))
        run.assert_called_once_with(
            ["gpasswd", "-d", "alice", "dialout"],
            check=True,
        )

    def test_unknown_user_or_group_fails_closed(self):
        with patch.object(users.pwd, "getpwnam", side_effect=KeyError):
            with self.assertRaises(users.SystemUserGroupError):
                users.get_user_groups("missing")
        with (
            patch.object(users.pwd, "getpwnam", return_value=self._pwd()),
            patch.object(users.grp, "getgrnam", side_effect=KeyError),
        ):
            with self.assertRaises(users.SystemUserGroupError):
                users.ensure_user_group("alice", "missing")


    def test_primary_group_local_argv_and_readback(self):
        before = SimpleNamespace(pw_name="alice", pw_uid=1001, pw_gid=1000,
                                 pw_dir="/home/alice")
        after = SimpleNamespace(pw_name="alice", pw_uid=1001, pw_gid=2000,
                                pw_dir="/home/alice")
        target = SimpleNamespace(gr_name="team", gr_gid=2000, gr_mem=["alice"])
        other = SimpleNamespace(gr_name="extra", gr_gid=3000, gr_mem=["alice"])
        local_before = ["alice", "x", "1001", "1000", "", "/home/alice", "/bin/bash"]
        local_after = ["alice", "x", "1001", "2000", "", "/home/alice", "/bin/bash"]
        with (
            patch.object(users.pwd, "getpwnam", side_effect=[before, after]),
            patch.object(users.grp, "getgrnam", return_value=target),
            patch.object(users.grp, "getgrall", return_value=[target, other]),
            patch.object(users, "_local_group_record", side_effect=[
                local_before, ["team", "x", "2000", "alice"], local_after,
            ]),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertTrue(users.set_user_primary_group(
                "alice", "team", expected_uid=1001, expected_gid=1000,
                expected_target_gid=2000,
            ))
        run.assert_called_once_with(["usermod", "-g", "2000", "alice"],
                                    check=True, capture_output=True, text=True)

    def test_primary_group_refuses_stale_root_and_nonlocal(self):
        before = SimpleNamespace(pw_name="alice", pw_uid=1001, pw_gid=1000,
                                 pw_dir="/home/alice")
        target = SimpleNamespace(gr_name="team", gr_gid=2000, gr_mem=[])
        for uid, gid, target_gid in ((0, 1000, 2000), (1001, 0, 2000),
                                     (1001, 1000, 0), (1002, 1000, 2000),
                                     (1001, 1001, 2000), (1001, 1000, 2001)):
            with (
                self.subTest(uid=uid, gid=gid, target_gid=target_gid),
                patch.object(users.pwd, "getpwnam", return_value=before),
                patch.object(users.grp, "getgrnam", return_value=target),
                patch.object(users.subprocess, "run") as run,
            ):
                with self.assertRaises(users.SystemUserGroupError):
                    users.set_user_primary_group(
                        "alice", "team", expected_uid=uid, expected_gid=gid,
                        expected_target_gid=target_gid,
                    )
                run.assert_not_called()
        with (
            patch.object(users.pwd, "getpwnam", return_value=before),
            patch.object(users.grp, "getgrnam", return_value=target),
            patch.object(users, "_local_group_record", side_effect=users.SystemUserGroupError("NSS")),
            patch.object(users.subprocess, "run") as run,
        ):
            with self.assertRaises(users.SystemUserGroupError):
                users.set_user_primary_group("alice", "team", expected_uid=1001,
                    expected_gid=1000, expected_target_gid=2000)
            run.assert_not_called()

    def test_primary_group_readback_detects_unexpected_membership_drift(self):
        before = SimpleNamespace(pw_name="alice", pw_uid=1001, pw_gid=1000,
                                 pw_dir="/home/alice")
        after = SimpleNamespace(pw_name="alice", pw_uid=1001, pw_gid=2000,
                                pw_dir="/home/alice")
        target = SimpleNamespace(gr_name="team", gr_gid=2000, gr_mem=[])
        extra = SimpleNamespace(gr_name="extra", gr_gid=3000, gr_mem=["alice"])
        with (
            patch.object(users.pwd, "getpwnam", side_effect=[before, after]),
            patch.object(users.grp, "getgrnam", return_value=target),
            patch.object(users.grp, "getgrall", side_effect=[[extra], []]),
            patch.object(users, "_local_group_record", side_effect=[
                ["alice", "x", "1001", "1000", "", "/home/alice", "/bin/bash"],
                ["team", "x", "2000", ""],
                ["alice", "x", "1001", "2000", "", "/home/alice", "/bin/bash"],
            ]),
            patch.object(users.subprocess, "run"),
        ):
            with self.assertRaises(users.SystemUserGroupError):
                users.set_user_primary_group("alice", "team", expected_uid=1001,
                    expected_gid=1000, expected_target_gid=2000)


if __name__ == "__main__":
    unittest.main()
