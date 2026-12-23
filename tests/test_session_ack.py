import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from libs.JBLibs.session_ack import (
    SessionAckError,
    SessionInfo,
    acknowledge_pending,
    build_ssh_ack_commands,
    create_pending_ack,
    current_session_info,
    is_pending_acknowledged,
    normalize_ssh_ack_identity_file,
)


class SessionAckTests(unittest.TestCase):
    def test_ack_identity_is_one_literal_powershell_argument_for_key_variants(self):
        windows_path = r"C:\SSH keys\O'Neil-‘dev’-$key"
        common = dict(
            ports=(), interfaces=(),
            session=SessionInfo("192.0.2.8 41000 192.0.2.3 2222"),
            auth_variants=(
                ("PWD+TOTP", ("-o", "PubkeyAuthentication=no")),
                ("KEY", ("-o", "PreferredAuthentications=publickey")),
            ),
        )
        rows = build_ssh_ack_commands(
            "alice", ("sys_apps", "ssh-ack", "AABBCCDD"),
            identity_file=f'"{windows_path}"', **common,
        )
        original = build_ssh_ack_commands("alice", ("sys_apps", "ssh-ack", "AABBCCDD"), **common)
        self.assertEqual(rows[0], original[0])
        self.assertEqual(rows[1][1], original[1][1].replace(
            "-p 2222",
            r"-o IdentitiesOnly=yes -i 'C:\SSH keys\O''Neil-‘‘dev’’-$key' -p 2222",
        ))

    def test_ack_identity_path_normalization(self):
        self.assertIsNone(normalize_ssh_ack_identity_file(None))
        self.assertIsNone(normalize_ssh_ack_identity_file("  "))
        self.assertEqual(
            normalize_ssh_ack_identity_file(r'  "C:\SSH keys\dev"  '),
            r"C:\SSH keys\dev",
        )
        copied = normalize_ssh_ack_identity_file('" leading and trailing spaces "')
        self.assertEqual(copied, " leading and trailing spaces ")
        self.assertEqual(normalize_ssh_ack_identity_file(copied), copied)
        for path in ('C:\\bad"name', '""', "first\nsecond", "key\x1b", "key\u2028tail"):
            with self.subTest(path=path):
                with self.assertRaises(SessionAckError):
                    normalize_ssh_ack_identity_file(path)

    def test_ack_one_liner_all_addresses_and_new_transport(self):
        from types import SimpleNamespace

        interfaces = [
            SimpleNamespace(
                name="eth0", ipv4="192.0.2.2", ipv6="fe80::1%eth0",
                ipv4_addresses=("192.0.2.2", "192.0.2.3"),
                ipv6_addresses=("2001:db8::2", "fe80::1%eth0"),
            ),
            SimpleNamespace(name="lo", ipv4="127.0.0.1", ipv6="::1"),
        ]
        rows = build_ssh_ack_commands(
            "alice", ("sys_apps", "ufw", "AABBCCDD"),
            ports=(2222,), interfaces=interfaces,
            session=SessionInfo("192.0.2.8 41000 192.0.2.3 2222"),
        )
        self.assertEqual(len(rows), 3)
        self.assertIn("alice@192.0.2.3", rows[0][1])
        self.assertTrue(any("alice@2001:db8::2" in cmd for _, cmd in rows))
        for _, cmd in rows:
            self.assertIn("ssh -t -o ControlMaster=no -o ControlPath=none", cmd)
            self.assertIn('-p 2222 ', cmd)
            self.assertTrue(cmd.endswith('"sudo sys_apps ufw AABBCCDD"'))
            self.assertNotIn("fe80", cmd)

    def test_ack_one_liner_root_fallback_and_profile(self):
        rows = build_ssh_ack_commands(
            "root", ("sys_apps", "ssh-ack", "AABBCCDD"),
            ports=(), interfaces=(),
            session=SessionInfo("192.0.2.8 41000 2001:db8::2 2222"),
            auth_variants=(("KEY", ("-o", "PreferredAuthentications=publickey")),),
        )
        self.assertEqual(len(rows), 1)
        self.assertIn("root@2001:db8::2", rows[0][1])
        self.assertIn("PreferredAuthentications=publickey", rows[0][1])
        self.assertTrue(rows[0][1].endswith('"sys_apps ssh-ack AABBCCDD"'))
        self.assertEqual(build_ssh_ack_commands(
            "root", ("sys_apps", "ufw", "AABBCCDD"), ports=(), interfaces=(),
        ), ())
        self.assertEqual(build_ssh_ack_commands(
            "root;evil", ("sys_apps", "ufw", "AABBCCDD"), ports=(22,),
            interfaces=(),
        ), ())

    @staticmethod
    def _origin():
        return {
            "SSH_CONNECTION": "10.0.0.5 41000 10.0.0.10 22",
            "SSH_TTY": "/dev/pts/1",
        }

    @staticmethod
    def _fresh(**extra):
        env = {
            "SSH_CONNECTION": "10.0.0.5 41001 10.0.0.10 22",
            "SSH_TTY": "/dev/pts/2",
        }
        env.update(extra)
        return env

    def _pending(self, root: Path) -> Path:
        return root / "run" / "jb_sys_apps" / "protected" / "pending.json"

    def test_new_transport_acknowledges_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch("libs.JBLibs.session_ack.secrets.token_hex", return_value="a1b2c3d4"):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    env=self._origin(),
                    now=1000.0,
                )
            with (
                patch.object(os, "geteuid", return_value=0),
                patch("libs.JBLibs.session_ack.pwd.getpwuid") as getpwuid,
            ):
                getpwuid.return_value.pw_name = "root"
                result = acknowledge_pending(
                    token,
                    path=path,
                    env=self._fresh(),
                    now=1001.0,
                )

            self.assertEqual(token, "A1B2C3D4")
            self.assertFalse(result.already_acknowledged)
            self.assertEqual(result.remaining_seconds, 89)
            self.assertEqual(result.authenticated_user, "root")
            self.assertTrue(is_pending_acknowledged(token, path=path))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_original_transport_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch("libs.JBLibs.session_ack.secrets.token_hex", return_value="11223344"):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    env=self._origin(),
                    now=1000.0,
                )
            with patch.object(os, "geteuid", return_value=0):
                with self.assertRaisesRegex(SessionAckError, "original SSH transport"):
                    acknowledge_pending(
                        token,
                        path=path,
                        env=self._origin(),
                        now=1001.0,
                    )

    def test_expected_user_accepts_direct_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch("libs.JBLibs.session_ack.secrets.token_hex", return_value="33445566"):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    expected_user="root",
                    env=self._origin(),
                    now=1000.0,
                )
            with (
                patch.object(os, "geteuid", return_value=0),
                patch("libs.JBLibs.session_ack.pwd.getpwuid") as getpwuid,
            ):
                getpwuid.return_value.pw_name = "root"
                result = acknowledge_pending(
                    token,
                    path=path,
                    env=self._fresh(),
                    now=1001.0,
                )
            self.assertEqual(result.authenticated_user, "root")

    def test_expected_user_accepts_sudo_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch("libs.JBLibs.session_ack.secrets.token_hex", return_value="55667788"):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    expected_user="dvestezar",
                    env=self._origin(),
                    now=1000.0,
                )
            with patch.object(os, "geteuid", return_value=0):
                result = acknowledge_pending(
                    token,
                    path=path,
                    env=self._fresh(SUDO_USER="dvestezar"),
                    now=1001.0,
                )
            self.assertEqual(result.authenticated_user, "dvestezar")

    def test_expected_user_rejects_other_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch("libs.JBLibs.session_ack.secrets.token_hex", return_value="99aabbcc"):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    expected_user="root",
                    env=self._origin(),
                    now=1000.0,
                )
            with patch.object(os, "geteuid", return_value=0):
                with self.assertRaisesRegex(SessionAckError, "different user"):
                    acknowledge_pending(
                        token,
                        path=path,
                        env=self._fresh(SUDO_USER="dvestezar"),
                        now=1001.0,
                    )

    def test_state_contains_hash_not_plain_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch("libs.JBLibs.session_ack.secrets.token_hex", return_value="deadbeef"):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    expected_user="root",
                    purpose="ssh-root-policy",
                    env=self._origin(),
                    now=1000.0,
                )
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
            self.assertNotIn(token, raw)
            self.assertEqual(data["expected_user"], "root")
            self.assertEqual(data["purpose"], "ssh-root-policy")

    def test_runtime_session_recovers_ssh_connection_lost_by_sudo(self):
        proc_env = {
            500: {},
            400: {"SUDO_USER": "dvestezar"},
            300: {
                "SSH_CONNECTION": "10.0.0.5 41001 10.0.0.10 22",
                "SSH_TTY": "/dev/pts/2",
            },
            200: {},
        }
        proc_name = {
            500: "python3",
            400: "sudo",
            300: "bash",
            200: "sshd",
        }
        proc_parent = {
            500: 400,
            400: 300,
            300: 200,
            200: 1,
        }
        with (
            patch.object(os, "getpid", return_value=500),
            patch(
                "libs.JBLibs.session_ack._read_proc_environ",
                side_effect=lambda pid: proc_env.get(pid, {}),
            ),
            patch(
                "libs.JBLibs.session_ack._read_proc_name",
                side_effect=lambda pid: proc_name.get(pid, ""),
            ),
            patch(
                "libs.JBLibs.session_ack._read_proc_parent_pid",
                side_effect=lambda pid: proc_parent.get(pid, 0),
            ),
        ):
            info = current_session_info()

        self.assertEqual(
            info,
            SessionInfo(
                ssh_connection="10.0.0.5 41001 10.0.0.10 22",
                ssh_tty="/dev/pts/2",
            ),
        )

    def test_runtime_session_recovery_requires_real_sshd_ancestor(self):
        proc_env = {
            500: {},
            400: {"SSH_CONNECTION": "fake 1 local 22"},
            300: {},
        }
        proc_name = {
            500: "python3",
            400: "bash",
            300: "systemd",
        }
        proc_parent = {
            500: 400,
            400: 300,
            300: 1,
        }
        with (
            patch.object(os, "getpid", return_value=500),
            patch(
                "libs.JBLibs.session_ack._read_proc_environ",
                side_effect=lambda pid: proc_env.get(pid, {}),
            ),
            patch(
                "libs.JBLibs.session_ack._read_proc_name",
                side_effect=lambda pid: proc_name.get(pid, ""),
            ),
            patch(
                "libs.JBLibs.session_ack._read_proc_parent_pid",
                side_effect=lambda pid: proc_parent.get(pid, 0),
            ),
        ):
            info = current_session_info()

        self.assertEqual(info, SessionInfo())

    def test_explicit_empty_env_does_not_use_proc_fallback(self):
        with patch(
            "libs.JBLibs.session_ack._recover_ssh_session_from_proc"
        ) as recover:
            self.assertEqual(current_session_info({}), SessionInfo())
        recover.assert_not_called()

    def test_sudo_ack_uses_recovered_transport_and_sudo_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch(
                "libs.JBLibs.session_ack.secrets.token_hex",
                return_value="13572468",
            ):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    expected_user="dvestezar",
                    env=self._origin(),
                    now=1000.0,
                )

            with (
                patch.object(os, "geteuid", return_value=0),
                patch(
                    "libs.JBLibs.session_ack._recover_ssh_session_from_proc",
                    return_value=SessionInfo(
                        ssh_connection="10.0.0.5 41001 10.0.0.10 22",
                        ssh_tty="/dev/pts/2",
                    ),
                ),
                patch.dict(
                    os.environ,
                    {"SUDO_USER": "dvestezar"},
                    clear=True,
                ),
            ):
                result = acknowledge_pending(
                    token,
                    path=path,
                    now=1001.0,
                )

            self.assertEqual(result.authenticated_user, "dvestezar")
            self.assertFalse(result.already_acknowledged)

    def test_non_ssh_wrong_and_expired_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._pending(Path(tmp))
            with patch("libs.JBLibs.session_ack.secrets.token_hex", return_value="cafebabe"):
                token = create_pending_ack(
                    path,
                    expires_at=1090.0,
                    rollback_unit="jb-test",
                    env=self._origin(),
                    now=1000.0,
                )
            with patch.object(os, "geteuid", return_value=0):
                with self.assertRaisesRegex(SessionAckError, "does not match"):
                    acknowledge_pending("DEADBEEF", path=path, env=self._fresh(), now=1001.0)
                with self.assertRaisesRegex(SessionAckError, "newly opened SSH"):
                    acknowledge_pending(token, path=path, env={}, now=1001.0)
                with self.assertRaisesRegex(SessionAckError, "expired"):
                    acknowledge_pending(token, path=path, env=self._fresh(), now=1090.0)


if __name__ == "__main__":
    unittest.main()
