import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from libs.JBLibs import ssh_security as sec
from libs.JBLibs import systemUserManager as user_manager


class SshSecurityAuditTests(unittest.TestCase):
    def test_effective_sudo_uses_c_locale_and_requires_explicit_denial(self):
        for rc, stdout, stderr, expected in (
            (0, "User alice may run commands:", "", True),
            (0, "User alice is not allowed to run sudo on backup.", "", False),
            (0, "User alice is not allowed to run sudo on backup.",
             "sudo: parse error in /etc/sudoers", None),
            (0, "", "", None),
            (1, "User alice is not allowed to run sudo on backup.", "", False),
            (1, "", "Sorry, user alice may not run sudo on backup.", False),
            (1, "", "alice is not in the sudoers file.", False),
            (1, "", "sudo: unable to initialize policy plugin", None),
            (1, "User bob is not allowed to run sudo on backup.", "", None),
            (1, "User alice is not allowed to run sudo on backup.",
             "sudo: parse error in /etc/sudoers", None),
            (2, "User alice is not allowed to run sudo on backup.", "", None),
            (1, "", "", None),
        ):
            with self.subTest(rc=rc, expected=expected, stdout=stdout):
                with patch.dict(os.environ, {"LC_ALL": "cs_CZ.UTF-8", "LANGUAGE": "cs"}), patch.object(
                    sec.subprocess, "run",
                    return_value=SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr),
                ) as run:
                    self.assertIs(sec.effective_sudo("alice"), expected)
                    self.assertEqual(run.call_args.args[0], ["sudo", "-n", "-l", "-U", "alice"])
                    for key in ("LC_ALL", "LANG", "LANGUAGE"):
                        self.assertEqual(run.call_args.kwargs["env"][key], "C")

    def test_admin_usernames_include_uid0_and_sudo_members(self):
        users = [
            SimpleNamespace(pw_name="root", pw_uid=0, pw_gid=0),
            SimpleNamespace(pw_name="rescue", pw_uid=0, pw_gid=1000),
            SimpleNamespace(pw_name="alice", pw_uid=1000, pw_gid=27),
            SimpleNamespace(pw_name="bob", pw_uid=1001, pw_gid=1001),
        ]
        sudo = SimpleNamespace(gr_mem=["bob"], gr_gid=27)
        with (
            patch.object(sec.pwd, "getpwall", return_value=users),
            patch.object(sec.grp, "getgrnam", return_value=sudo),
        ):
            self.assertEqual(sec.admin_usernames(), ("root", "alice", "bob", "rescue"))

    def test_authorized_key_count_ignores_blank_and_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ssh = home / ".ssh"
            ssh.mkdir()
            (ssh / "authorized_keys").write_text(
                "\n# comment\nssh-ed25519 AAAA one\n  \nssh-rsa BBBB two\n",
                encoding="utf-8",
            )
            entry = SimpleNamespace(pw_dir=str(home))
            with patch.object(sec.pwd, "getpwnam", return_value=entry):
                self.assertEqual(sec.authorized_key_count("alice"), 2)

    def test_list_authorized_keys_parses_options_fingerprint_and_comment(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ssh = home / ".ssh"
            ssh.mkdir()
            (ssh / "authorized_keys").write_text(
                '# ignored\n'
                'command="echo hi",no-port-forwarding ssh-ed25519 AAAA alice@example\n'
                'not-a-valid-key entry\n',
                encoding="utf-8",
            )
            entry = SimpleNamespace(pw_dir=str(home))
            with patch.object(sec.pwd, "getpwnam", return_value=entry):
                rows = sec.list_authorized_keys("alice")
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[0].valid)
            self.assertEqual(rows[0].line_no, 2)
            self.assertEqual(rows[0].key_type, "ssh-ed25519")
            self.assertTrue(rows[0].fingerprint.startswith("SHA256:"))
            self.assertEqual(rows[0].comment, "alice@example")
            self.assertIn("no-port-forwarding", rows[0].options)
            self.assertFalse(rows[1].valid)
            self.assertEqual(rows[1].key_type, "UNKNOWN")

    def test_managed_key_include_uses_resolved_authorized_keys_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "root-home"
            manager = home / ".ssh" / "sshManager"
            manager.mkdir(parents=True)
            public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestPayload root@example"
            (manager / "imported.pub").write_text(public_key + "\n", encoding="utf-8")
            authorized = home / ".ssh" / "authorized_keys"
            authorized.write_text("", encoding="utf-8")
            with (
                patch.object(user_manager.sshMng, "checkKeyIncluded", return_value=False),
                patch.object(user_manager.sshMng, "getDirPath_sshManager", return_value=str(manager)),
                patch.object(user_manager.sshMng, "getFilePath_auth", return_value=str(authorized)) as auth_path,
                patch.object(user_manager, "anyKey"),
            ):
                error = user_manager.sshMng.addKey("root", "imported")
            self.assertIsNone(error)
            auth_path.assert_called_once_with("root")
            self.assertEqual(authorized.read_text(encoding="utf-8"), public_key + "\n")

    def test_password_state(self):
        for output, expected in (
            ("alice P 01/01/2026 0 99999 7 -1\n", (True, False)),
            ("alice NP 01/01/2026 0 99999 7 -1\n", (False, False)),
        ):
            with patch.object(
                sec,
                "_run",
                return_value=SimpleNamespace(
                    returncode=0,
                    stdout=output,
                    stderr="",
                ),
            ):
                state = sec.password_state("alice")
                self.assertEqual((state.has_password, state.locked), expected)

    def test_locked_password_state_detects_preserved_hash(self):
        secret = "!$y$j9T$not-exposed-test-hash"
        responses = [
            SimpleNamespace(
                returncode=0,
                stdout="alice L 01/01/2026 0 99999 7 -1\n",
                stderr="",
            ),
            SimpleNamespace(
                returncode=0,
                stdout=f"alice:{secret}:20000:0:99999:7:::\n",
                stderr="",
            ),
        ]
        with patch.object(sec, "_run", side_effect=responses):
            state = sec.password_state("alice")

        self.assertTrue(state.has_password)
        self.assertTrue(state.locked)
        self.assertNotIn(secret, repr(state))

    def test_locked_password_state_detects_missing_hash(self):
        for shadow_value in ("!", "!!", "*", "!*"):
            responses = [
                SimpleNamespace(
                    returncode=0,
                    stdout="alice L 01/01/2026 0 99999 7 -1\n",
                    stderr="",
                ),
                SimpleNamespace(
                    returncode=0,
                    stdout=f"alice:{shadow_value}:20000:0:99999:7:::\n",
                    stderr="",
                ),
            ]
            with patch.object(sec, "_run", side_effect=responses):
                state = sec.password_state("alice")

            self.assertFalse(state.has_password)
            self.assertTrue(state.locked)

    def test_locked_password_state_stays_unknown_when_shadow_is_unavailable(self):
        responses = [
            SimpleNamespace(
                returncode=0,
                stdout="alice L 01/01/2026 0 99999 7 -1\n",
                stderr="",
            ),
            SimpleNamespace(returncode=2, stdout="", stderr=""),
        ]
        with patch.object(sec, "_run", side_effect=responses):
            state = sec.password_state("alice")

        self.assertIsNone(state.has_password)
        self.assertTrue(state.locked)

    def test_get_ssh_ports_parses_effective_sshd_ports(self):
        output = "\n".join([
            "port 22",
            "port 2222",
            "port 22",
            "addressfamily any",
        ])
        with patch.object(
            sec,
            "_run",
            return_value=SimpleNamespace(
                returncode=0,
                stdout=output,
                stderr="",
            ),
        ) as run:
            self.assertEqual(sec.get_ssh_ports(), (22, 2222))
            self.assertEqual(sec.get_ssh_port(), 22)

        self.assertEqual(run.call_count, 2)
        run.assert_called_with(["sshd", "-T"])

    def test_get_ssh_ports_fails_closed_when_sshd_probe_fails(self):
        with patch.object(
            sec,
            "_run",
            return_value=SimpleNamespace(
                returncode=1,
                stdout="",
                stderr="bad config",
            ),
        ):
            self.assertEqual(sec.get_ssh_ports(), ())
            self.assertIsNone(sec.get_ssh_port())

    def test_sshd_effective_parses_security_fields(self):
        output = "\n".join([
            "permitrootlogin prohibit-password",
            "passwordauthentication no",
            "pubkeyauthentication yes",
            "kbdinteractiveauthentication yes",
            "authenticationmethods publickey,keyboard-interactive",
            "usepam yes",
        ])
        with patch.object(sec, "_run", return_value=SimpleNamespace(returncode=0, stdout=output, stderr="")) as run:
            state = sec.sshd_effective("root", address="10.8.0.5")
        self.assertEqual(state.permit_root_login, "prohibit-password")
        self.assertEqual(state.password_authentication, "no")
        self.assertEqual(state.pubkey_authentication, "yes")
        self.assertEqual(state.authentication_methods, "publickey,keyboard-interactive")
        self.assertEqual(state.use_pam, "yes")
        run.assert_called_once_with([
            "sshd", "-T", "-C", "user=root,host=localhost,addr=10.8.0.5"
        ])

    def test_pam_google_authenticator_follows_include_chain_and_marks_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            pam_dir = Path(tmp)
            sshd = pam_dir / "sshd"
            common = pam_dir / "common-auth"
            sshd.write_text("@include common-auth\n", encoding="utf-8")
            common.write_text(
                "auth [success=1 default=ignore] pam_unix.so nullok\n"
                "auth required pam_google_authenticator.so\n",
                encoding="utf-8",
            )

            enabled, required = sec._pam_sshd_google_state(sshd)

            self.assertTrue(enabled)
            self.assertTrue(required)
            self.assertTrue(sec._pam_sshd_google_enabled(sshd))

    def test_totp_secret_reports_permissions_without_reading_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret = Path(tmp) / ".google_authenticator"
            secret.write_text("SECRET-DATA", encoding="utf-8")
            secret.chmod(0o600)
            st = secret.stat()
            entry = SimpleNamespace(pw_dir=tmp, pw_uid=st.st_uid)
            with (
                patch.object(sec, "_package_installed", return_value=True),
                patch.object(sec, "_google_pam_module_installed", return_value=True),
                patch.object(sec, "_pam_sshd_google_state", return_value=(True, True)),
                patch.object(sec.pwd, "getpwnam", return_value=entry),
            ):
                state = sec.totp_state("alice")
            self.assertTrue(state.user_secret_present)
            self.assertTrue(state.user_secret_safe)
            self.assertTrue(state.pam_sshd_required)

    def test_inspect_admin_accounts_is_read_only_summary(self):
        root = SimpleNamespace(pw_name="root", pw_uid=0, pw_gid=0)
        sudo = SimpleNamespace(gr_mem=[], gr_gid=27)
        with (
            patch.object(sec.pwd, "getpwall", return_value=[root]),
            patch.object(sec.grp, "getgrnam", return_value=sudo),
            patch.object(sec.pwd, "getpwnam", return_value=root),
            patch.object(sec, "authorized_key_count", return_value=2),
            patch.object(sec, "password_state", return_value=sec.PasswordState("P", True, False)),
            patch.object(sec, "totp_state", return_value=sec.TotpState(True, True, True, True, True)),
            patch.object(sec, "sshd_effective", return_value=sec.SshEffectiveConfig(pubkey_authentication="yes")),
            patch.object(sec, "_managed_nopasswd", return_value=False),
        ):
            rows = sec.inspect_admin_accounts(address="10.0.0.1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].username, "root")
        self.assertEqual(rows[0].authorized_keys, 2)
        self.assertTrue(rows[0].effective_sudo)


if __name__ == "__main__":
    unittest.main()
