import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import call, patch

from libs.JBLibs.systemUserManager import sshMng


class SystemUserPasswordLockTests(unittest.TestCase):
    def test_change_password_restores_previous_lock(self):
        with (
            patch(
                'libs.JBLibs.ssh_security.password_state',
                return_value=SimpleNamespace(locked=True),
            ),
            patch(
                'libs.JBLibs.systemUserManager.get_pwd_confirm',
                return_value='new-secret',
            ),
            patch(
                'libs.JBLibs.systemUserManager.userExists',
                return_value=True,
            ),
            patch(
                'libs.JBLibs.systemUserManager.subprocess.run',
            ) as run,
            patch('libs.JBLibs.systemUserManager.anyKey'),
        ):
            self.assertIsNone(sshMng.changeSystemUserPwd('alice'))
        self.assertEqual(
            run.call_args_list,
            [
                call(
                    ['chpasswd'],
                    input='alice:new-secret',
                    text=True,
                    check=True,
                ),
                call(
                    ['passwd', '-l', 'alice'],
                    check=True,
                    capture_output=True,
                    text=True,
                ),
            ],
        )

    def test_password_hook_only_after_success_and_lock_restore(self):
        events = []
        def hook(username, password):
            events.append((username, password))
            return "partial result"
        with (
            patch("libs.JBLibs.ssh_security.password_state", return_value=SimpleNamespace(locked=True)),
            patch("libs.JBLibs.systemUserManager.get_pwd_confirm", return_value="fixture"),
            patch("libs.JBLibs.systemUserManager.userExists", return_value=True),
            patch("libs.JBLibs.systemUserManager.subprocess.run") as run,
            patch("libs.JBLibs.systemUserManager.anyKey"),
        ):
            self.assertEqual(sshMng.changeSystemUserPwd("alice", after_password=hook), "partial result")
            self.assertEqual(events, [("alice", "fixture")])
            self.assertEqual(run.call_args.args[0], ["passwd", "-l", "alice"])
            run.side_effect = subprocess.CalledProcessError(1, ["chpasswd"])
            events.clear()
            self.assertIsNotNone(sshMng.changeSystemUserPwd("alice", after_password=hook))
            self.assertEqual(events, [])

    def test_change_password_does_not_lock_previously_unlocked_user(self):
        with (
            patch(
                'libs.JBLibs.ssh_security.password_state',
                return_value=SimpleNamespace(locked=False),
            ),
            patch(
                'libs.JBLibs.systemUserManager.get_pwd_confirm',
                return_value='new-secret',
            ),
            patch(
                'libs.JBLibs.systemUserManager.subprocess.run',
            ) as run,
            patch('libs.JBLibs.systemUserManager.anyKey'),
        ):
            self.assertIsNone(sshMng.changeSystemUserPwd('alice'))
        run.assert_called_once_with(
            ['chpasswd'],
            input='alice:new-secret',
            text=True,
            check=True,
        )

    @patch('libs.JBLibs.systemUserManager.subprocess.run')
    @patch('libs.JBLibs.systemUserManager.userExists', return_value=True)
    def test_lock_uses_passwd_l(self, exists, run):
        self.assertIsNone(sshMng.lockSystemUserPwd('alice'))
        run.assert_called_once_with(
            ['passwd', '-l', 'alice'],
            check=True,
            capture_output=True,
            text=True,
        )

    @patch('libs.JBLibs.systemUserManager.subprocess.run')
    @patch('libs.JBLibs.systemUserManager.userExists', return_value=True)
    def test_unlock_uses_passwd_u(self, exists, run):
        self.assertIsNone(sshMng.unlockSystemUserPwd('alice'))
        run.assert_called_once_with(
            ['passwd', '-u', 'alice'],
            check=True,
            capture_output=True,
            text=True,
        )

    @patch('libs.JBLibs.systemUserManager.subprocess.run')
    @patch('libs.JBLibs.systemUserManager.userExists', return_value=False)
    def test_missing_user_does_not_run_passwd(self, exists, run):
        self.assertIsNotNone(sshMng.lockSystemUserPwd('missing'))
        run.assert_not_called()

    @patch('libs.JBLibs.systemUserManager.subprocess.run')
    @patch('libs.JBLibs.systemUserManager.userExists', return_value=True)
    def test_unlock_failure_returns_error(self, exists, run):
        run.side_effect = subprocess.CalledProcessError(1, ['passwd', '-u', 'alice'])
        self.assertIsNotNone(sshMng.unlockSystemUserPwd('alice'))

    def test_locked_argument_must_be_bool(self):
        with patch('libs.JBLibs.systemUserManager.userExists', return_value=True):
            with self.assertRaises(TypeError):
                sshMng.setSystemUserPwdLocked('alice', 1)


if __name__ == '__main__':
    unittest.main()
