"""Read-only SSH/admin security inspection helpers.

No function in this module changes accounts, PAM, sudoers or sshd.
"""
from __future__ import annotations

from dataclasses import dataclass
import base64
import glob
import grp
import hashlib
import os
from pathlib import Path
import pwd
import re
import shlex
import subprocess
from typing import Iterable


@dataclass(frozen=True)
class PasswordState:
    code: str
    has_password: bool | None
    locked: bool | None


@dataclass(frozen=True)
class AuthorizedKeyEntry:
    line_no: int
    key_type: str
    fingerprint: str
    comment: str
    options: str
    line: str
    valid: bool


@dataclass(frozen=True)
class TotpState:
    package_installed: bool
    pam_module_installed: bool
    pam_sshd_enabled: bool
    user_secret_present: bool
    user_secret_safe: bool
    pam_sshd_required: bool = False


@dataclass(frozen=True)
class SshEffectiveConfig:
    permit_root_login: str = ""
    password_authentication: str = ""
    pubkey_authentication: str = ""
    kbd_interactive_authentication: str = ""
    authentication_methods: str = ""
    use_pam: str = ""


@dataclass(frozen=True)
class AdminAccountState:
    username: str
    uid: int
    uid0: bool
    sudo_group: bool
    effective_sudo: bool | None
    sudo_nopasswd_managed: bool
    authorized_keys: int
    password: PasswordState
    totp: TotpState
    effective_ssh: SshEffectiveConfig | None


def _run(args: list[str], *, timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, text=True, capture_output=True, check=False, timeout=timeout,
        env=dict(os.environ, LC_ALL="C", LANG="C", LANGUAGE="C"),
    )


def _authorized_key_type(token: str) -> bool:
    return token.startswith(("ssh-", "ecdsa-", "sk-"))


def _authorized_key_entry(raw: str, line_no: int) -> AuthorizedKeyEntry | None:
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    try:
        fields = shlex.split(line, posix=True)
    except ValueError:
        fields = []
    for index in range(max(0, len(fields) - 1)):
        key_type = fields[index]
        if not _authorized_key_type(key_type):
            continue
        encoded = fields[index + 1]
        try:
            padding = "=" * (-len(encoded) % 4)
            blob = base64.b64decode(encoded + padding, validate=True)
        except (ValueError, TypeError):
            continue
        fingerprint = "SHA256:" + base64.b64encode(
            hashlib.sha256(blob).digest()
        ).decode("ascii").rstrip("=")
        return AuthorizedKeyEntry(
            line_no=line_no,
            key_type=key_type,
            fingerprint=fingerprint,
            comment=" ".join(fields[index + 2:]),
            options=" ".join(fields[:index]),
            line=line,
            valid=True,
        )
    return AuthorizedKeyEntry(
        line_no=line_no,
        key_type="UNKNOWN",
        fingerprint="",
        comment="",
        options="",
        line=line,
        valid=False,
    )


def parse_authorized_key_line(
    raw: str,
    line_no: int = 1,
) -> AuthorizedKeyEntry | None:
    """Parse one public authorized_keys line without reading or mutating files."""
    return _authorized_key_entry(raw, line_no)


def list_authorized_keys(username: str) -> tuple[AuthorizedKeyEntry, ...]:
    """Read the effective authorized_keys file without changing it."""
    try:
        entry = pwd.getpwnam(username)
    except KeyError:
        return ()
    path = Path(entry.pw_dir) / ".ssh" / "authorized_keys"
    try:
        if path.is_symlink() or not path.is_file():
            return ()
        result: list[AuthorizedKeyEntry] = []
        for line_no, raw in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(),
            start=1,
        ):
            item = _authorized_key_entry(raw, line_no)
            if item is not None:
                result.append(item)
        return tuple(result)
    except OSError:
        return ()


def authorized_key_count(username: str) -> int:
    return len(list_authorized_keys(username))


def _locked_password_has_hash(username: str) -> bool | None:
    """Return whether a locked shadow entry still contains a password hash.

    passwd -S reports only the lock state for L/LK and cannot distinguish
    a locked stored hash from an account that has no stored password.
    Read the NSS shadow entry only for that ambiguous case and reduce it
    immediately to a boolean; the shadow value itself is never returned
    or logged.
    """
    try:
        result = _run(["getent", "shadow", username])
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None

    for raw in result.stdout.splitlines():
        fields = raw.split(":")
        if len(fields) < 2 or fields[0] != username:
            continue
        value = fields[1]
        while value.startswith("!"):
            value = value[1:]
        if not value or value.startswith("*"):
            return False
        return True
    return None


