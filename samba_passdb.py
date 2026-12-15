"""Local standalone Samba passdb lifecycle; never expose or persist passwords."""
from __future__ import annotations

from dataclasses import dataclass
import os
import pwd
import re
import shutil
import subprocess

SERVICE_USER = "sftp_samba_user"
PRESENT = "PRESENT"
DISABLED = "DISABLED"
ABSENT = "ABSENT"
UNAVAILABLE = "UNAVAILABLE"
UNSUPPORTED = "UNSUPPORTED"
UNKNOWN = "UNKNOWN"
AVAILABLE = "AVAILABLE"
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,126}")
_ENV = dict(os.environ, LC_ALL="C", LANG="C")


class SambaPassdbError(RuntimeError):
    """Sanitized failure; command output and credentials are intentionally omitted."""


@dataclass(frozen=True)
class BackendStatus:
    state: str
    backend: str = ""
    role: str = ""
    unix_password_sync: bool | None = None
    reason: str = ""


@dataclass(frozen=True)
class AccountStatus:
    state: str
    uid: int | None = None
    backend: str = ""


def _run(args: list[str], *, password: str | None = None) -> str:
    path = shutil.which(args[0])
    if not path:
        raise SambaPassdbError("Required Samba utility is unavailable.")
    data = None
    if password is not None:
        if not isinstance(password, str) or not password or any(c in password for c in "\r\n\0"):
            raise SambaPassdbError("Invalid Samba password input.")
        data = password + "\n" + password + "\n"
    try:
        result = subprocess.run(
            [path, *args[1:]], input=data, text=True, capture_output=True,
            check=True, timeout=30, env=_ENV,
        )
        return result.stdout
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise SambaPassdbError(f"{args[0]} failed; inspect Samba configuration locally.") from None


def inspect_backend() -> BackendStatus:
    """Only supported local passdb backends on a standalone Samba server."""
    if not shutil.which("smbd"):
        return BackendStatus(UNKNOWN if shutil.which("pdbedit") else UNAVAILABLE, reason="smbd not available")
    if os.geteuid() != 0 or not all(shutil.which(x) for x in ("testparm", "pdbedit", "smbpasswd")):
        return BackendStatus(UNKNOWN, reason="root or Samba utilities required")
    try:
        role = _run(["testparm", "-s", "--parameter-name=server role"]).strip().lower()
        backend = _run(["testparm", "-s", "--parameter-name=passdb backend"]).strip()
        name = backend.split(":", 1)[0].strip().lower()
        if role != "standalone server":
            return BackendStatus(UNSUPPORTED, name, role, reason="not a standalone server")
        if name not in ("tdbsam", "smbpasswd"):
            return BackendStatus(UNSUPPORTED, name, role, reason="unsupported passdb backend")
        sync = _run(["testparm", "-s", "--parameter-name=unix password sync"]).strip().lower()
        if sync not in ("yes", "true", "1", "no", "false", "0"):
            return BackendStatus(UNKNOWN, name, role, reason="unknown Unix password sync setting")
        # Root local passdb operations never use the remote smbd password-change
        # protocol. The global sync setting is reported, not changed.
        return BackendStatus(AVAILABLE, name, role, sync in ("yes", "true", "1"))
    except SambaPassdbError:
        return BackendStatus(UNKNOWN, reason="Samba configuration query failed")


def _name(username: str) -> str:
    if not isinstance(username, str) or not _NAME.fullmatch(username):
        raise SambaPassdbError("Invalid local Samba account name.")
    return username


def _local_uid(username: str) -> int:
    from .systemUserManager import _local_group_record, SystemUserGroupError
    name = _name(username)
    if name.lower() in ("root", SERVICE_USER):
        raise SambaPassdbError("Protected account.")
    try:
        entry = pwd.getpwnam(name)
        local = _local_group_record("passwd", name)
        if entry.pw_uid == 0 or (
            int(local[2]), int(local[3]), local[5]
        ) != (entry.pw_uid, entry.pw_gid, entry.pw_dir):
            raise SambaPassdbError("Not a verified non-root local system account.")
        return entry.pw_uid
    except (KeyError, OSError, ValueError, SystemUserGroupError):
        raise SambaPassdbError("Cannot verify local system account.") from None


def _account_rows() -> tuple[tuple[str, int], ...]:
    """Non-hash passdb inventory; malformed/failed reads are not absence."""
    rows = []
    for line in _run(["pdbedit", "-L"]).splitlines():
        if not line.strip():
            continue
        parts = line.split(":", 2)
        if len(parts) != 3 or not parts[1].isdigit() or not parts[0]:
            raise SambaPassdbError("Unexpected Samba account list.")
        rows.append((parts[0], int(parts[1])))
    return tuple(rows)


