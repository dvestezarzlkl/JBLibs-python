from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


_SAFE_LABEL_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class DirectoryBackupResult:
    """Result of a successful directory archive operation."""

    path: str
    size_bytes: int


@dataclass(frozen=True)
class BackupStats:
    """Aggregate count and size of backup archives."""

    count: int = 0
    size_bytes: int = 0


def _safe_archive_label(value: str) -> str:
    label = _SAFE_LABEL_RE.sub("_", str(value or "").strip()).strip("._-")
    return label or "backup"


def _prepare_directory(
    path: Path,
    *,
    mode: int,
    owner_uid: int | None,
    owner_gid: int | None,
) -> None:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(mode)
    if owner_uid is not None or owner_gid is not None:
        os.chown(
            path,
            -1 if owner_uid is None else owner_uid,
            -1 if owner_gid is None else owner_gid,
        )


def _unique_archive_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate

    stem = candidate.stem
    suffix = candidate.suffix
    index = 1
    while True:
        candidate = directory / f"{stem}_{index:02d}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def list_directory_backups(directory: str | os.PathLike[str]) -> list[Path]:
    """Published regular archives, newest first. Never follow links or list staging files."""
    root = Path(directory)
    if not root.is_dir() or root.is_symlink():
        return []
    entries: list[tuple[int, Path]] = []
    for path in root.glob("*.7z"):
        if path.name.startswith(".") or path.is_symlink():
            continue
        try:
            if path.is_file():
                entries.append((path.stat().st_mtime_ns, path))
        except FileNotFoundError:
            continue
    return [path for _, path in sorted(entries, reverse=True)]


def _password_input(password: str | None) -> bytes:
    if password is None:
        return b""
    if not password or any(ch in password for ch in "\r\n\x00") or len(password.encode()) > 256:
        raise ValueError("Invalid archive password.")
    return (password + "\n").encode()


def _read_archive(
    archive: Path, command: list[str], password: str | None, *members: str
) -> bytes:
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("Expected a regular archive.")
    proc = subprocess.run(
        ["7z", *command, "-t7z", "-bsp0", "--", str(archive.absolute()), *members],
        input=_password_input(password), capture_output=True,
        timeout=180 if password is not None else None, check=False,
    )
    if proc.returncode:
        # Never pass file contents, member names or password prompts to a log.
        raise RuntimeError(f"7z verification failed ({proc.returncode}).")
    return proc.stdout


def verify_archive(archive: str | os.PathLike[str], *, password: str | None = None) -> None:
    """Check all streams with 7z, disabling interactive password prompts."""
    _read_archive(Path(archive), ["t", "-bso0"], password)


def read_encrypted_member(
    archive: str | os.PathLike[str], member: str, *, password: str, max_bytes: int
) -> bytes:
    """Read one encrypted file from a single-payload 7z. No archive paths touch disk."""
    if not password or max_bytes <= 0 or not re.fullmatch(r"[a-zA-Z0-9._/-]+", member):
        raise ValueError("Invalid archive request.")
    if any(part in ("", ".", "..") for part in member.split("/")):
        raise ValueError("Invalid member.")
    path = Path(archive)
    listing = _read_archive(path, ["l", "-ba", "-slt"], password).decode("utf-8")
    files: list[dict[str, str]] = []
    for block in listing.replace("\r\n", "\n").strip().split("\n\n"):
        record = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        if record and record.get("Attributes", "")[:1] != "D":
            files.append(record)
    if len(files) != 1 or files[0].get("Path") != member or files[0].get("Encrypted") != "+":
        raise ValueError("Unexpected archive layout or encryption.")
    size = int(files[0].get("Size", "-1"))
    if not 0 <= size <= max_bytes:
        raise ValueError("Archive payload outside allowed size.")
    data = _read_archive(path, ["x", "-so", "-bso0", "-spd"], password, member)
    if len(data) != size:
        raise ValueError("Incomplete archive payload.")
    return data


