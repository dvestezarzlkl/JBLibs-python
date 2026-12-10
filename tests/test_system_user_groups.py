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


if __name__ == "__main__":
    unittest.main()
