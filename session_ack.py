"""Reusable fresh-SSH acknowledgement for guarded system mutations.

The state file stores only a token hash and session metadata. It is designed to
be paired with an independently armed rollback so a lost management connection
fails closed.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from ipaddress import ip_address
import hmac
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import tempfile
import time
from typing import Iterable, Mapping


_TOKEN_RE = re.compile(r"^[A-F0-9]{8}$")
_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*[$]?$")
_MIN_FINALIZE_SECONDS = 5.0
_MAX_TTL_SECONDS = 600.0


class SessionAckError(RuntimeError):
    """Unsafe or invalid acknowledgement state/attempt."""


@dataclass(frozen=True)
class SessionInfo:
    ssh_connection: str = ""
    ssh_tty: str = ""


@dataclass(frozen=True)
class AckResult:
    already_acknowledged: bool
    remaining_seconds: int
    authenticated_user: str = ""


def _session_info_from_mapping(source: Mapping[str, str]) -> SessionInfo:
    return SessionInfo(
        ssh_connection=str(source.get("SSH_CONNECTION", "")).strip(),
        ssh_tty=str(source.get("SSH_TTY", "")).strip(),
    )


def _read_proc_parent_pid(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(
            encoding="utf-8",
            errors="replace",
        ).splitlines():
            if line.startswith("PPid:"):
                return int(line.split(":", 1)[1].strip())
    except (OSError, ValueError):
        return 0
    return 0


def _read_proc_name(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(
            encoding="utf-8",
            errors="replace",
        ).strip()
    except OSError:
        return ""


def _read_proc_environ(pid: int) -> dict[str, str]:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}

    result: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if not item or b"=" not in item:
            continue
        key_raw, value_raw = item.split(b"=", 1)
        try:
            key = key_raw.decode("utf-8")
            value = value_raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        result[key] = value
    return result


def _recover_ssh_session_from_proc(
    *,
    start_pid: int | None = None,
    max_depth: int = 32,
) -> SessionInfo:
    """Recover SSH metadata lost across sudo from the real process ancestry.

    The first ancestor carrying SSH_CONNECTION is only accepted after the same
    process chain reaches an actual sshd/sshd-session ancestor.  This keeps the
    fallback tied to a real SSH transport instead of trusting an arbitrary
    locally injected environment variable.
    """
    pid = os.getpid() if start_pid is None else int(start_pid)
    candidate = SessionInfo()
    saw_sshd = False
    seen: set[int] = set()

    for _ in range(max_depth):
        if pid <= 1 or pid in seen:
            break
        seen.add(pid)

        name = _read_proc_name(pid)
        if name == "sshd" or name.startswith("sshd-session"):
            saw_sshd = True

        info = _session_info_from_mapping(_read_proc_environ(pid))
        if not candidate.ssh_connection and info.ssh_connection:
            candidate = info

        if saw_sshd and candidate.ssh_connection:
            return candidate

        pid = _read_proc_parent_pid(pid)

    return SessionInfo()


def current_session_info(
    env: Mapping[str, str] | None = None,
) -> SessionInfo:
    source = os.environ if env is None else env
    direct = _session_info_from_mapping(source)
    if direct.ssh_connection or env is not None:
        return direct
    return _recover_ssh_session_from_proc()


def current_authenticated_user(
    env: Mapping[str, str] | None = None,
    *,
    euid: int | None = None,
) -> str:
    """Return the SSH login identity after a possible sudo escalation.

    SUDO_USER is controlled by sudo and lets a root-only headless
    acknowledgement command prove which non-root account opened the SSH
    transport. Direct root sessions fall back to the effective UID owner.
    """
    source = os.environ if env is None else env
    sudo_user = str(source.get("SUDO_USER", "")).strip()
    if sudo_user:
        return sudo_user
    uid = os.geteuid() if euid is None else int(euid)
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return ""


def ssh_ack_remote_command(username: str, remote_args: tuple[str, ...]) -> str:
    """Render a root-only ACK command for display, never execute it."""
    if not remote_args or any(
        not re.fullmatch(r"[A-Za-z0-9_./=:+-]+", arg) for arg in remote_args
    ) or remote_args[0].startswith("-"):
        raise SessionAckError("Unsafe SSH acknowledgement command.")
    return " ".join((() if username == "root" else ("sudo",)) + remote_args)


def normalize_ssh_ack_identity_file(value: str | None) -> str | None:
    """Validate an optional client path without accessing it on the server."""
    if value is None:
        return None
    if not isinstance(value, str) or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", value):
        raise SessionAckError("Invalid SSH identity file path.")
    stripped = value.strip()
    if not stripped:
        return None
    path = stripped[1:-1] if stripped.startswith('"') and stripped.endswith('"') else value
    if not path.strip() or '"' in path:
        raise SessionAckError("Invalid SSH identity file path.")
    return path


def build_ssh_ack_commands(
    username: str,
    remote_args: tuple[str, ...],
    *,
    ports: Iterable[int] | None = None,
    interfaces: Iterable[object] | None = None,
    auth_variants: tuple[tuple[str, tuple[str, ...]], ...] = (("SSH", ()),),
    session: SessionInfo | None = None,
    identity_file: str | None = None,
) -> tuple[tuple[str, str], ...]:
    """Build advisory, copy/paste SSH one-liners for a new transport.

    Preserve the caller's authentication variants, use every usable IPv4/IPv6
    interface address, and prefer the known current server endpoint.  Never
    execute SSH or change ACK authorization.  Missing discovery leaves the
    caller's standalone remote command available as a fallback.

    An optional client identity_file adds -i and IdentitiesOnly=yes to the
    variants that can use a key. The path is rendered as a PowerShell literal.
    """
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", username):
        return ()
    remote = ssh_ack_remote_command(username, remote_args)
    identity_path = normalize_ssh_ack_identity_file(identity_file)
    identity_options: tuple[str, ...] = ()
    if identity_path is not None:
        escaped = re.sub(r"['\u2018-\u201b]", lambda quote: quote.group(0) * 2, identity_path)
        identity_options = ("-o", "IdentitiesOnly=yes", "-i", f"'{escaped}'")
    if ports is None:
        from .ssh_security import get_ssh_ports
        try:
            ports = get_ssh_ports()
        except Exception:
            ports = ()
    if interfaces is None:
        from .helper import getInterfaces
        try:
            interfaces = getInterfaces()
        except Exception:
            interfaces = ()
    valid_ports = tuple(dict.fromkeys(
        port for port in ports if type(port) is int and 1 <= port <= 65535
    ))
    addresses: dict[str, str] = {}

    def add_address(raw: str, label: str) -> str | None:
        if "%" in raw:
            return None  # Remote link-local zone identifiers are client-specific.
        try:
            address = ip_address(raw)
        except ValueError:
            return None
        if (
            address.is_loopback or address.is_unspecified
            or address.is_link_local or address.is_multicast
        ):
            return None
        value = str(address)
        addresses.setdefault(value, label)
        return value

    for interface in interfaces:
        name = str(getattr(interface, "name", "") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:@-]+", name):
            continue
        for family in ("ipv4", "ipv6"):
            values = getattr(interface, family + "_addresses", ()) or (
                getattr(interface, family, ""),
            )
            for raw in values:
                add_address(str(raw or "").strip(), name)

    endpoints: dict[tuple[str, int], str] = {}
    if session is not None:
        fields = session.ssh_connection.split()
        if len(fields) == 4:
            try:
                port = int(fields[3])
            except ValueError:
                port = 0
            if 1 <= port <= 65535 and (not valid_ports or port in valid_ports):
                address = add_address(fields[2], "SSH")
                if address:
                    endpoints[(address, port)] = addresses[address]
    for address, label in addresses.items():
        for port in valid_ports:
            endpoints.setdefault((address, port), label)

    rows: list[tuple[str, str]] = []
    for (address, port), label in endpoints.items():
        for variant, options in auth_variants:
            # Only the existing authentication-selection options are supported.
            if len(options) % 2 or any(
                flag != "-o" or value not in {
                    "PubkeyAuthentication=no",
                    "PreferredAuthentications=keyboard-interactive",
                    "PreferredAuthentications=publickey",
                }
                for flag, value in zip(options[::2], options[1::2])
            ):
                continue
            row_label = label
            if len(valid_ports) > 1:
                row_label += f":{port}"
            if len(auth_variants) > 1:
                row_label += f" / {variant}"
            key_options = () if "PubkeyAuthentication=no" in options else identity_options
            parts = [
                "ssh", "-t", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                *options, *key_options, "-p", str(port), f"{username}@{address}", f'"{remote}"',
            ]
            rows.append((row_label, " ".join(parts)))
    return tuple(rows)


def _normalize_token(token: str) -> str:
    value = str(token).strip().upper()
    if not _TOKEN_RE.fullmatch(value):
        raise SessionAckError("Invalid acknowledgement token.")
    return value


def _token_digest(token: str) -> str:
    return sha256(_normalize_token(token).encode("ascii")).hexdigest()


def _normalize_expected_user(username: str | None) -> str:
    value = "" if username is None else str(username).strip()
    if value and not _USER_RE.fullmatch(value):
        raise SessionAckError("Invalid expected SSH user.")
    return value


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise SessionAckError(
            f"Acknowledgement directory is unsafe: {path.parent}"
        )
    os.chmod(path.parent, 0o700)


def _read_pending(path: Path) -> dict:
    if not path.exists():
        raise SessionAckError("No acknowledgement is pending.")
    if path.is_symlink() or not path.is_file():
        raise SessionAckError("Acknowledgement state is unsafe.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SessionAckError("Acknowledgement state cannot be read.") from exc
    if not isinstance(data, dict) or data.get("version") not in {1, 2}:
        raise SessionAckError("Unsupported acknowledgement state.")
    return data


def _write_pending(path: Path, data: dict) -> None:
    _ensure_parent(path)
    if path.exists() and path.is_symlink():
        raise SessionAckError("Acknowledgement state is unsafe.")
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".",
        suffix=".tmp",
        dir=path.parent,
    )
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    finally:
        if tmp.exists():
            tmp.unlink()


def create_pending_ack(
    path: Path,
    *,
    expires_at: float,
    rollback_unit: str,
    expected_user: str | None = None,
    purpose: str = "protected-apply",
    env: Mapping[str, str] | None = None,
    now: float | None = None,
) -> str:
    created = time.time() if now is None else float(now)
    deadline = float(expires_at)
    ttl = deadline - created
    if ttl <= _MIN_FINALIZE_SECONDS or ttl > _MAX_TTL_SECONDS:
        raise SessionAckError(
            "Acknowledgement deadline is outside the safe window."
        )
    if path.exists():
        existing = _read_pending(path)
        expires = float(existing.get("expires_at", 0.0))
        if expires > created:
            raise SessionAckError("Another acknowledgement is already pending.")
        try:
            path.unlink()
        except OSError as exc:
            raise SessionAckError(
                "Expired acknowledgement state cannot be removed."
            ) from exc

    expected = _normalize_expected_user(expected_user)
    purpose_value = str(purpose).strip()[:128] or "protected-apply"
    token = secrets.token_hex(4).upper()
    origin = current_session_info(env)
    _write_pending(
        path,
        {
            "version": 2,
            "created_at": created,
            "expires_at": deadline,
            "token_hash": _token_digest(token),
            "rollback_unit": str(rollback_unit),
            "purpose": purpose_value,
            "expected_user": expected,
            "origin_session": asdict(origin),
            "acknowledged": False,
            "acknowledged_at": None,
            "ack_session": None,
            "ack_user": None,
        },
    )
    return token


def acknowledge_pending(
    token: str,
    *,
    path: Path,
    env: Mapping[str, str] | None = None,
    now: float | None = None,
    require_root: bool = True,
) -> AckResult:
    euid = os.geteuid()
    if require_root and euid != 0:
        raise SessionAckError("Root privileges are required.")

    normalized = _normalize_token(token)
    data = _read_pending(path)
    expected_hash = str(data.get("token_hash", ""))
    if not expected_hash or not hmac.compare_digest(
        expected_hash,
        _token_digest(normalized),
    ):
        raise SessionAckError("Acknowledgement token does not match.")

    current_time = time.time() if now is None else float(now)
    expires = float(data.get("expires_at", 0.0))
    remaining = expires - current_time
    if remaining <= _MIN_FINALIZE_SECONDS:
        raise SessionAckError(
            "Acknowledgement token has expired or is too close to rollback."
        )

    current = current_session_info(env)
    if not current.ssh_connection:
        raise SessionAckError(
            "Run this command from the newly opened SSH session."
        )

    origin_raw = data.get("origin_session") or {}
    origin = SessionInfo(
        ssh_connection=str(origin_raw.get("ssh_connection", "")).strip(),
        ssh_tty=str(origin_raw.get("ssh_tty", "")).strip(),
    )
    if origin.ssh_connection and current.ssh_connection == origin.ssh_connection:
        raise SessionAckError(
            "This is the original SSH transport; open a new SSH connection."
        )

    expected_user = _normalize_expected_user(data.get("expected_user", ""))
    authenticated_user = current_authenticated_user(env, euid=euid)
    if expected_user and authenticated_user != expected_user:
        raise SessionAckError(
            "The fresh SSH session is authenticated as a different user."
        )

    already = bool(data.get("acknowledged"))
    if not already:
        data["acknowledged"] = True
        data["acknowledged_at"] = current_time
        data["ack_session"] = asdict(current)
        data["ack_user"] = authenticated_user or None
        _write_pending(path, data)

    return AckResult(
        already_acknowledged=already,
        remaining_seconds=max(0, int(remaining)),
        authenticated_user=authenticated_user,
    )


def is_pending_acknowledged(token: str, *, path: Path) -> bool:
    try:
        normalized = _normalize_token(token)
        data = _read_pending(path)
    except SessionAckError:
        return False

    expected = str(data.get("token_hash", ""))
    if not expected or not hmac.compare_digest(
        expected,
        _token_digest(normalized),
    ):
        return False
    return bool(data.get("acknowledged"))


def clear_pending_ack(token: str, *, path: Path) -> None:
    try:
        normalized = _normalize_token(token)
        data = _read_pending(path)
        expected = str(data.get("token_hash", ""))
        if not expected or not hmac.compare_digest(
            expected,
            _token_digest(normalized),
        ):
            return
        path.unlink()
    except (SessionAckError, OSError):
        return
