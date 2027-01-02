from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import secrets
import stat
from typing import Iterator


MAX_MANAGED_FILE_BYTES = 8 * 1024 * 1024


class ManagedFsError(RuntimeError):
    """Managed filesystem mutation failed safely."""


@dataclass(frozen=True)
class ManagedPathSnapshot:
    path: Path
    kind: str
    mode: int | None = None
    uid: int | None = None
    gid: int | None = None
    data: bytes = b""
    sha256: str = ""
    size: int = 0


@dataclass(frozen=True)
class ManagedPathInfo:
    """No-follow metadata without reading file content; not a rollback snapshot."""

    path: Path
    kind: str
    mode: int | None = None
    uid: int | None = None
    gid: int | None = None
    size: int = 0
    device: int = 0
    inode: int = 0


def inspect_managed_path(path: str | os.PathLike[str]) -> ManagedPathInfo:
    """Inspect a regular file/directory safely, including logs larger than snapshot limits."""
    target = _managed_path(path)
    with _open_parent(target) as (parent_fd, name):
        info = _leaf_stat(parent_fd, name)
        if info is None:
            return ManagedPathInfo(target, "missing")
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ManagedFsError("managed path must be missing, a regular file, or a directory")
        return ManagedPathInfo(target, "directory" if stat.S_ISDIR(info.st_mode) else "file",
                               stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid,
                               info.st_size, info.st_dev, info.st_ino)


def _managed_path(path: str | os.PathLike[str]) -> Path:
    raw = os.fspath(path)
    if not isinstance(raw, str):
        raise TypeError("managed path must be text")
    if not raw or "\x00" in raw:
        raise ManagedFsError("managed path must be a non-empty filesystem path")
    value = Path(raw)
    if not value.is_absolute():
        raise ManagedFsError("managed path must be absolute")
    if value == Path("/"):
        raise ManagedFsError("refusing to manage filesystem root")
    if any(part in {".", ".."} for part in value.parts):
        raise ManagedFsError("managed path must not contain dot traversal")
    return value


def _validated_mode(mode: int | None) -> int | None:
    if mode is None:
        return None
    if isinstance(mode, bool) or not isinstance(mode, int):
        raise TypeError("mode must be an integer or None")
    if mode < 0 or mode > 0o777:
        raise ManagedFsError("mode must contain only rwx permission bits")
    return mode