def create_directory_backup(
    source_dir: str | os.PathLike[str],
    destination_dir: str | os.PathLike[str],
    *,
    archive_label: str | None = None,
    timestamp: datetime | None = None,
    directory_mode: int = 0o700,
    archive_mode: int = 0o600,
    owner_uid: int | None = None,
    owner_gid: int | None = None,
    password: str | None = None,
) -> DirectoryBackupResult:
    """Create a timestamped 7z archive containing the complete source directory.

    The source directory itself is stored as the top-level archive entry.  The
    archive is first written under a hidden temporary name and is atomically
    renamed only after 7z succeeds, so callers never mistake a partial file for
    a valid backup.

    Args:
        source_dir: Directory to archive.
        destination_dir: Directory where the archive is written.
        archive_label: Optional safe label used in the filename.  Defaults to
            the source directory name.
        timestamp: Optional timestamp, mainly useful for deterministic tests.
        directory_mode: Permissions enforced on the destination directory.
        archive_mode: Permissions enforced on the completed archive.
        owner_uid: Optional UID applied to destination/archive.
        owner_gid: Optional GID applied to destination/archive.
        password: Encrypt headers and data. Passed on stdin only. Test before publication.

    Returns:
        DirectoryBackupResult with the final archive path and size.

    Raises:
        RuntimeError: if 7z is unavailable or archive creation fails.
        ValueError: if source/destination paths are unsafe for this operation.
    """
    source = Path(source_dir).expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"Backup source is not a directory: {source}")

    destination = Path(destination_dir).expanduser().resolve()
    if destination == source or destination.is_relative_to(source):
        raise ValueError(
            f"Backup destination must not be inside the source directory: {destination}"
        )

    seven_zip = shutil.which("7z")
    if not seven_zip:
        raise RuntimeError("The '7z' command is required to create directory backups.")

    _prepare_directory(
        destination,
        mode=directory_mode,
        owner_uid=owner_uid,
        owner_gid=owner_gid,
    )

    ts = timestamp or datetime.now()
    label = _safe_archive_label(archive_label or source.name)
    filename = ts.strftime(f"%Y-%m-%d_%H%M%S_{label}_backup.7z")
    final_path = _unique_archive_path(destination, filename)
    temp_path = destination / f".{final_path.stem}.{secrets.token_hex(12)}.partial.7z"

    try:
        options = ["-mhe=on", "-p"] if password is not None else []
        proc = subprocess.run(
            [seven_zip, "a", "-t7z", str(temp_path), *options, source.name],
            input=_password_input(password),
            cwd=str(source.parent),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=180 if password is not None else None,
            check=False,
        )
        if proc.returncode != 0:
            detail = "" if password is not None else (proc.stderr or proc.stdout or b"").decode(errors="replace").strip()
            raise RuntimeError(
                f"7z backup failed with return code {proc.returncode}"
                + (f": {detail}" if detail else "")
            )
        if not temp_path.is_file():
            raise RuntimeError("7z reported success but did not create the archive file.")

        temp_path.chmod(archive_mode)
        if password is not None:
            verify_archive(temp_path, password=password)
            # Refuse publication if this 7z build silently wrote a readable header.
            probe = subprocess.run(
                [seven_zip, "l", "-t7z", "-bso0", "--", str(temp_path)],
                input=b"", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False,
            )
            if probe.returncode == 0:
                raise RuntimeError("Archive header was not encrypted.")
        if owner_uid is not None or owner_gid is not None:
            os.chown(
                temp_path,
                -1 if owner_uid is None else owner_uid,
                -1 if owner_gid is None else owner_gid,
            )
        os.replace(temp_path, final_path)
        final_path.chmod(archive_mode)
        if owner_uid is not None or owner_gid is not None:
            os.chown(
                final_path,
                -1 if owner_uid is None else owner_uid,
                -1 if owner_gid is None else owner_gid,
            )
        return DirectoryBackupResult(
            path=str(final_path),
            size_bytes=final_path.stat().st_size,
        )
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def get_backup_stats(
    backup_dir: str | os.PathLike[str],
    *,
    recursive: bool = True,
    suffix: str = ".7z",
) -> BackupStats:
    """Return archive count and total size below ``backup_dir``.

    Missing or unreadable backup roots are treated as an empty set. Individual
    files that disappear during the scan are skipped.
    """
    root = Path(backup_dir).expanduser()
    if not root.is_dir():
        return BackupStats()

    pattern = f"*{suffix}"
    files = root.rglob(pattern) if recursive else root.glob(pattern)
    count = 0
    size_bytes = 0
    try:
        for path in files:
            try:
                if not path.is_file():
                    continue
                size_bytes += path.stat().st_size
                count += 1
            except OSError:
                continue
    except OSError:
        return BackupStats(count=count, size_bytes=size_bytes)
    return BackupStats(count=count, size_bytes=size_bytes)
