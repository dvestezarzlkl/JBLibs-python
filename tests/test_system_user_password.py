import subprocess
import unittest
from unittest.mock import patch

from libs.JBLibs.systemUserManager import sshMng


class SystemUserPasswordLockTests(unittest.TestCase):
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