def _validated_id(value: int | None, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer or None")
    if value < 0:
        raise ManagedFsError(f"{label} must not be negative")
    return value


@contextmanager
def _open_parent(path: Path) -> Iterator[tuple[int, str]]:
    parts = path.parts
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = -1
    try:
        fd = os.open("/", flags)
        for part in parts[1:-1]:
            try:
                next_fd = os.open(part, flags, dir_fd=fd)
            except OSError as exc:
                raise ManagedFsError(
                    f"unsafe or missing managed parent component {part!r}: "
                    f"{type(exc).__name__}"
                ) from exc
            os.close(fd)
            fd = next_fd
        yield fd, parts[-1]
    finally:
        if fd >= 0:
            os.close(fd)


def _leaf_stat(parent_fd: int, name: str):
    try:
        return os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ManagedFsError(
            f"cannot inspect managed path leaf: {type(exc).__name__}"
        ) from exc


def _read_regular(
    parent_fd: int,
    name: str,
    expected_stat,
    *,
    max_file_bytes: int,
) -> tuple[bytes, os.stat_result]:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = -1
    try:
        fd = os.open(name, flags, dir_fd=parent_fd)
        current = os.fstat(fd)
        if not stat.S_ISREG(current.st_mode):
            raise ManagedFsError("managed file changed type during snapshot")
        if (
            current.st_dev != expected_stat.st_dev
            or current.st_ino != expected_stat.st_ino
        ):
            raise ManagedFsError("managed file changed during snapshot")
        if current.st_size > max_file_bytes:
            raise ManagedFsError(
                f"managed file exceeds rollback limit {max_file_bytes} bytes"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_file_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_file_bytes:
                raise ManagedFsError(
                    f"managed file exceeds rollback limit {max_file_bytes} bytes"
                )
        return b"".join(chunks), current
    except OSError as exc:
        raise ManagedFsError(
            f"cannot read managed file safely: {type(exc).__name__}"
        ) from exc
    finally:
        if fd >= 0:
            os.close(fd)


def snapshot_managed_path(
    path: str | os.PathLike[str],
    *,
    max_file_bytes: int = MAX_MANAGED_FILE_BYTES,
) -> ManagedPathSnapshot:
    target = _managed_path(path)
    if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int):
        raise TypeError("max_file_bytes must be an integer")
    if max_file_bytes <= 0:
        raise ManagedFsError("max_file_bytes must be positive")

    with _open_parent(target) as (parent_fd, name):
        info = _leaf_stat(parent_fd, name)
        if info is None:
            return ManagedPathSnapshot(path=target, kind="missing")
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISLNK(info.st_mode):
            raise ManagedFsError("managed path leaf must not be a symlink")
        if stat.S_ISDIR(info.st_mode):
            return ManagedPathSnapshot(
                path=target,
                kind="directory",
                mode=mode,
                uid=info.st_uid,
                gid=info.st_gid,
            )
        if not stat.S_ISREG(info.st_mode):
            raise ManagedFsError("managed path must be missing, a file, or a directory")
        data, current = _read_regular(
            parent_fd,
            name,
            info,
            max_file_bytes=max_file_bytes,
        )
        return ManagedPathSnapshot(
            path=target,
            kind="file",
            mode=stat.S_IMODE(current.st_mode),
            uid=current.st_uid,
            gid=current.st_gid,
            data=data,
            sha256=hashlib.sha256(data).hexdigest(),
            size=len(data),
        )


def ensure_managed_directory(
    path: str | os.PathLike[str],
    *,
    mode: int | None = None,
    uid: int | None = None,
    gid: int | None = None,
) -> bool:
    target = _managed_path(path)
    mode = _validated_mode(mode)
    uid = _validated_id(uid, "uid")
    gid = _validated_id(gid, "gid")

    with _open_parent(target) as (parent_fd, name):
        before = _leaf_stat(parent_fd, name)
        created = before is None
        if before is not None:
            if stat.S_ISLNK(before.st_mode) or not stat.S_ISDIR(before.st_mode):
                raise ManagedFsError(
                    "managed directory target already exists with another type"
                )
        else:
            try:
                os.mkdir(name, mode if mode is not None else 0o755, dir_fd=parent_fd)
            except OSError as exc:
                raise ManagedFsError(
                    f"cannot create managed directory: {type(exc).__name__}"
                ) from exc

        flags = (
            os.O_RDONLY
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        dir_fd = -1
        try:
            dir_fd = os.open(name, flags, dir_fd=parent_fd)
            current = os.fstat(dir_fd)
            changed = created
            if uid is not None or gid is not None:
                wanted_uid = current.st_uid if uid is None else uid
                wanted_gid = current.st_gid if gid is None else gid
                if current.st_uid != wanted_uid or current.st_gid != wanted_gid:
                    os.fchown(dir_fd, wanted_uid, wanted_gid)
                    changed = True
                    current = os.fstat(dir_fd)
            if mode is not None and stat.S_IMODE(current.st_mode) != mode:
                os.fchmod(dir_fd, mode)
                changed = True
            os.fsync(dir_fd)
            os.fsync(parent_fd)
            return changed
        except OSError as exc:
            raise ManagedFsError(
                f"cannot finalize managed directory: {type(exc).__name__}"
            ) from exc
        finally:
            if dir_fd >= 0:
                os.close(dir_fd)


def ensure_managed_file(
    path: str | os.PathLike[str],
    data: bytes,
    *,
    mode: int | None = None,
    uid: int | None = None,
    gid: int | None = None,
    max_file_bytes: int = MAX_MANAGED_FILE_BYTES,
) -> bool:
    target = _managed_path(path)
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("managed file data must be bytes-like")
    payload = bytes(data)
    if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int):
        raise TypeError("max_file_bytes must be an integer")
    if max_file_bytes <= 0:
        raise ManagedFsError("max_file_bytes must be positive")
    if len(payload) > max_file_bytes:
        raise ManagedFsError(
            f"managed file payload exceeds {max_file_bytes} bytes"
        )
    mode = _validated_mode(mode)
    uid = _validated_id(uid, "uid")
    gid = _validated_id(gid, "gid")

    with _open_parent(target) as (parent_fd, name):
        before = _leaf_stat(parent_fd, name)
        if before is not None and (
            stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode)
        ):
            raise ManagedFsError(
                "managed file target already exists with another type"
            )

        current_mode = (
            stat.S_IMODE(before.st_mode) if before is not None else 0o600
        )
        current_uid = before.st_uid if before is not None else None
        current_gid = before.st_gid if before is not None else None
        final_mode = current_mode if mode is None else mode
        final_uid = current_uid if uid is None else uid
        final_gid = current_gid if gid is None else gid

        if before is not None:
            current = snapshot_managed_path(
                target,
                max_file_bytes=max_file_bytes,
            )
            if (
                current.kind == "file"
                and current.data == payload
                and current.mode == final_mode
                and (final_uid is None or current.uid == final_uid)
                and (final_gid is None or current.gid == final_gid)
            ):
                return False

        temp_name = ""
        temp_fd = -1
        try:
            for _ in range(32):
                temp_name = f".{name}.jbmanaged.{secrets.token_hex(8)}"
                try:
                    temp_fd = os.open(
                        temp_name,
                        os.O_WRONLY
                        | os.O_CREAT
                        | os.O_EXCL
                        | getattr(os, "O_CLOEXEC", 0)
                        | getattr(os, "O_NOFOLLOW", 0),
                        0o600,
                        dir_fd=parent_fd,
                    )
                    break
                except FileExistsError:
                    temp_name = ""
                    continue
            if temp_fd < 0 or not temp_name:
                raise ManagedFsError("cannot allocate managed file staging path")

            view = memoryview(payload)
            while view:
                written = os.write(temp_fd, view)
                if written <= 0:
                    raise ManagedFsError("short write while staging managed file")
                view = view[written:]

            if final_uid is not None or final_gid is not None:
                staged = os.fstat(temp_fd)
                os.fchown(
                    temp_fd,
                    staged.st_uid if final_uid is None else final_uid,
                    staged.st_gid if final_gid is None else final_gid,
                )
            os.fchmod(temp_fd, final_mode)
            os.fsync(temp_fd)
            os.close(temp_fd)
            temp_fd = -1
            os.replace(
                temp_name,
                name,
                src_dir_fd=parent_fd,
                dst_dir_fd=parent_fd,
            )
            temp_name = ""
            os.fsync(parent_fd)
            return True
        except OSError as exc:
            raise ManagedFsError(
                f"cannot atomically write managed file: {type(exc).__name__}"
            ) from exc
        finally:
            if temp_fd >= 0:
                os.close(temp_fd)
            if temp_name:
                try:
                    os.unlink(temp_name, dir_fd=parent_fd)
                except OSError:
                    pass


