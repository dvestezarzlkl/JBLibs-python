"""Real sudo policy test on an isolated CI runner, never a production host."""
import os
import unittest
from libs.JBLibs.ssh_security import effective_sudo


@unittest.skipUnless(os.environ.get("JBLIBS_TEST_REAL_SUDO") == "1", "disposable sudo fixture only")
class EffectiveSudoRuntimeTests(unittest.TestCase):
    def test_real_policy_denial_and_direct_grant(self):
        self.assertEqual(os.geteuid(), 0)
        self.assertIs(effective_sudo("jb_sudo_denied"), False)
        self.assertIs(effective_sudo("jb_sudo_granted"), True)
        self.assertIsNone(effective_sudo("jb_sudo_unknown"))
