"""Read-only SSH authentication history.

The public API returns normalized authentication events only. Raw journal/auth
log lines are never returned to callers.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import gzip
import ipaddress
import os
from pathlib import Path
import re
import stat
import subprocess
from typing import Iterable, Sequence


DEFAULT_LIMIT = 10
MAX_LIMIT = 100
DEFAULT_JOURNAL_LINES = 4000
DEFAULT_LOG_LINES_PER_FILE = 4000
DEFAULT_LOG_FILES = 5
DEFAULT_AUTH_LOG = Path("/var/log/auth.log")

_RESULT_ACCEPTED = "accepted"
_RESULT_FAILED = "failed"

_SSHD_EVENT_RE = re.compile(
    r"\b(?P<result>Accepted|Failed)\s+"
    r"(?P<method>[^\s]+)\s+"
    r"for\s+"
    r"(?:(?:invalid|authenticating)\s+user\s+)?"
    r"(?P<user>[^\s]+)\s+"
    r"from\s+(?P<source>[^\s]+)"
    r"(?:\s+port\s+(?P<port>\d+))?\b",
    re.IGNORECASE,
)
_JOURNAL_TS_RE = re.compile(r"^(?P<ts>\S+)\s+(?P<rest>.*)$")
_AUTHLOG_TS_RE = re.compile(
    r"^(?P<month>[A-Z][a-z]{2})\s+"
    r"(?P<day>\d{1,2})\s+"
    r"(?P<time>\d{2}:\d{2}:\d{2})\s+"
    r"(?P<rest>.*)$"
)
_MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}


@dataclass(frozen=True)
class SshLoginEvent:
    timestamp: datetime
    username: str
    source_ip: str
    source_port: int | None
    method: str
    result: str
    backend: str


def _normalize_method(value: str) -> str:
    method = str(value or "").strip().lower()
    if method.startswith("keyboard-interactive"):
        return "keyboard-interactive"
    if method.startswith("publickey"):
        return "publickey"
    if method.startswith("password"):
        return "password"
    if method.startswith("hostbased"):
        return "hostbased"
    if method.startswith("gssapi"):
        return "gssapi"
    return method or "unknown"


def _normalize_ip(value: str) -> str | None:
    candidate = str(value or "").strip().strip("[]")
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def _parse_event_body(
    text: str,
    *,
    timestamp: datetime,
    backend: str,
) -> SshLoginEvent | None:
    match = _SSHD_EVENT_RE.search(text)
    if not match:
        return None
    source_ip = _normalize_ip(match.group("source"))
    if source_ip is None:
        return None

    raw_port = match.group("port")
    source_port: int | None = None
    if raw_port is not None:
        try:
            source_port = int(raw_port)
        except ValueError:
            return None
        if not (1 <= source_port <= 65535):
            return None

    result = match.group("result").lower()
    if result not in {_RESULT_ACCEPTED, _RESULT_FAILED}:
        return None

    return SshLoginEvent(
        timestamp=timestamp,
        username=match.group("user"),
        source_ip=source_ip,
        source_port=source_port,
        method=_normalize_method(match.group("method")),
        result=result,
        backend=backend,
    )


def _parse_iso_timestamp(value: str, *, local_tz) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None

    # journalctl short-iso on older systemd uses +HHMM. Python 3.10's
    # fromisoformat is stricter, so normalize that form explicitly.
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=local_tz)
    return parsed


def parse_journal_line(
    line: str,
    *,
    local_tz=None,
) -> SshLoginEvent | None:
    tz = local_tz or datetime.now().astimezone().tzinfo or timezone.utc
    match = _JOURNAL_TS_RE.match(str(line or "").strip())
    if not match:
        return None
    timestamp = _parse_iso_timestamp(match.group("ts"), local_tz=tz)
    if timestamp is None:
        return None
    return _parse_event_body(
        match.group("rest"),
        timestamp=timestamp,
        backend="journal",
    )


def _authlog_timestamp(
    month: str,
    day: int,
    time_text: str,
    *,
    now: datetime,
) -> datetime | None:
    month_no = _MONTHS.get(month)
    if month_no is None:
        return None
    try:
        hour, minute, second = (int(value) for value in time_text.split(":"))
        candidate = datetime(
            now.year,
            month_no,
            day,
            hour,
            minute,
            second,
            tzinfo=now.tzinfo,
        )
    except (TypeError, ValueError):
        return None

    # Around New Year a December log parsed in January belongs to last year.
    if candidate - now > timedelta(days=1):
        try:
            candidate = candidate.replace(year=now.year - 1)
        except ValueError:
            return None
    return candidate


def parse_auth_log_line(
    line: str,
    *,
    now: datetime | None = None,
) -> SshLoginEvent | None:
    current = now or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    text = str(line or "").strip()
    # Modern rsyslog can emit RFC3339/ISO timestamps.
    iso_match = _JOURNAL_TS_RE.match(text)
    if iso_match:
        timestamp = _parse_iso_timestamp(
            iso_match.group("ts"),
            local_tz=current.tzinfo,
        )
        if timestamp is not None:
            event = _parse_event_body(
                iso_match.group("rest"),
                timestamp=timestamp,
                backend="auth.log",
            )
            if event is not None:
                return event

    match = _AUTHLOG_TS_RE.match(text)
    if not match:
        return None
    timestamp = _authlog_timestamp(
        match.group("month"),
        int(match.group("day")),
        match.group("time"),
        now=current,
    )
    if timestamp is None:
        return None
    return _parse_event_body(
        match.group("rest"),
        timestamp=timestamp,
        backend="auth.log",
    )


def _journal_lines(
    *,
    max_lines: int = DEFAULT_JOURNAL_LINES,
    timeout: float = 5.0,
) -> tuple[str, ...]:
    cmd = [
        "journalctl",
        "--no-pager",
        "--quiet",
        "--reverse",
        "--lines",
        str(max(1, int(max_lines))),
        "--output",
        "short-iso",
        "-u",
        "ssh.service",
        "-u",
        "sshd.service",
    ]
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return ()
    if result.returncode != 0:
        return ()
    return tuple(result.stdout.splitlines())


def _safe_plain_tail(
    path: Path,
    *,
    max_lines: int,
    max_bytes: int = 4 * 1024 * 1024,
) -> tuple[str, ...]:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return ()
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return ()
        size = min(st.st_size, max_bytes)
        os.lseek(fd, max(0, st.st_size - size), os.SEEK_SET)
        raw = os.read(fd, size)
    except OSError:
        return ()
    finally:
        os.close(fd)

    text = raw.decode("utf-8", "replace")
    lines = text.splitlines()
    # When reading from the middle of a file, discard the first partial line.
    if st.st_size > size and lines:
        lines = lines[1:]
    return tuple(lines[-max_lines:])


def _safe_gzip_tail(
    path: Path,
    *,
    max_lines: int,
    max_decompressed_bytes: int = 16 * 1024 * 1024,
) -> tuple[str, ...]:
    try:
        st = path.lstat()
    except OSError:
        return ()
    if not stat.S_ISREG(st.st_mode):
        return ()

    lines: deque[str] = deque(maxlen=max_lines)
    total = 0
    try:
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                total += len(line.encode("utf-8", "replace"))
                if total > max_decompressed_bytes:
                    return ()
                lines.append(line.rstrip("\r\n"))
    except (OSError, EOFError):
        return ()
    return tuple(lines)


def _auth_log_paths(
    base: Path = DEFAULT_AUTH_LOG,
    *,
    max_files: int = DEFAULT_LOG_FILES,
) -> tuple[Path, ...]:
    paths: list[Path] = [base]
    for index in range(1, max(1, int(max_files))):
        plain = Path(f"{base}.{index}")
        compressed = Path(f"{base}.{index}.gz")
        if plain.exists():
            paths.append(plain)
        elif compressed.exists():
            paths.append(compressed)
    return tuple(paths)


def _auth_log_lines(
    *,
    base: Path = DEFAULT_AUTH_LOG,
    max_files: int = DEFAULT_LOG_FILES,
    max_lines_per_file: int = DEFAULT_LOG_LINES_PER_FILE,
) -> tuple[str, ...]:
    lines: list[str] = []
    for path in _auth_log_paths(base, max_files=max_files):
        if path.suffix == ".gz":
            values = _safe_gzip_tail(
                path,
                max_lines=max_lines_per_file,
            )
        else:
            values = _safe_plain_tail(
                path,
                max_lines=max_lines_per_file,
            )
        lines.extend(values)
    return tuple(lines)


def _event_key(event: SshLoginEvent) -> tuple[object, ...]:
    return (
        event.timestamp.replace(microsecond=0).astimezone(timezone.utc),
        event.username,
        event.source_ip,
        event.source_port,
        event.method,
        event.result,
    )


def _filter_events(
    values: Iterable[SshLoginEvent | None],
    *,
    username: str,
    include_failed: bool,
) -> list[SshLoginEvent]:
    result: list[SshLoginEvent] = []
    for event in values:
        if event is None or event.username != username:
            continue
        if not include_failed and event.result != _RESULT_ACCEPTED:
            continue
        result.append(event)
    return result


def get_ssh_login_history(
    username: str,
    *,
    limit: int = DEFAULT_LIMIT,
    include_failed: bool = False,
    journal_max_lines: int = DEFAULT_JOURNAL_LINES,
    auth_log: Path = DEFAULT_AUTH_LOG,
    auth_log_files: int = DEFAULT_LOG_FILES,
    auth_log_lines_per_file: int = DEFAULT_LOG_LINES_PER_FILE,
    now: datetime | None = None,
) -> tuple[SshLoginEvent, ...]:
    user = str(username or "").strip()
    if not user:
        return ()
    count = max(1, min(int(limit), MAX_LIMIT))
    current = now or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    journal = _filter_events(
        (
            parse_journal_line(line, local_tz=current.tzinfo)
            for line in _journal_lines(max_lines=journal_max_lines)
        ),
        username=user,
        include_failed=include_failed,
    )

    events = list(journal)
    if len(events) < count:
        events.extend(
            _filter_events(
                (
                    parse_auth_log_line(line, now=current)
                    for line in _auth_log_lines(
                        base=auth_log,
                        max_files=auth_log_files,
                        max_lines_per_file=auth_log_lines_per_file,
                    )
                ),
                username=user,
                include_failed=include_failed,
            )
        )

    unique: dict[tuple[object, ...], SshLoginEvent] = {}
    # Journal is appended first and therefore wins over duplicated auth.log rows.
    for event in events:
        unique.setdefault(_event_key(event), event)

    ordered = sorted(
        unique.values(),
        key=lambda item: item.timestamp,
        reverse=True,
    )
    return tuple(ordered[:count])
