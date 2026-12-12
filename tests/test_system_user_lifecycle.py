from __future__ import annotations

import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from libs.JBLibs import systemUserManager as users


def _entry(
    name="bg_test",
    *,
    uid=1234,
    home="/home/bg_test",
    shell="/bin/bash",
):
    return SimpleNamespace(
        pw_name=name,
        pw_uid=uid,
        pw_gid=1234,
        pw_dir=home,
        pw_shell=shell,
    )


class SystemUserLifecycleTests(unittest.TestCase):
    def test_create_locked_user_uses_single_argv_useradd_and_verifies_identity(self):
        with (
            patch.object(
                users.pwd,
                "getpwnam",
                side_effect=[KeyError, _entry()],
            ),
            patch.object(users.os.path, "lexists", return_value=False),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertTrue(users.create_locked_system_user(
                "bg_test",
                home="/home/bg_test",
                shell="/bin/bash",
                comment="break glass",
            ))
        run.assert_called_once_with(
            [
                "useradd",
                "--create-home",
                "--home-dir",
                "/home/bg_test",
                "--shell",
                "/bin/bash",
                "--password",
                "!",
                "--comment",
                "break glass",
                "bg_test",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_create_refuses_existing_user_and_existing_home(self):
        with patch.object(users.pwd, "getpwnam", return_value=_entry()):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "existing system user",
            ):
                users.create_locked_system_user(
                    "bg_test",
                    home="/home/bg_test",
                )

        with (
            patch.object(users.pwd, "getpwnam", side_effect=KeyError),
            patch.object(users.os.path, "lexists", return_value=True),
        ):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "existing home",
            ):
                users.create_locked_system_user(
                    "bg_test",
                    home="/home/bg_test",
                )

    def test_create_failure_is_typed(self):
        with (
            patch.object(users.pwd, "getpwnam", side_effect=KeyError),
            patch.object(users.os.path, "lexists", return_value=False),
            patch.object(
                users.subprocess,
                "run",
                side_effect=subprocess.CalledProcessError(1, ["useradd"]),
            ),
        ):
            with self.assertRaises(users.SystemUserLifecycleError):
                users.create_locked_system_user(
                    "bg_test",
                    home="/home/bg_test",
                )

    def test_remove_missing_user_is_idempotent(self):
        with (
            patch.object(users.pwd, "getpwnam", side_effect=KeyError),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertFalse(users.remove_system_user(
                "bg_test",
                expected_home="/home/bg_test",
            ))
        run.assert_not_called()

    def test_remove_exact_user_with_home(self):
        with (
            patch.object(
                users.pwd,
                "getpwnam",
                side_effect=[_entry(), KeyError],
            ),
            patch.object(users.os.path, "lexists", return_value=True),
            patch.object(users.os.path, "islink", return_value=False),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertTrue(users.remove_system_user(
                "bg_test",
                expected_home="/home/bg_test",
            ))
        run.assert_called_once_with(
            ["userdel", "--remove", "bg_test"],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_remove_refuses_home_mismatch_uid0_and_symlink(self):
        with patch.object(
            users.pwd,
            "getpwnam",
            return_value=_entry(home="/srv/not-break-glass"),
        ):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "home does not match",
            ):
                users.remove_system_user(
                    "bg_test",
                    expected_home="/home/bg_test",
                )

        with patch.object(
            users.pwd,
            "getpwnam",
            return_value=_entry(uid=0),
        ):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "UID 0",
            ):
                users.remove_system_user(
                    "bg_test",
                    expected_home="/home/bg_test",
                )

        with (
            patch.object(users.pwd, "getpwnam", return_value=_entry()),
            patch.object(users.os.path, "lexists", return_value=True),
            patch.object(users.os.path, "islink", return_value=True),
        ):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "symlinked",
            ):
                users.remove_system_user(
                    "bg_test",
                    expected_home="/home/bg_test",
                )

    def test_username_and_path_validation_fail_closed(self):
        for username in ("root", "UPPER", "bad/name", "", "a" * 33):
            with self.subTest(username=username):
                with self.assertRaises(users.SystemUserLifecycleError):
                    users.create_locked_system_user(
                        username,
                        home="/home/bg_test",
                    )
        for home in ("relative", "/", ""):
            with self.subTest(home=home):
                with self.assertRaises(users.SystemUserLifecycleError):
                    users.remove_system_user(
                        "bg_test",
                        expected_home=home,
                    )

    def test_remove_home_flag_must_be_boolean(self):
        with self.assertRaises(TypeError):
            users.remove_system_user(
                "bg_test",
                expected_home="/home/bg_test",
                remove_home=1,
            )

    def test_expire_existing_user_disables_whole_account(self):
        with (
            patch.object(users.pwd, "getpwnam", return_value=_entry()),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertTrue(users.expire_system_user("bg_test"))
        run.assert_called_once_with(
            ["usermod", "--expiredate", "1", "bg_test"],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_expire_missing_user_is_idempotent(self):
        with (
            patch.object(users.pwd, "getpwnam", side_effect=KeyError),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertFalse(users.expire_system_user("bg_test"))
        run.assert_not_called()

    def test_expire_refuses_uid0_and_invalid_username(self):
        with patch.object(
            users.pwd,
            "getpwnam",
            return_value=_entry(uid=0),
        ):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "UID 0",
            ):
                users.expire_system_user("bg_test")
        with self.assertRaises(users.SystemUserLifecycleError):
            users.expire_system_user("bad/name")

    def test_expire_failure_is_typed(self):
        with (
            patch.object(users.pwd, "getpwnam", return_value=_entry()),
            patch.object(
                users.subprocess,
                "run",
                side_effect=subprocess.CalledProcessError(1, ["usermod"]),
            ),
        ):
            with self.assertRaises(users.SystemUserLifecycleError):
                users.expire_system_user("bg_test")

    def test_terminate_sessions_uses_logind_then_uid_process_cleanup(self):
        results = [
            subprocess.CompletedProcess(["loginctl"], 0, "", ""),
            subprocess.CompletedProcess(["pkill"], 0, "", ""),
            subprocess.CompletedProcess(["pgrep"], 1, "", ""),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=_entry()),
            patch.object(users.subprocess, "run", side_effect=results) as run,
            patch.object(users.time, "sleep") as sleep,
        ):
            self.assertTrue(users.terminate_system_user_sessions(
                "bg_test",
                grace_seconds=0.25,
            ))
        self.assertEqual(
            run.call_args_list[0].args[0],
            ["loginctl", "terminate-user", "bg_test"],
        )
        self.assertEqual(
            run.call_args_list[1].args[0],
            ["pkill", "-TERM", "-u", "1234"],
        )
        self.assertEqual(
            run.call_args_list[2].args[0],
            ["pgrep", "-u", "1234"],
        )
        sleep.assert_called_once_with(0.25)

    def test_terminate_sessions_escalates_to_kill_and_verifies(self):
        results = [
            subprocess.CompletedProcess(["loginctl"], 1, "", "not logged in"),
            subprocess.CompletedProcess(["pkill"], 0, "", ""),
            subprocess.CompletedProcess(["pgrep"], 0, "11\n", ""),
            subprocess.CompletedProcess(["pkill"], 0, "", ""),
            subprocess.CompletedProcess(["pgrep"], 1, "", ""),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=_entry()),
            patch.object(users.subprocess, "run", side_effect=results) as run,
            patch.object(users.time, "sleep"),
        ):
            self.assertTrue(users.terminate_system_user_sessions(
                "bg_test",
                grace_seconds=0,
            ))
        self.assertEqual(
            run.call_args_list[3].args[0],
            ["pkill", "-KILL", "-u", "1234"],
        )

    def test_terminate_sessions_missing_user_is_idempotent_and_uid0_refused(self):
        with (
            patch.object(users.pwd, "getpwnam", side_effect=KeyError),
            patch.object(users.subprocess, "run") as run,
        ):
            self.assertFalse(users.terminate_system_user_sessions("bg_test"))
        run.assert_not_called()

        with patch.object(
            users.pwd,
            "getpwnam",
            return_value=_entry(uid=0),
        ):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "UID 0",
            ):
                users.terminate_system_user_sessions("bg_test")

    def test_terminate_sessions_fails_if_processes_survive_kill(self):
        results = [
            subprocess.CompletedProcess(["loginctl"], 0, "", ""),
            subprocess.CompletedProcess(["pkill"], 0, "", ""),
            subprocess.CompletedProcess(["pgrep"], 0, "11\n", ""),
            subprocess.CompletedProcess(["pkill"], 0, "", ""),
            subprocess.CompletedProcess(["pgrep"], 0, "11\n", ""),
        ]
        with (
            patch.object(users.pwd, "getpwnam", return_value=_entry()),
            patch.object(users.subprocess, "run", side_effect=results),
            patch.object(users.time, "sleep"),
        ):
            with self.assertRaisesRegex(
                users.SystemUserLifecycleError,
                "remain after termination",
            ):
                users.terminate_system_user_sessions(
                    "bg_test",
                    grace_seconds=0,
                )


if __name__ == "__main__":
    unittest.main()