def password_state(username: str) -> PasswordState:
    try:
        result = _run(["passwd", "-S", username])
    except (OSError, subprocess.SubprocessError):
        return PasswordState("unknown", None, None)
    if result.returncode != 0:
        return PasswordState("unknown", None, None)
    fields = result.stdout.split()
    if len(fields) < 2:
        return PasswordState("unknown", None, None)
    code = fields[1].upper()
    if code == "P":
        return PasswordState(code, True, False)
    if code in {"L", "LK"}:
        return PasswordState(code, _locked_password_has_hash(username), True)
    if code in {"NP", "N"}:
        return PasswordState(code, False, False)
    return PasswordState(code, None, None)


def _sudo_group_members() -> set[str]:
    try:
        sudo = grp.getgrnam("sudo")
    except KeyError:
        return set()
    members = set(sudo.gr_mem)
    for entry in pwd.getpwall():
        if entry.pw_gid == sudo.gr_gid:
            members.add(entry.pw_name)
    return members


def effective_sudo(username: str) -> bool | None:
    try:
        result = _run(["sudo", "-n", "-l", "-U", username])
    except (OSError, subprocess.SubprocessError):
        return None
    # List mode can exit 0 even when the queried user is explicitly denied
    # (observed with sudo 1.9.15p5). Interpret a precise denial BEFORE success.
    # An error, ambiguous denial, or empty response is never proof of absence.
    if result.returncode not in (0, 1):
        return None
    lines = [line.strip() for line in
             ((result.stdout or "") + "\n" + (result.stderr or "")).splitlines()
             if line.strip()]
    name = re.escape(username)
    denial = re.compile(
        rf"(?i)(?:user {name} is not allowed to run sudo on .+|"
        rf"(?:sorry, )?user {name} may not run sudo on .+|"
        rf"(?:user )?{name} is not in the sudoers file\.?(?:  This incident will be reported\.)?)"
    )
    if len(lines) == 1 and denial.fullmatch(lines[0]):
        return False
    if any(denial.fullmatch(line) for line in lines):
        return None
    if result.returncode == 0 and lines:
        return True
    return None


def _managed_nopasswd(username: str) -> bool:
    return Path(f"/etc/sudoers.d/90-jb-user-{username}-nopasswd").is_file()


def _package_installed(package: str) -> bool:
    try:
        result = _run(["dpkg-query", "-W", "-f=${Status}", package])
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == "install ok installed"


def _google_pam_module_installed() -> bool:
    patterns = (
        "/lib/security/pam_google_authenticator.so",
        "/lib/*/security/pam_google_authenticator.so",
        "/usr/lib/security/pam_google_authenticator.so",
        "/usr/lib/*/security/pam_google_authenticator.so",
    )
    return any(glob.glob(pattern) for pattern in patterns)


def _pam_sshd_google_state(
    path: Path = Path("/etc/pam.d/sshd"),
    *,
    _seen: set[Path] | None = None,
) -> tuple[bool, bool]:
    """Return (reachable, required) for Google Authenticator in SSH PAM auth."""
    seen = set() if _seen is None else _seen
    try:
        canonical = path.resolve(strict=False)
    except OSError:
        canonical = path
    if canonical in seen:
        return False, False
    seen.add(canonical)

    try:
        if path.is_symlink() or not path.is_file():
            return False, False
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False, False

    enabled = False
    required = False
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        include = re.match(r"^@include\s+([A-Za-z0-9._-]+)\s*$", line)
        if include is None:
            include = re.match(
                r"^auth\s+(?:include|substack)\s+([A-Za-z0-9._-]+)\b",
                line,
            )
        if include is not None:
            child_enabled, child_required = _pam_sshd_google_state(
                path.parent / include.group(1),
                _seen=seen,
            )
            enabled = enabled or child_enabled
            required = required or child_required
            continue

        if not re.match(r"^auth\s+", line):
            continue
        if not re.search(r"\bpam_google_authenticator\.so\b", line):
            continue

        enabled = True
        fields = line.split()
        control = fields[1].lower() if len(fields) > 1 else ""
        if control in {"required", "requisite"}:
            required = True

    return enabled, required


