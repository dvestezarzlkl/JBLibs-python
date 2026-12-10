from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import gzip
import tempfile
import unittest
from unittest.mock import patch

import ssh_login_history as history


class SshLoginHistoryParserTests(unittest.TestCase):
    def test_parse_journal_accepted_publickey_ipv4(self):
        event = history.parse_journal_line(
            "2026-12-10T12:41:04+0100 host sshd[123]: "
            "Accepted publickey for dvestezar from 192.168.88.10 "
            "port 54321 ssh2: ED25519 SHA256:not-returned"
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.username, "dvestezar")
        self.assertEqual(event.source_ip, "192.168.88.10")
        self.assertEqual(event.source_port, 54321)
        self.assertEqual(event.method, "publickey")
        self.assertEqual(event.result, "accepted")
        self.assertEqual(event.backend, "journal")

    def test_parse_journal_utc_z_timestamp(self):
        event = history.parse_journal_line(
            "2026-12-10T11:41:04Z host sshd[123]: "
            "Accepted password for alice from 192.0.2.20 port 2222 ssh2"
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.timestamp.utcoffset().total_seconds(), 0)

    def test_parse_keyboard_interactive_ipv6(self):
        event = history.parse_journal_line(
            "2026-12-10T12:41:04+01:00 host sshd[123]: "
            "Accepted keyboard-interactive/pam for alice "
            "from 2001:db8::15 port 2222 ssh2"
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.source_ip, "2001:db8::15")
        self.assertEqual(event.method, "keyboard-interactive")

    def test_parse_failed_invalid_user(self):
        event = history.parse_journal_line(
            "2026-12-10T12:41:04+0100 host sshd[123]: "
            "Failed password for invalid user nobody from 192.0.2.4 "
            "port 1234 ssh2"
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.username, "nobody")
        self.assertEqual(event.result, "failed")
        self.assertEqual(event.method, "password")

    def test_parse_legacy_auth_log_rolls_december_into_previous_year(self):
        now = datetime(2027, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
        event = history.parse_auth_log_line(
            "Dec 31 23:59:58 host sshd[12]: "
            "Accepted password for alice from 198.51.100.8 port 3333 ssh2",
            now=now,
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.timestamp.year, 2026)
        self.assertEqual(event.backend, "auth.log")

    def test_non_ip_source_is_rejected(self):
        self.assertIsNone(
            history.parse_journal_line(
                "2026-12-10T12:41:04+0100 host sshd[123]: "
                "Accepted password for alice from not-an-ip port 22 ssh2"
            )
        )


class SshLoginHistoryCollectionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 10, 14, 0, 0, tzinfo=timezone.utc)

    def test_journal_filters_exact_user_and_failed_by_default(self):
        lines = (
            "2026-12-10T12:00:00+00:00 host sshd[1]: "
            "Accepted password for alice from 192.0.2.1 port 1001 ssh2",
            "2026-12-10T12:01:00+00:00 host sshd[1]: "
            "Failed password for alice from 192.0.2.2 port 1002 ssh2",
            "2026-12-10T12:02:00+00:00 host sshd[1]: "
            "Accepted password for alice2 from 192.0.2.3 port 1003 ssh2",
        )
        with (
            patch.object(history, "_journal_lines", return_value=lines),
            patch.object(history, "_auth_log_lines", return_value=()),
        ):
            events = history.get_ssh_login_history(
                "alice",
                limit=10,
                now=self.now,
            )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].source_ip, "192.0.2.1")

    def test_include_failed_and_sort_newest_first(self):
        lines = (
            "2026-12-10T12:00:00+00:00 host sshd[1]: "
            "Accepted password for alice from 192.0.2.1 port 1001 ssh2",
            "2026-12-10T12:03:00+00:00 host sshd[1]: "
            "Failed password for alice from 192.0.2.2 port 1002 ssh2",
        )
        with (
            patch.object(history, "_journal_lines", return_value=lines),
            patch.object(history, "_auth_log_lines", return_value=()),
        ):
            events = history.get_ssh_login_history(
                "alice",
                include_failed=True,
                now=self.now,
            )
        self.assertEqual([item.result for item in events], ["failed", "accepted"])

    def test_auth_log_fills_missing_journal_and_deduplicates(self):
        journal = (
            "2026-12-10T12:00:00+00:00 host sshd[1]: "
            "Accepted publickey for alice from 192.0.2.1 port 1001 ssh2",
        )
        auth = (
            "2026-12-10T12:00:00+00:00 host sshd[1]: "
            "Accepted publickey for alice from 192.0.2.1 port 1001 ssh2",
            "Dec 10 11:00:00 host sshd[2]: "
            "Accepted password for alice from 192.0.2.2 port 1002 ssh2",
        )
        with (
            patch.object(history, "_journal_lines", return_value=journal),
            patch.object(history, "_auth_log_lines", return_value=auth),
        ):
            events = history.get_ssh_login_history(
                "alice",
                limit=2,
                now=self.now,
            )
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].backend, "journal")
        self.assertEqual(events[1].source_ip, "192.0.2.2")

    def test_limit_is_bounded(self):
        lines = tuple(
            f"2026-12-10T12:{index % 60:02d}:00+00:00 host sshd[1]: "
            f"Accepted password for alice from 192.0.2.{(index % 200) + 1} "
            f"port {1000 + index} ssh2"
            for index in range(120)
        )
        with (
            patch.object(history, "_journal_lines", return_value=lines),
            patch.object(history, "_auth_log_lines", return_value=()),
        ):
            events = history.get_ssh_login_history(
                "alice",
                limit=999,
                now=self.now,
            )
        self.assertLessEqual(len(events), history.MAX_LIMIT)

    def test_plain_and_gzip_auth_log_readers_are_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "auth.log"
            base.write_text(
                "one\ntwo\nthree\nfour\n",
                encoding="utf-8",
            )
            with gzip.open(
                Path(f"{base}.1.gz"),
                "wt",
                encoding="utf-8",
            ) as stream:
                stream.write("old-one\nold-two\nold-three\n")

            lines = history._auth_log_lines(
                base=base,
                max_files=3,
                max_lines_per_file=2,
            )
        self.assertEqual(
            lines,
            ("three", "four", "old-two", "old-three"),
        )


if __name__ == "__main__":
    unittest.main()
