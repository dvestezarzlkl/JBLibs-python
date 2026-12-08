"""Run against actual sshd binaries in isolated CI containers (no service reload)."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from sshd_config import (
    BACKEND_DROPIN,
    BACKEND_MAIN,
    SshdConfigError,
    SshdConfigPaths,
    apply_managed_config,
    detect_keyboard_interactive_directive,
    detect_sshd_config_backend,
    effective_sshd_values,
    keyboard_interactive_enabled,
    legacy_sftp_markers,
    managed_config_matches,
    remove_managed_config,
    restore_mutation,
    validate_sshd_config,
)


@unittest.skipUnless(os.environ.get("JBLIBS_SSHD_CONTAINER"), "requires isolated sshd parser")
class RealSshdParserTests(unittest.TestCase):
    def test_password_and_key_cidr_on_real_parser(self):
        container = os.environ["JBLIBS_SSHD_CONTAINER"]
        modern = os.environ["JBLIBS_SSHD_EXPECT_BACKEND"] == BACKEND_DROPIN

        def runner(args, *, check=False, timeout=20):
            return subprocess.run(
                ["docker", "exec", container, "/usr/sbin/sshd", *args[1:]],
                text=True, capture_output=True, check=check, timeout=timeout,
            )

        with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
            root = Path(tmp)
            paths = SshdConfigPaths(main=root / "sshd_config", dropin_dir=root / "sshd_config.d")
            paths.dropin_dir.mkdir()
            original = (
                (f"Include {paths.dropin_dir}/*.conf\n" if modern else "")
                + "Port 2222\nUsePAM yes\nChallengeResponseAuthentication yes\n"
                + "PasswordAuthentication yes\nPubkeyAuthentication yes\n"
            )
            paths.main.write_text(original, encoding="utf-8")
            self.assertEqual(
                detect_sshd_config_backend(paths=paths, runner=runner),
                BACKEND_DROPIN if modern else BACKEND_MAIN,
            )
            directive = detect_keyboard_interactive_directive(
                paths=paths, runner=runner, probe_user="nobody", match_scope=True,
            )
            self.assertEqual(directive, "KbdInteractiveAuthentication")
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)

            candidate = (
                "Match User nobody Address 192.0.2.10/32\n"
                "    PasswordAuthentication yes\n"
                f"    {directive} no\n"
                "    PubkeyAuthentication yes\n"
                "Match User nobody\n"
                "    PasswordAuthentication no\n"
                f"    {directive} no\n"
                "    PubkeyAuthentication no\n"
                "Match all\n"
            )
            mutation = apply_managed_config(
                "user-access:nobody", "00-test-nobody.conf", candidate,
                paths=paths, runner=runner,
            )
            try:
                for address, expected in (("192.0.2.10", "yes"), ("192.0.2.11", "no")):
                    values = effective_sshd_values("nobody", address, paths=paths, runner=runner)
                    self.assertEqual(values["passwordauthentication"], expected, values)
                    self.assertEqual(values["pubkeyauthentication"], expected, values)
                    self.assertFalse(keyboard_interactive_enabled(values), values)
                    if not modern:
                        self.assertEqual(values["challengeresponseauthentication"], "yes", values)
                other = effective_sshd_values("root", "192.0.2.11", paths=paths, runner=runner)
                self.assertTrue(keyboard_interactive_enabled(other), other)
                self.assertTrue(managed_config_matches(
                    "user-access:nobody", "00-test-nobody.conf", candidate,
                    paths=paths, runner=runner,
                ))
            finally:
                restore_mutation(mutation)
            validate_sshd_config(paths=paths, runner=runner)
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)
            self.assertFalse((paths.dropin_dir / "00-test-nobody.conf").exists())


    def test_old_sftp_marker_repair_preserves_actual_effective_rules(self):
        container = os.environ["JBLIBS_SSHD_CONTAINER"]

        def runner(args, *, check=False, timeout=20):
            return subprocess.run(
                ["docker", "exec", container, "/usr/sbin/sshd", *args[1:]],
                text=True, capture_output=True, check=check, timeout=timeout,
            )

        with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
            root = Path(tmp)
            paths = SshdConfigPaths(main=root / "sshd_config", dropin_dir=root / "sshd_config.d")
            prefix = (
                "Port 2222\nUsePAM yes\nChallengeResponseAuthentication yes\n"
                "PasswordAuthentication yes\nPubkeyAuthentication yes\n"
                "Subsystem sftp internal-sftp\n"
            )
            policy = (
                "Match User nobody Address 192.0.2.10/32\n"
                "    PasswordAuthentication yes\n"
                "    KbdInteractiveAuthentication no\n"
                "    PubkeyAuthentication yes\n"
                "Match User nobody\n"
                "    PasswordAuthentication no\n"
                "    KbdInteractiveAuthentication no\n"
                "    PubkeyAuthentication no\n"
                "Match all\n"
            )
            child = (
                "# BEGIN SysApps managed SSHD: user-access:nobody\n"
                + policy
                + "# END SysApps managed SSHD: user-access:nobody\n"
            )
            sftp = (
                "Match User daemon\n"
                "    ChrootDirectory /var/empty\n"
                "    ForceCommand internal-sftp\n"
                "    PasswordAuthentication no\n"
                "    PubkeyAuthentication yes\n"
                "    X11Forwarding no\n"
                "    AllowTcpForwarding no\n"
                "    PermitTunnel no\n"
            )
            begin = "# BEGIN SYS_APPS SFTP daemon"
            end = "# END SYS_APPS SFTP daemon"
            original = prefix + begin + "\n" + child + sftp + end + "\n"
            paths.main.write_text(original, encoding="utf-8")
            self.assertEqual(detect_sshd_config_backend(paths=paths, runner=runner), BACKEND_MAIN)
            probes = (("nobody", "192.0.2.10"), ("nobody", "192.0.2.11"),
                      ("daemon", "192.0.2.10"), ("root", "192.0.2.11"))

            def effective():
                return {probe: effective_sshd_values(*probe, paths=paths, runner=runner)
                        for probe in probes}

            before = effective()
            self.assertFalse(managed_config_matches(
                "user-access:nobody", "00-test-nobody.conf", policy,
                paths=paths, runner=runner,
            ))
            with self.assertRaisesRegex(SshdConfigError, "Nested SysApps"):
                remove_managed_config(
                    "sftp:daemon", "sftp-daemon.conf", paths=paths, runner=runner,
                    legacy_markers=legacy_sftp_markers("daemon"),
                )
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)

            repair = apply_managed_config(
                "user-access:nobody", "00-test-nobody.conf", policy,
                paths=paths, runner=runner,
            )
            repaired = paths.main.read_text(encoding="utf-8")
            self.assertIn(child, repaired)
            self.assertIn(begin + "\n" + sftp + end + "\n", repaired)
            self.assertLess(repaired.index(child), repaired.index(begin))
            self.assertEqual(effective(), before)
            self.assertTrue(managed_config_matches(
                "user-access:nobody", "00-test-nobody.conf", policy,
                paths=paths, runner=runner,
            ))
            migrated_policy = sftp + "    AuthenticationMethods publickey\nMatch all\n"
            migration = apply_managed_config(
                "sftp:daemon", "sftp-daemon.conf", migrated_policy,
                paths=paths, runner=runner, legacy_markers=legacy_sftp_markers("daemon"),
            )
            after = effective()
            for probe in probes:
                if probe[0] != "daemon":
                    self.assertEqual(after[probe], before[probe])
            self.assertEqual(after[("daemon", "192.0.2.10")]["authenticationmethods"], "publickey")
            self.assertEqual(after[("daemon", "192.0.2.10")]["forcecommand"], "internal-sftp")
            self.assertNotIn(begin, paths.main.read_text(encoding="utf-8"))
            self.assertNotIn(end, paths.main.read_text(encoding="utf-8"))
            self.assertFalse(paths.dropin_dir.exists())
            restore_mutation(migration)
            self.assertEqual(paths.main.read_text(encoding="utf-8"), repaired)
            restore_mutation(repair)
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)
            validate_sshd_config(paths=paths, runner=runner)
            self.assertEqual(effective(), before)


if __name__ == "__main__":
    unittest.main()
