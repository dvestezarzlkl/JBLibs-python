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
            patch.object(ssh, "validate_sshd_config", return_value=True),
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
            self.assertNotIn("BEGIN SysApps SFTP", main.read_text(encoding="utf-8"))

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
            self.assertIn("# BEGIN SysApps SFTP user: alice", rendered)
            self.assertIn("ForceCommand internal-sftp", rendered)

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
                patch.object(ssh, "validate_sshd_config", return_value=True),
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
                patch.object(ssh, "validate_sshd_config", return_value=True),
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
                patch.object(ssh, "validate_sshd_config", return_value=True),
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
                "Match User external\n"
                "    ForceCommand internal-sftp\n",
                encoding="utf-8",
            )
            (dropin / "sftp-alice.conf").write_text("stale\n", encoding="utf-8")
            with (
                patch.object(ssh, "SSHD_CONFIG", str(main)),
                patch.object(ssh, "SSHD_DIR", str(dropin)),
                patch.object(ssh, "validate_sshd_config", return_value=True),
                patch.object(ssh.jhlp, "userExists", return_value=True),
                patch.object(ssh, "_effective_sshd_values", return_value={"forcecommand": "none"}),
            ):
                self.assertTrue(ssh.remove_sshd_config("alice"))
            rendered = main.read_text(encoding="utf-8")
            self.assertNotIn("BEGIN SysApps SFTP user: alice", rendered)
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
                patch.object(ssh, "validate_sshd_config", return_value=False),
            ):
                self.assertIsNone(ssh.detect_sshd_config_backend())


class EffectiveSftpValidationTests(unittest.TestCase):
    def test_effective_validation_uses_sshd_T_C_and_checks_security_fields(self):
        output = "\n".join([
            "forcecommand internal-sftp",
            "chrootdirectory /home_sftp_users/alice/__sftp__",
            "passwordauthentication no",
            "authorizedkeysfile /home_sftp_users/alice/.ssh/authorized_keys",
            "x11forwarding no",
            "allowtcpforwarding no",
            "permittunnel no",
        ])
        proc = types.SimpleNamespace(returncode=0, stdout=output, stderr="")
        with (
            patch.object(ssh, "which", return_value="/usr/sbin/sshd"),
            patch.object(ssh.subprocess, "run", return_value=proc) as run,
        ):
            self.assertTrue(
                ssh.validate_sftp_effective(
                    "alice",
                    "/home_sftp_users/alice/__sftp__",
                    "/home_sftp_users/alice/.ssh/authorized_keys",
                )
            )
        run.assert_called_once_with(
            [
                "/usr/sbin/sshd",
                "-T",
                "-C",
                "user=alice,host=localhost,addr=127.0.0.1",
            ],
            text=True,
            stdout=ssh.subprocess.PIPE,
            stderr=ssh.subprocess.PIPE,
        )


class RestartSshdValidationTests(unittest.TestCase):
    def test_invalid_config_prevents_service_restart(self):
        with (
            patch.object(ssh, "validate_sshd_config", return_value=False),
            patch.object(ssh, "c_service") as service_factory,
        ):
            self.assertFalse(ssh.restart_sshd())

        service_factory.assert_not_called()

    def test_validation_runs_sshd_t(self):
        proc = types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        with (
            patch.object(ssh, "which", return_value="/usr/sbin/sshd"),
            patch.object(ssh.subprocess, "run", return_value=proc) as run,
        ):
            self.assertTrue(ssh.validate_sshd_config())

        run.assert_called_once_with(
            ["/usr/sbin/sshd", "-t"],
            stdout=ssh.subprocess.PIPE,
            stderr=ssh.subprocess.PIPE,
        )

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