def restore_managed_path(snapshot: ManagedPathSnapshot) -> None:
    if not isinstance(snapshot, ManagedPathSnapshot):
        raise TypeError("snapshot must be ManagedPathSnapshot")

    if snapshot.kind == "file":
        ensure_managed_file(
            snapshot.path,
            snapshot.data,
            mode=snapshot.mode,
            uid=snapshot.uid,
            gid=snapshot.gid,
            max_file_bytes=max(MAX_MANAGED_FILE_BYTES, snapshot.size),
        )
        return

    if snapshot.kind == "directory":
        ensure_managed_directory(
            snapshot.path,
            mode=snapshot.mode,
            uid=snapshot.uid,
            gid=snapshot.gid,
        )
        return

    if snapshot.kind != "missing":
        raise ManagedFsError(f"unsupported snapshot kind: {snapshot.kind!r}")

    target = _managed_path(snapshot.path)
    with _open_parent(target) as (parent_fd, name):
        current = _leaf_stat(parent_fd, name)
        if current is None:
            return
        if stat.S_ISLNK(current.st_mode):
            raise ManagedFsError("refusing to remove symlink during rollback")
        try:
            if stat.S_ISREG(current.st_mode):
                os.unlink(name, dir_fd=parent_fd)
            elif stat.S_ISDIR(current.st_mode):
                os.rmdir(name, dir_fd=parent_fd)
            else:
                raise ManagedFsError(
                    "rollback target has unsupported filesystem type"
                )
            os.fsync(parent_fd)
        except OSError as exc:
            raise ManagedFsError(
                f"cannot restore missing managed path: {type(exc).__name__}"
            ) from exc
