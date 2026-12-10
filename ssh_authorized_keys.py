"""Transactional authorized_keys helpers for ordinary system users.

This module owns only public authorized_keys material. It never reads or writes
private keys. Callers can capture a bounded snapshot, add validated public-key
lines atomically, and restore the exact previous authorized_keys state during a
higher-level rollback.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import pwd
import stat
import tempfile
from typing import Iterable

from .ssh_security import parse_authorized_key_line


MAX_AUTHORIZED_KEYS_BYTES = 2 * 1024 * 1024


class AuthorizedKeysError(RuntimeError):
    pass


@dataclass(frozen=True)
class AuthorizedKeysSnapshot:
    username: str
    ssh_dir: Path
    path: Path
    ssh_dir_existed: bool
    existed: bool
    data: bytes = b""
    mode: int = 0o600
    uid: int = -1
    gid: int = -1


def _user_paths(username: str) -> tuple[pwd.struct_passwd, Path, Path]:
    name = str(username or "").strip()
    if not name or "/" in name or "\x00" in name:
        raise AuthorizedKeysError(f"Invalid username: {username!r}")
    try:
        entry = pwd.getpwnam(name)
    except KeyError as exc:
        raise AuthorizedKeysError(f"Unknown user: {name}") from exc
    home = Path(entry.pw_dir)
    ssh_dir = home / ".ssh"
    return entry, ssh_dir, ssh_dir / "authorized_keys"


def _safe_existing_ssh_dir(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise AuthorizedKeysError(f"Cannot inspect SSH directory {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise AuthorizedKeysError(f"Unsafe SSH directory: {path}")
    return True


def _safe_read_file(path: Path) -> tuple[bool, bytes, int, int, int]:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False, b"", 0o600, -1, -1
    except OSError as exc:
        raise AuthorizedKeysError(f"Cannot inspect authorized_keys {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise AuthorizedKeysError(f"Unsafe authorized_keys path: {path}")
    if st.st_size > MAX_AUTHORIZED_KEYS_BYTES:
        raise AuthorizedKeysError(
            f"authorized_keys exceeds {MAX_AUTHORIZED_KEYS_BYTES} bytes: {path}"
        )

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise AuthorizedKeysError(f"Cannot open authorized_keys {path}: {exc}") from exc
    try:
        current = os.fstat(fd)
        if (
            current.st_ino != st.st_ino
            or current.st_dev != st.st_dev
            or not stat.S_ISREG(current.st_mode)
        ):
            raise AuthorizedKeysError(f"authorized_keys changed while opening: {path}")
        data = bytearray()
        while len(data) <= MAX_AUTHORIZED_KEYS_BYTES:
            chunk = os.read(fd, min(65536, MAX_AUTHORIZED_KEYS_BYTES + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_AUTHORIZED_KEYS_BYTES:
            raise AuthorizedKeysError(
                f"authorized_keys exceeds {MAX_AUTHORIZED_KEYS_BYTES} bytes: {path}"
            )
        return (
            True,
            bytes(data),
            stat.S_IMODE(current.st_mode),
            current.st_uid,
            current.st_gid,
        )
    finally:
        os.close(fd)


def snapshot_authorized_keys(username: str) -> AuthorizedKeysSnapshot:
    entry, ssh_dir, path = _user_paths(username)
    ssh_dir_existed = _safe_existing_ssh_dir(ssh_dir)
    existed, data, mode, uid, gid = _safe_read_file(path)
    return AuthorizedKeysSnapshot(
        username=entry.pw_name,
        ssh_dir=ssh_dir,
        path=path,
        ssh_dir_existed=ssh_dir_existed,
        existed=existed,
        data=data,
        mode=mode,
        uid=uid,
        gid=gid,
    )


def _normalize_public_lines(lines: Iterable[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in lines:
        if not isinstance(raw, str):
            raise AuthorizedKeysError("Public key entries must be strings.")
        value = raw.strip()
        if not value:
            raise AuthorizedKeysError("Public key entry must not be empty.")
        if "\n" in value or "\r" in value or "\x00" in value:
            raise AuthorizedKeysError("Public key entry must contain exactly one line.")
        parsed = parse_authorized_key_line(value)
        if parsed is None or not parsed.valid:
            raise AuthorizedKeysError("Invalid authorized_keys public-key entry.")
        canonical = parsed.line
        if canonical not in seen:
            normalized.append(canonical)
            seen.add(canonical)
    return tuple(normalized)


def _ensure_ssh_dir(entry: pwd.struct_passwd, ssh_dir: Path) -> None:
    if _safe_existing_ssh_dir(ssh_dir):
        return
    try:
        ssh_dir.mkdir(mode=0o700)
        os.chown(ssh_dir, entry.pw_uid, entry.pw_gid)
        os.chmod(ssh_dir, 0o700)
    except OSError as exc:
        raise AuthorizedKeysError(f"Cannot create SSH directory {ssh_dir}: {exc}") from exc


def _atomic_write(
    path: Path,
    data: bytes,
    *,
    uid: int,
    gid: int,
    mode: int = 0o600,
) -> None:
    parent = path.parent
    if not _safe_existing_ssh_dir(parent):
        raise AuthorizedKeysError(f"SSH directory disappeared: {parent}")

    temp_name = ""
    fd = -1
    try:
        fd, temp_name = tempfile.mkstemp(prefix=".authorized_keys.", dir=parent)
        os.fchmod(fd, mode)
        os.fchown(fd, uid, gid)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise AuthorizedKeysError("Short write to temporary authorized_keys file.")
            view = view[written:]
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(temp_name, path)
        temp_name = ""
        dir_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError as exc:
        raise AuthorizedKeysError(f"Cannot write authorized_keys {path}: {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def ensure_authorized_keys(
    username: str,
    public_lines: Iterable[str],
) -> tuple[str, ...]:
    """Add validated public-key lines without removing any existing entry.

    Existing comments, blank lines, options and externally-managed keys are
    preserved byte-for-byte apart from the necessary final newline before
    appended entries.
    """
    wanted = _normalize_public_lines(public_lines)
    if not wanted:
        return ()

    entry, ssh_dir, path = _user_paths(username)
    _ensure_ssh_dir(entry, ssh_dir)
    existed, raw, current_mode, current_uid, current_gid = _safe_read_file(path)

    try:
        existing_lines = raw.decode("utf-8", "strict").splitlines()
    except UnicodeDecodeError as exc:
        raise AuthorizedKeysError(
            f"authorized_keys is not valid UTF-8: {path}"
        ) from exc
    existing_keys = {
        parsed.line
        for parsed in (
            parse_authorized_key_line(line)
            for line in existing_lines
        )
        if parsed is not None and parsed.valid
    }
    missing = tuple(line for line in wanted if line not in existing_keys)
    if not missing:
        return ()

    data = raw
    if data and not data.endswith(b"\n"):
        data += b"\n"
    data += ("\n".join(missing) + "\n").encode("utf-8")
    if len(data) > MAX_AUTHORIZED_KEYS_BYTES:
        raise AuthorizedKeysError(
            f"Resulting authorized_keys exceeds {MAX_AUTHORIZED_KEYS_BYTES} bytes."
        )

    uid = current_uid if existed else entry.pw_uid
    gid = current_gid if existed else entry.pw_gid
    mode = current_mode if existed else 0o600
    # authorized_keys must never become broader than 0600 through this helper.
    mode &= 0o600
    if mode == 0:
        mode = 0o600
    _atomic_write(path, data, uid=uid, gid=gid, mode=mode)
    return missing


def restore_authorized_keys(snapshot: AuthorizedKeysSnapshot) -> None:
    """Restore the exact snapshotted authorized_keys state."""
    entry, ssh_dir, path = _user_paths(snapshot.username)
    if ssh_dir != snapshot.ssh_dir or path != snapshot.path:
        raise AuthorizedKeysError(
            "User home/authorized_keys path changed since the snapshot."
        )

    if snapshot.existed:
        _ensure_ssh_dir(entry, ssh_dir)
        uid = snapshot.uid if snapshot.uid >= 0 else entry.pw_uid
        gid = snapshot.gid if snapshot.gid >= 0 else entry.pw_gid
        _atomic_write(
            path,
            snapshot.data,
            uid=uid,
            gid=gid,
            mode=snapshot.mode & 0o777,
        )
        return

    try:
        st = path.lstat()
    except FileNotFoundError:
        st = None
    except OSError as exc:
        raise AuthorizedKeysError(f"Cannot inspect rollback target {path}: {exc}") from exc
    if st is not None:
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise AuthorizedKeysError(f"Unsafe rollback target: {path}")
        try:
            path.unlink()
        except OSError as exc:
            raise AuthorizedKeysError(f"Cannot remove rollback target {path}: {exc}") from exc

    if not snapshot.ssh_dir_existed:
        try:
            if ssh_dir.is_dir() and not ssh_dir.is_symlink() and not any(ssh_dir.iterdir()):
                ssh_dir.rmdir()
        except OSError:
            # Leaving an empty .ssh directory is safer than failing rollback
            # after authorized_keys itself was restored to non-existence.
            pass
