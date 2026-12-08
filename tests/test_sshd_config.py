from __future__ import annotations

import tempfile
import types
import unittest
from pathlib import Path

from sshd_config import (
    BACKEND_DROPIN,
    BACKEND_MAIN,
    SshdConfigError,
    SshdConfigPaths,
    apply_managed_config,
    detect_keyboard_interactive_directive,
    detect_sshd_config_backend,
    keyboard_interactive_enabled,
    legacy_sftp_markers,
    managed_config_matches,
    remove_managed_config,
    restore_mutation,
)


class SharedSshdConfigTests(unittest.TestCase):
    def _paths(self, tmp: str) -> SshdConfigPaths:
        root = Path(tmp)
        return SshdConfigPaths(
            main=root / "sshd_config",
            dropin_dir=root / "sshd_config.d",
        )

    @staticmethod
    def _ok_runner(args, check=False, timeout=20):
        if "-T" in args:
            return types.SimpleNamespace(
                returncode=0,
                stdout="passwordauthentication yes\nkbdinteractiveauthentication no\n",
                stderr="",
            )
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def test_active_include_selects_dropin_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.main.write_text(
                f"Include {paths.dropin_dir}/*.conf\n"
                "Subsystem sftp internal-sftp\n",
                encoding="utf-8",
            )
            self.assertEqual(
                detect_sshd_config_backend(paths=paths, runner=self._ok_runner),
                BACKEND_DROPIN,
            )

    def test_missing_include_selects_main_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.main.write_text(
                "Subsystem sftp internal-sftp\n",
                encoding="utf-8",
            )
            self.assertEqual(
                detect_sshd_config_backend(paths=paths, runner=self._ok_runner),
                BACKEND_MAIN,
            )

    def test_main_backend_inserts_managed_block_before_first_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.main.write_text(
                "Port 22\n"
                "PasswordAuthentication yes\n\n"
                "Match User external\n"
                "    PasswordAuthentication no\n",
                encoding="utf-8",
            )
            mutation = apply_managed_config(
                "user-access:alice",
                "02-jb-user-alice.conf",
                "Match User alice\n    PubkeyAuthentication yes\n\nMatch all\n",
                paths=paths,
                runner=self._ok_runner,
            )
            self.assertEqual(mutation.backend, BACKEND_MAIN)
            self.assertFalse(paths.dropin_dir.exists())
            rendered = paths.main.read_text(encoding="utf-8")
            self.assertLess(
                rendered.index("# BEGIN SysApps managed SSHD: user-access:alice"),
                rendered.index("Match User external"),
            )
            self.assertIn("Match User alice", rendered)

            restore_mutation(mutation)
            self.assertNotIn(
                "BEGIN SysApps managed SSHD",
                paths.main.read_text(encoding="utf-8"),
            )

    def test_independent_legacy_managed_blocks_are_not_nested_or_removed_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            old_sftp = (
                "# BEGIN SysApps SFTP user: ftp\n"
                "Match User ftp\n    PasswordAuthentication no\n"
                "# END SysApps SFTP user: ftp\n"
            )
            paths.main.write_text("Port 22\n" + old_sftp, encoding="utf-8")
            alice = "Match User alice\n    PasswordAuthentication no\n"
            bob = "Match User bob\n    PubkeyAuthentication yes\n"
            for user, content in (("alice", alice), ("bob", bob)):
                apply_managed_config(
                    "user-access:" + user, "00-" + user + ".conf", content,
                    paths=paths, runner=self._ok_runner,
                )
            text = paths.main.read_text(encoding="utf-8")
            self.assertIn(old_sftp, text)
            self.assertLess(
                text.index("# END SysApps managed SSHD: user-access:bob"),
                text.index("# BEGIN SysApps managed SSHD: user-access:alice"),
            )
            for user, content in (("alice", alice), ("bob", bob)):
                self.assertTrue(managed_config_matches(
                    "user-access:" + user, "00-" + user + ".conf", content,
                    paths=paths, runner=self._ok_runner,
                ))
            remove_managed_config(
                "user-access:alice", "00-alice.conf", paths=paths,
                runner=self._ok_runner,
            )
            remaining = paths.main.read_text(encoding="utf-8")
            self.assertIn(old_sftp, remaining)
            self.assertIn(bob, remaining)
            self.assertNotIn("user-access:alice", remaining)

    def test_nested_managed_marker_is_rejected_without_mutating_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            original = (
                "Port 22\n"
                "# BEGIN SysApps managed SSHD: sftp:ftp\n"
                "# BEGIN SysApps managed SSHD: user-access:alice\n"
                "Match User alice\n    PasswordAuthentication no\n"
                "# END SysApps managed SSHD: user-access:alice\n"
                "Match User ftp\n    PasswordAuthentication no\n"
                "# END SysApps managed SSHD: sftp:ftp\n"
            )
            paths.main.write_text(original, encoding="utf-8")
            with self.assertRaisesRegex(SshdConfigError, "Nested SysApps"):
                remove_managed_config(
                    "sftp:ftp", "sftp-ftp.conf", paths=paths,
                    runner=self._ok_runner,
                )
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)

    def test_old_sftp_marker_nested_leaf_is_pending_and_explicit_apply_repairs_it(self):
        for begin, end in legacy_sftp_markers("ftp"):
            with self.subTest(begin=begin), tempfile.TemporaryDirectory() as tmp:
                paths = self._paths(tmp)
                content = "Match User alice\n    PasswordAuthentication no\nMatch all\n"
                child = (
                    "# BEGIN SysApps managed SSHD: user-access:alice\n"
                    + content
                    + "# END SysApps managed SSHD: user-access:alice\n"
                )
                sftp = "Match User ftp\n    ForceCommand internal-sftp\n"
                original = "Port 22\n" + begin + "\n" + child + sftp + end + "\n"
                paths.main.write_text(original, encoding="utf-8")
                self.assertFalse(managed_config_matches(
                    "user-access:alice", "00-alice.conf", content,
                    paths=paths, runner=self._ok_runner,
                ))
                self.assertEqual(paths.main.read_text(encoding="utf-8"), original)

                with self.assertRaisesRegex(SshdConfigError, "Nested SysApps"):
                    remove_managed_config(
                        "sftp:ftp", "sftp-ftp.conf", paths=paths, runner=self._ok_runner,
                        legacy_markers=legacy_sftp_markers("ftp"),
                    )
                self.assertEqual(paths.main.read_text(encoding="utf-8"), original)

                mutation = apply_managed_config(
                    "user-access:alice", "00-alice.conf", content,
                    paths=paths, runner=self._ok_runner,
                )
                repaired = paths.main.read_text(encoding="utf-8")
                self.assertIn(child, repaired)
                self.assertIn(begin + "\n" + sftp + end + "\n", repaired)
                self.assertLess(repaired.index(child), repaired.index(begin))
                self.assertTrue(managed_config_matches(
                    "user-access:alice", "00-alice.conf", content,
                    paths=paths, runner=self._ok_runner,
                ))
                restore_mutation(mutation)
                self.assertEqual(paths.main.read_text(encoding="utf-8"), original)
                apply_managed_config(
                    "user-access:alice", "00-alice.conf", content,
                    paths=paths, runner=self._ok_runner,
                )
                apply_managed_config(
                    "sftp:ftp", "sftp-ftp.conf", sftp,
                    paths=paths, runner=self._ok_runner,
                    legacy_markers=legacy_sftp_markers("ftp"),
                )
                migrated = paths.main.read_text(encoding="utf-8")
                self.assertNotIn(begin, migrated)
                self.assertNotIn(end, migrated)
                self.assertEqual(migrated.count("Match User ftp\n"), 1)
                self.assertIn(child, migrated)

    def test_old_sftp_marker_insertion_does_not_nest_new_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            old_sftp = (
                "# BEGIN SYS_APPS SFTP ftp\n"
                "Match User ftp\n    ForceCommand internal-sftp\n"
                "# END SYS_APPS SFTP ftp\n"
            )
            paths.main.write_text("Port 22\n" + old_sftp, encoding="utf-8")
            apply_managed_config(
                "user-access:alice", "00-alice.conf",
                "Match User alice\n    PasswordAuthentication no\n",
                paths=paths, runner=self._ok_runner,
            )
            rendered = paths.main.read_text(encoding="utf-8")
            self.assertIn(old_sftp, rendered)
            self.assertLess(rendered.index("# END SysApps managed SSHD: user-access:alice"),
                            rendered.index("# BEGIN SYS_APPS SFTP ftp"))

    def test_crossed_legacy_markers_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            original = (
                "Port 22\n# BEGIN SYS_APPS SFTP ftp\n"
                "# BEGIN SysApps managed SSHD: user-access:alice\n"
                "Match User alice\n    PasswordAuthentication no\n"
                "# END SYS_APPS SFTP ftp\n"
                "# END SysApps managed SSHD: user-access:alice\n"
            )
            paths.main.write_text(original, encoding="utf-8")
            with self.assertRaisesRegex(SshdConfigError, "Mismatched SysApps"):
                apply_managed_config(
                    "user-access:alice", "00-alice.conf",
                    "Match User alice\n    PasswordAuthentication no\n",
                    paths=paths, runner=self._ok_runner,
                )
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)

    def test_backend_migrates_managed_main_block_to_dropin_when_include_becomes_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.main.write_text(
                "Port 22\n"
                "# BEGIN SysApps managed SSHD: user-access:alice\n"
                "Match User alice\n"
                "    PasswordAuthentication no\n"
                "# END SysApps managed SSHD: user-access:alice\n",
                encoding="utf-8",
            )

            first = apply_managed_config(
                "user-access:alice",
                "02-jb-user-alice.conf",
                "Match User alice\n    PasswordAuthentication no\n",
                paths=paths,
                runner=self._ok_runner,
            )
            self.assertEqual(first.backend, BACKEND_MAIN)
            self.assertIn(
                "# BEGIN SysApps managed SSHD: user-access:alice",
                paths.main.read_text(encoding="utf-8"),
            )

            paths.dropin_dir.mkdir()
            paths.main.write_text(
                f"Include {paths.dropin_dir}/*.conf\n"
                + paths.main.read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            second = apply_managed_config(
                "user-access:alice",
                "02-jb-user-alice.conf",
                "Match User alice\n    PasswordAuthentication no\n",
                paths=paths,
                runner=self._ok_runner,
            )
            self.assertEqual(second.backend, BACKEND_DROPIN)
            rendered_main = paths.main.read_text(encoding="utf-8")
            self.assertNotIn(
                "# BEGIN SysApps managed SSHD: user-access:alice",
                rendered_main,
            )
            self.assertTrue(
                (paths.dropin_dir / "02-jb-user-alice.conf").is_file()
            )

    def test_dropin_backend_writes_only_dropin_and_cleans_legacy_main_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            begin = "# BEGIN Legacy alice"
            end = "# END Legacy alice"
            paths.main.write_text(
                f"Include {paths.dropin_dir}/*.conf\n"
                f"{begin}\nold\n{end}\n",
                encoding="utf-8",
            )
            mutation = apply_managed_config(
                "user-access:alice",
                "02-jb-user-alice.conf",
                "Match User alice\n    PubkeyAuthentication yes\n",
                paths=paths,
                runner=self._ok_runner,
                legacy_markers=((begin, end),),
            )
            self.assertEqual(mutation.backend, BACKEND_DROPIN)
            self.assertTrue((paths.dropin_dir / "02-jb-user-alice.conf").is_file())
            self.assertNotIn(begin, paths.main.read_text(encoding="utf-8"))

    def test_remove_cleans_dropin_and_main_managed_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.main.write_text(
                "Port 22\n"
                "# BEGIN SysApps managed SSHD: user-access:alice\n"
                "Match User alice\n"
                "    PubkeyAuthentication yes\n"
                "# END SysApps managed SSHD: user-access:alice\n",
                encoding="utf-8",
            )
            paths.dropin_dir.mkdir()
            dropin = paths.dropin_dir / "02-jb-user-alice.conf"
            dropin.write_text("stale\n", encoding="utf-8")

            mutation = remove_managed_config(
                "user-access:alice",
                "02-jb-user-alice.conf",
                paths=paths,
                runner=self._ok_runner,
            )
            self.assertNotIn(
                "BEGIN SysApps managed SSHD",
                paths.main.read_text(encoding="utf-8"),
            )
            self.assertFalse(dropin.exists())
            restore_mutation(mutation)
            self.assertTrue(dropin.exists())

    def test_managed_config_matches_dropin_and_detects_stale_main_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.dropin_dir.mkdir()
            content = "Match User alice\n    PasswordAuthentication no\n"
            paths.main.write_text(
                f"Include {paths.dropin_dir}/*.conf\n",
                encoding="utf-8",
            )
            apply_managed_config(
                "user-access:alice",
                "00-jb-user-alice.conf",
                content,
                paths=paths,
                runner=self._ok_runner,
            )
            self.assertTrue(
                managed_config_matches(
                    "user-access:alice",
                    "00-jb-user-alice.conf",
                    content,
                    paths=paths,
                    runner=self._ok_runner,
                )
            )
            paths.main.write_text(
                paths.main.read_text(encoding="utf-8")
                + "# BEGIN SysApps managed SSHD: user-access:alice\n"
                + content
                + "# END SysApps managed SSHD: user-access:alice\n",
                encoding="utf-8",
            )
            self.assertFalse(
                managed_config_matches(
                    "user-access:alice",
                    "00-jb-user-alice.conf",
                    content,
                    paths=paths,
                    runner=self._ok_runner,
                )
            )

    def test_managed_config_matches_main_backend_and_absent_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.main.write_text("Port 22\n", encoding="utf-8")
            content = "Match User alice\n    PubkeyAuthentication yes\n"
            apply_managed_config(
                "user-access:alice",
                "00-jb-user-alice.conf",
                content,
                paths=paths,
                runner=self._ok_runner,
            )
            self.assertTrue(
                managed_config_matches(
                    "user-access:alice",
                    "00-jb-user-alice.conf",
                    content,
                    paths=paths,
                    runner=self._ok_runner,
                )
            )
            self.assertFalse(
                managed_config_matches(
                    "user-access:alice",
                    "00-jb-user-alice.conf",
                    None,
                    paths=paths,
                    runner=self._ok_runner,
                )
            )
            remove_managed_config(
                "user-access:alice",
                "00-jb-user-alice.conf",
                paths=paths,
                runner=self._ok_runner,
            )
            self.assertTrue(
                managed_config_matches(
                    "user-access:alice",
                    "00-jb-user-alice.conf",
                    None,
                    paths=paths,
                    runner=self._ok_runner,
                )
            )

    def test_keyboard_interactive_probe_falls_back_to_challenge_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            paths.main.write_text("Port 22\n", encoding="utf-8")

            def runner(args, check=False, timeout=20):
                if "-T" not in args:
                    return types.SimpleNamespace(returncode=0, stdout="", stderr="")
                cfg = Path(args[args.index("-f") + 1]).read_text(encoding="utf-8")
                if cfg.startswith("KbdInteractiveAuthentication"):
                    return types.SimpleNamespace(
                        returncode=255,
                        stdout="",
                        stderr="Bad configuration option",
                    )
                return types.SimpleNamespace(
                    returncode=0,
                    stdout="challengeresponseauthentication no\n",
                    stderr="",
                )

            self.assertEqual(
                detect_keyboard_interactive_directive(
                    paths=paths,
                    runner=runner,
                    probe_user="alice",
                ),
                "ChallengeResponseAuthentication",
            )

    def test_match_probe_uses_match_scope_and_effective_legacy_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            original = (
                "Port 22\nChallengeResponseAuthentication yes\n"
                "Match User external\n    PasswordAuthentication no\n"
            )
            paths.main.write_text(original, encoding="utf-8")
            probes = []

            def runner(args, check=False, timeout=20):
                cfg = Path(args[args.index("-f") + 1]).read_text(encoding="utf-8")
                probes.append(cfg)
                if "    ChallengeResponseAuthentication no" in cfg:
                    return types.SimpleNamespace(
                        returncode=255, stdout="",
                        stderr="Directive not allowed within a Match block",
                    )
                self.assertIn("Match all\n    KbdInteractiveAuthentication no\n", cfg)
                self.assertLess(cfg.index("Port 22"), cfg.index("Match all"))
                self.assertLess(cfg.index("Match all"), cfg.index("Match User external"))
                return types.SimpleNamespace(
                    returncode=0,
                    stdout="kbdinteractiveauthentication no\nchallengeresponseauthentication yes\n",
                    stderr="",
                )

            self.assertEqual(
                detect_keyboard_interactive_directive(
                    paths=paths, runner=runner, probe_user="alice", match_scope=True,
                ),
                "KbdInteractiveAuthentication",
            )
            self.assertEqual(len(probes), 2)
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)

    def test_match_probe_rejects_global_only_spelling(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(tmp)
            original = "Port 22\nChallengeResponseAuthentication yes\n"
            paths.main.write_text(original, encoding="utf-8")

            def runner(args, check=False, timeout=20):
                cfg = Path(args[args.index("-f") + 1]).read_text(encoding="utf-8")
                if "Match all\n    " not in cfg:
                    return types.SimpleNamespace(
                        returncode=0, stdout="challengeresponseauthentication no\n", stderr="",
                    )
                return types.SimpleNamespace(
                    returncode=255, stdout="", stderr="Directive not allowed within a Match block",
                )

            with self.assertRaisesRegex(SshdConfigError, "Match scope"):
                detect_keyboard_interactive_directive(
                    paths=paths, runner=runner, match_scope=True,
                )
            self.assertEqual(paths.main.read_text(encoding="utf-8"), original)
            self.assertEqual(list(paths.main.parent.glob(".jb-sshd-cap-*")), [])

    def test_keyboard_interactive_enabled_reads_effective_flag(self):
        self.assertFalse(keyboard_interactive_enabled({"kbdinteractiveauthentication": "no"}))
        self.assertFalse(keyboard_interactive_enabled({
            "kbdinteractiveauthentication": "no",
            "challengeresponseauthentication": "yes",
        }))
        self.assertTrue(keyboard_interactive_enabled({
            "kbdinteractiveauthentication": "yes",
            "challengeresponseauthentication": "no",
        }))
        self.assertTrue(keyboard_interactive_enabled({"challengeresponseauthentication": "yes"}))
        self.assertFalse(keyboard_interactive_enabled({"challengeresponseauthentication": "no"}))
        with self.assertRaises(SshdConfigError):
            keyboard_interactive_enabled({"kbdinteractiveauthentication": "unknown"})


if __name__ == "__main__":
    unittest.main()