def _pam_sshd_google_enabled(path: Path = Path("/etc/pam.d/sshd")) -> bool:
    """Backward-compatible reachability helper."""
    return _pam_sshd_google_state(path)[0]


def totp_state(username: str) -> TotpState:
    package = _package_installed("libpam-google-authenticator")
    module = _google_pam_module_installed()
    pam_enabled, pam_required = _pam_sshd_google_state()
    try:
        user = pwd.getpwnam(username)
    except KeyError:
        return TotpState(
            package,
            module,
            pam_enabled,
            False,
            False,
            pam_required,
        )
    secret = Path(user.pw_dir) / ".google_authenticator"
    present = False
    safe = False
    try:
        st = secret.lstat()
        present = secret.is_file() and not secret.is_symlink()
        mode = st.st_mode & 0o777
        safe = present and st.st_uid == user.pw_uid and (mode & 0o077) == 0
    except OSError:
        pass
    return TotpState(
        package,
        module,
        pam_enabled,
        present,
        safe,
        pam_required,
    )


def get_ssh_ports() -> tuple[int, ...]:
    """Return configured SSHD listen ports from the effective global config."""
    try:
        result = _run(["sshd", "-T"])
    except (OSError, subprocess.SubprocessError):
        return ()
    if result.returncode != 0:
        return ()

    ports: list[int] = []
    for raw in result.stdout.splitlines():
        key, sep, value = raw.partition(" ")
        if not sep or key.strip().lower() != "port":
            continue
        try:
            port = int(value.strip())
        except ValueError:
            continue
        if 1 <= port <= 65535 and port not in ports:
            ports.append(port)
    return tuple(ports)


def get_ssh_port() -> int | None:
    """Return the primary configured SSHD port, or None when unresolved."""
    ports = get_ssh_ports()
    return ports[0] if ports else None


def sshd_effective(
    username: str,
    *,
    address: str = "127.0.0.1",
    host: str = "localhost",
) -> SshEffectiveConfig | None:
    try:
        result = _run([
            "sshd", "-T", "-C",
            f"user={username},host={host},addr={address}",
        ])
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    values: dict[str, str] = {}
    wanted = {
        "permitrootlogin",
        "passwordauthentication",
        "pubkeyauthentication",
        "kbdinteractiveauthentication",
        "authenticationmethods",
        "usepam",
    }
    for raw in result.stdout.splitlines():
        key, sep, value = raw.partition(" ")
        key = key.strip().lower()
        if sep and key in wanted:
            values[key] = value.strip()
    return SshEffectiveConfig(
        permit_root_login=values.get("permitrootlogin", ""),
        password_authentication=values.get("passwordauthentication", ""),
        pubkey_authentication=values.get("pubkeyauthentication", ""),
        kbd_interactive_authentication=values.get("kbdinteractiveauthentication", ""),
        authentication_methods=values.get("authenticationmethods", ""),
        use_pam=values.get("usepam", ""),
    )


def admin_usernames() -> tuple[str, ...]:
    """Return root/UID0 and sudo-group accounts, sorted with root first."""
    sudo_members = _sudo_group_members()
    result: set[str] = set(sudo_members)
    for entry in pwd.getpwall():
        if entry.pw_uid == 0:
            result.add(entry.pw_name)
    return tuple(sorted(result, key=lambda value: (value != "root", value)))


def inspect_admin_accounts(
    *,
    address: str = "127.0.0.1",
) -> tuple[AdminAccountState, ...]:
    sudo_members = _sudo_group_members()
    states: list[AdminAccountState] = []
    for username in admin_usernames():
        try:
            entry = pwd.getpwnam(username)
        except KeyError:
            continue
        states.append(AdminAccountState(
            username=username,
            uid=entry.pw_uid,
            uid0=entry.pw_uid == 0,
            sudo_group=username in sudo_members,
            effective_sudo=True if entry.pw_uid == 0 else effective_sudo(username),
            sudo_nopasswd_managed=_managed_nopasswd(username),
            authorized_keys=authorized_key_count(username),
            password=password_state(username),
            totp=totp_state(username),
            effective_ssh=sshd_effective(username, address=address),
        ))
    return tuple(states)
