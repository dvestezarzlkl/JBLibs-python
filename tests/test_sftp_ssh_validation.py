from __future__ import annotations

import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]

if "libs" not in sys.modules:
    libs_pkg = types.ModuleType("libs")
    libs_pkg.__path__ = []
    sys.modules["libs"] = libs_pkg

if "libs.JBLibs" not in sys.modules:
    jblibs_pkg = types.ModuleType("libs.JBLibs")
    jblibs_pkg.__path__ = [str(ROOT)]
    jblibs_pkg.__package__ = "libs.JBLibs"
    sys.modules["libs.JBLibs"] = jblibs_pkg

ssh = importlib.import_module("libs.JBLibs.sftp.ssh")


class SftpSshdBackendTests(unittest.TestCase):
    def _paths(self, tmp: str):
        root = Path(tmp)
        main = root / "sshd_config"
        dropin = root / "sshd_config.d"
        return main, dropin

    def _patch_runtime(self, main: Path, dropin: Path, *, effective=True):
        return (
            patch.object(ssh, "SSHD_CONFIG", str(main)),
            patch.object(ssh, "SSHD_DIR", str(dropin)),
            patch.object(ssh.sshd_cfg, "validate_sshd_config", return_value=None),
            patch.object(ssh, "validate_sftp_effective", return_value=effective),
            patch.object(ssh.jhlp, "userExists", return_value=True),
            patch.object(ssh, "ensureSSHDir", return_value="/home_sftp_users/alice/.ssh"),
        )

    def test_active_global_include_uses_dropin_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            main.write_text(
                f"Include {dropin}/*.conf\nSubsystem sftp internal-sftp\n",
                encoding="utf-8",
            )
            patches = self._patch_runtime(main, dropin)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                path = getattr(ssh, "__write_sshd_config")(
                    "alice", "/home_sftp_users/alice/__sftp__"
                )
            self.assertEqual(path, str(dropin / "sftp-alice.conf"))
            self.assertTrue((dropin / "sftp-alice.conf").is_file())
            self.assertNotIn("BEGIN SysApps managed SSHD: sftp:alice", main.read_text(encoding="utf-8"))

    def test_missing_include_uses_main_config_without_creating_dropin_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            main.write_text("Subsystem sftp internal-sftp\n", encoding="utf-8")
            patches = self._patch_runtime(main, dropin)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                path = getattr(ssh, "__write_sshd_config")(
                    "alice", "/home_sftp_users/alice/__sftp__"
                )
            self.assertEqual(path, str(main))
            self.assertFalse(dropin.exists())
            rendered = main.read_text(encoding="utf-8")
            self.assertIn("# BEGIN SysApps managed SSHD: sftp:alice", rendered)
            self.assertIn("ForceCommand internal-sftp", rendered)

    def test_old_sftp_marker_is_replaced_not_duplicated_on_apply(self):
        for modular in (False, True):
            with self.subTest(modular=modular), tempfile.TemporaryDirectory() as tmp:
                main, dropin = self._paths(tmp)
                old_sftp = (
                    "# BEGIN SYS_APPS SFTP alice\n"
                    "Match User alice\n    ForceCommand internal-sftp\n"
                    "# END SYS_APPS SFTP alice\n"
                )
                unrelated = (
                    "# BEGIN SysApps managed SSHD: user-access:bob\n"
                    "Match User bob\n    PasswordAuthentication no\n"
                    "# END SysApps managed SSHD: user-access:bob\n"
                )
                main.write_text(
                    (f"Include {dropin}/*.conf\n" if modular else "")
                    + "Subsystem sftp internal-sftp\n" + old_sftp + unrelated,
                    encoding="utf-8",
                )
                patches = self._patch_runtime(main, dropin)
                with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                    path = getattr(ssh, "__write_sshd_config")(
                        "alice", "/home_sftp_users/alice/__sftp__"
                    )
                self.assertEqual(path, str(dropin / "sftp-alice.conf" if modular else main))
                text = main.read_text(encoding="utf-8")
                self.assertNotIn("SYS_APPS SFTP alice", text)
                self.assertIn(unrelated, text)
                managed = (dropin / "sftp-alice.conf").read_text(encoding="utf-8") if modular else text
                self.assertEqual(managed.count("Match User alice"), 1)
                self.assertIn("AuthenticationMethods publickey", managed)

    def test_include_after_match_is_not_treated_as_global_dropin_support(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            main.write_text(
                "Match User somebody\n"
                f"    Include {dropin}/*.conf\n",
                encoding="utf-8",
            )
            with (
                patch.object(ssh, "SSHD_CONFIG", str(main)),
                patch.object(ssh, "SSHD_DIR", str(dropin)),
                patch.object(ssh.sshd_cfg, "validate_sshd_config", return_value=None),
            ):
                self.assertEqual(ssh.detect_sshd_config_backend(), ssh._BACKEND_MAIN)

    def test_commented_include_is_inactive(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            main.write_text(
                f"# Include {dropin}/*.conf\nSubsystem sftp internal-sftp\n",
                encoding="utf-8",
            )
            with (
                patch.object(ssh, "SSHD_CONFIG", str(main)),
                patch.object(ssh, "SSHD_DIR", str(dropin)),
                patch.object(ssh.sshd_cfg, "validate_sshd_config", return_value=None),
            ):
                self.assertEqual(ssh.detect_sshd_config_backend(), ssh._BACKEND_MAIN)

    def test_parent_glob_does_not_false_match_nested_dropin_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            main.write_text(
                f"Include {main.parent}/*.conf\n",
                encoding="utf-8",
            )
            with (
                patch.object(ssh, "SSHD_CONFIG", str(main)),
                patch.object(ssh, "SSHD_DIR", str(dropin)),
                patch.object(ssh.sshd_cfg, "validate_sshd_config", return_value=None),
            ):
                self.assertEqual(ssh.detect_sshd_config_backend(), ssh._BACKEND_MAIN)

    def test_candidate_effective_mismatch_rolls_back_main_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            original = "Subsystem sftp internal-sftp\n"
            main.write_text(original, encoding="utf-8")
            patches = self._patch_runtime(main, dropin, effective=False)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
                path = getattr(ssh, "__write_sshd_config")(
                    "alice", "/home_sftp_users/alice/__sftp__"
                )
            self.assertIsNone(path)
            self.assertEqual(main.read_text(encoding="utf-8"), original)
            self.assertFalse(dropin.exists())

    def test_remove_cleans_both_managed_backends_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            dropin.mkdir()
            main.write_text(
                "Port 22\n\n"
                "# BEGIN SysApps SFTP user: alice\n"
                "Match User alice\n"
                "    ForceCommand internal-sftp\n"
                "# END SysApps SFTP user: alice\n"
                "# BEGIN SYS_APPS SFTP alice\n"
                "Match User alice\n"
                "    ForceCommand internal-sftp\n"
                "# END SYS_APPS SFTP alice\n"
                "Match User external\n"
                "    ForceCommand internal-sftp\n",
                encoding="utf-8",
            )
            (dropin / "sftp-alice.conf").write_text("stale\n", encoding="utf-8")
            with (
                patch.object(ssh, "SSHD_CONFIG", str(main)),
                patch.object(ssh, "SSHD_DIR", str(dropin)),
                patch.object(ssh.sshd_cfg, "validate_sshd_config", return_value=None),
                patch.object(ssh.jhlp, "userExists", return_value=True),
                patch.object(ssh, "_effective_sshd_values", return_value={"forcecommand": "none"}),
            ):
                self.assertTrue(ssh.remove_sshd_config("alice"))
            rendered = main.read_text(encoding="utf-8")
            self.assertNotIn("BEGIN SysApps SFTP user: alice", rendered)
            self.assertNotIn("SYS_APPS SFTP alice", rendered)
            self.assertIn("Match User external", rendered)
            self.assertFalse((dropin / "sftp-alice.conf").exists())

    def test_current_invalid_sshd_config_fails_closed_before_backend_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            main, dropin = self._paths(tmp)
            main.write_text(
                f"Include {dropin}/*.conf\n",
                encoding="utf-8",
            )
            with (
                patch.object(ssh, "SSHD_CONFIG", str(main)),
                patch.object(ssh, "SSHD_DIR", str(dropin)),
                patch.object(
                    ssh.sshd_cfg,
                    "validate_sshd_config",
                    side_effect=ssh.sshd_cfg.SshdConfigError("invalid"),
                ),
            ):
                self.assertIsNone(ssh.detect_sshd_config_backend())


class EffectiveSftpValidationTests(unittest.TestCase):
    def test_effective_validation_uses_sshd_T_C_and_checks_security_fields(self):
        output = "\n".join([
            "forcecommand internal-sftp",
            "chrootdirectory /home_sftp_users/alice/__sftp__",
            "passwordauthentication no",
            "authenticationmethods publickey",
            "authorizedkeysfile /home_sftp_users/alice/.ssh/authorized_keys",
            "x11forwarding no",
            "allowtcpforwarding no",
            "permittunnel no",
        ])
        values = {}
        for raw in output.splitlines():
            key, _, value = raw.partition(" ")
            values[key] = value
        with patch.object(
            ssh.sshd_cfg,
            "effective_sshd_values",
            return_value=values,
        ) as effective:
            self.assertTrue(
                ssh.validate_sftp_effective(
                    "alice",
                    "/home_sftp_users/alice/__sftp__",
                    "/home_sftp_users/alice/.ssh/authorized_keys",
                )
            )
        effective.assert_called_once_with(
            "alice",
            "127.0.0.1",
            paths=ssh._shared_paths(),
        )


class RestartSshdValidationTests(unittest.TestCase):
    def test_invalid_config_prevents_service_restart(self):
        with (
            patch.object(ssh, "validate_sshd_config", return_value=False),
            patch.object(ssh, "c_service") as service_factory,
        ):
            self.assertFalse(ssh.restart_sshd())

        service_factory.assert_not_called()

    def test_validation_delegates_to_shared_backend(self):
        with patch.object(
            ssh.sshd_cfg,
            "validate_sshd_config",
            return_value=None,
        ) as validate:
            self.assertTrue(ssh.validate_sshd_config())
        validate.assert_called_once_with(paths=ssh._shared_paths())

    def test_valid_config_allows_existing_running_service_restart(self):
        service = MagicMock()
        service.exists.return_value = True
        service.running.return_value = True
        service.restart.return_value = True
        service.fullName = "ssh.service"

        with (
            patch.object(ssh, "validate_sshd_config", return_value=True),
            patch.object(ssh, "c_service", return_value=service),
        ):
            self.assertTrue(ssh.restart_sshd())

        service.restart.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