def list_account_uids() -> tuple[BackendStatus, dict[str, int]]:
    """One bounded logical inventory for a user table; no per-user subprocesses."""
    backend = inspect_backend()
    if backend.state != AVAILABLE:
        return backend, {}
    try:
        rows = _account_rows()
        if len({name.casefold() for name, _ in rows}) != len(rows):
            raise SambaPassdbError("Ambiguous Samba account list.")
        return backend, dict(rows)
    except SambaPassdbError:
        return BackendStatus(UNKNOWN, backend.backend, backend.role,
                             backend.unix_password_sync, "passdb inventory failed"), {}


def _read_account(username: str, backend: BackendStatus) -> AccountStatus:
    if backend.state != AVAILABLE:
        return AccountStatus(backend.state, backend=backend.backend)
    name = _name(username)
    matches = [(candidate, uid) for candidate, uid in _account_rows()
               if candidate.casefold() == name.casefold()]
    if not matches:
        return AccountStatus(ABSENT, backend=backend.backend)
    if len(matches) != 1 or matches[0][0] != name:
        raise SambaPassdbError("Ambiguous Samba account name.")
    detail = _run(["pdbedit", "-L", "-v", "-u", name])
    users = re.findall(r"^Unix username:\s*(\S+)\s*$", detail, re.M)
    flags = re.findall(r"^Account Flags:\s*\[([A-Z ]+)\]\s*$", detail, re.M)
    if users != [name] or len(flags) != 1 or "U" not in flags[0] or any(x in flags[0] for x in "WSI"):
        raise SambaPassdbError("Cannot verify ordinary Samba account flags.")
    return AccountStatus(DISABLED if "D" in flags[0] else PRESENT,
                         matches[0][1], backend.backend)


def inspect_account(username: str) -> AccountStatus:
    """Read-only; unknown and unsupported must never be treated as absence."""
    try:
        return _read_account(username, inspect_backend())
    except SambaPassdbError:
        return AccountStatus(UNKNOWN)


def _before(username: str, expected_uid: int, expected: AccountStatus) -> AccountStatus:
    if type(expected_uid) is not int or expected_uid <= 0 or _local_uid(username) != expected_uid:
        raise SambaPassdbError("Local account identity changed.")
    current = inspect_account(username)
    if current != expected or current.state not in (ABSENT, PRESENT, DISABLED):
        raise SambaPassdbError("Samba account state changed or is not supported.")
    if current.state != ABSENT and current.uid != expected_uid:
        raise SambaPassdbError("Samba and local Unix account identities differ.")
    return current


def _verify(username: str, uid: int, backend: str, state: str) -> AccountStatus:
    if _local_uid(username) != uid:
        raise SambaPassdbError("Local identity changed after Samba operation.")
    after = inspect_account(username)
    if after.state != state or after.backend != backend or (
        state != ABSENT and after.uid != uid
    ):
        raise SambaPassdbError("Samba operation could not be verified; inspect live account.")
    return after


def create_account(username: str, password: str, *, expected_uid: int,
                   expected: AccountStatus) -> AccountStatus:
    """Explicit create only. No shares, Unix passwords, or service restarts."""
    before = _before(username, expected_uid, expected)
    if before.state != ABSENT:
        raise SambaPassdbError("Samba account already exists; use password update.")
    _run(["pdbedit", "-a", "-t", "-u", username], password=password)
    return _verify(username, expected_uid, before.backend, PRESENT)


def change_password(username: str, password: str, *, expected_uid: int,
                    expected: AccountStatus) -> AccountStatus:
    before = _before(username, expected_uid, expected)
    if before.state not in (PRESENT, DISABLED):
        raise SambaPassdbError("Samba account does not exist; use create.")
    _run(["smbpasswd", "-L", "-s", username], password=password)
    if before.state == DISABLED:
        after = inspect_account(username)
        if after.state == PRESENT and after.uid == expected_uid and after.backend == before.backend:
            _run(["smbpasswd", "-L", "-d", username])
    return _verify(username, expected_uid, before.backend, before.state)


def delete_account(username: str, *, expected_uid: int,
                   expected: AccountStatus) -> AccountStatus:
    """Delete only the selected local Samba identity; Unix account stays intact."""
    before = _before(username, expected_uid, expected)
    if before.state == ABSENT:
        return before
    _run(["pdbedit", "-x", "-u", username])
    return _verify(username, expected_uid, before.backend, ABSENT)
