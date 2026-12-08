"""Shared capability-driven helpers for SysApps-managed sshd configuration.

This module deliberately does not own application policy. It provides:
- validated selection between active sshd_config.d drop-ins and main sshd_config,
- transactional snapshots/restore for one managed fragment,
- idempotent BEGIN/END blocks in the main config when drop-ins are inactive,
- effective sshd -T -C inspection,
- capability detection for keyboard-interactive directive spelling.

Callers remain responsible for rendering their own Match policy, reloading sshd
and validating the application-specific effective state before committing.
"""
from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
from typing import Callable


BACKEND_DROPIN = "dropin"
BACKEND_MAIN = "main"
_VALID_ID = re.compile(r"^[A-Za-z0-9._:-]+$")
_VALID_DROPIN = re.compile(r"^[A-Za-z0-9._-]+\.conf$")
_LEGACY_SFTP_MARKER_STEMS = ("SysApps SFTP user: ", "SYS_APPS SFTP ")
_MANAGED_MARKER_STEMS = ("SysApps managed SSHD: ", *_LEGACY_SFTP_MARKER_STEMS)
_KEYBOARD_DIRECTIVES = (
    "KbdInteractiveAuthentication",
    "ChallengeResponseAuthentication",
)
_KEYBOARD_EFFECTIVE_KEYS = (
    "kbdinteractiveauthentication",
    "challengeresponseauthentication",
)


class SshdConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class SshdConfigPaths:
    main: Path = Path("/etc/ssh/sshd_config")
    dropin_dir: Path = Path("/etc/ssh/sshd_config.d")


@dataclass(frozen=True)
class FileSnapshot:
    path: Path
    existed: bool
    content: bytes
    mode: int | None


@dataclass(frozen=True)
class ManagedMutation:
    backend: str
    managed_path: Path
    main_snapshot: FileSnapshot
    dropin_snapshot: FileSnapshot


Runner = Callable[..., subprocess.CompletedProcess[str]]


def _default_runner(
    args: list[str],
    *,
    check: bool = False,
    timeout: int = 20,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            text=True,
            capture_output=True,
            check=check,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SshdConfigError(f"Command failed: {args[0]}") from exc


def _sshd_binary() -> str:
    for candidate in ("/usr/sbin/sshd", "/usr/local/sbin/sshd", "sshd"):
        if candidate == "sshd" or os.path.isfile(candidate):
            return candidate
    return "sshd"


def _safe_policy_id(policy_id: str) -> str:
    value = str(policy_id or "").strip()
    if not value or not _VALID_ID.fullmatch(value):
        raise SshdConfigError(f"Unsafe managed sshd policy id: {policy_id!r}")
    return value


def _safe_dropin_name(dropin_name: str) -> str:
    value = str(dropin_name or "").strip()
    if not _VALID_DROPIN.fullmatch(value):
        raise SshdConfigError(f"Unsafe managed sshd drop-in filename: {dropin_name!r}")
    return value


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise SshdConfigError(f"Cannot read sshd config: {path}") from exc


def snapshot(path: Path) -> FileSnapshot:
    path = Path(path)
    if not path.exists():
        return FileSnapshot(path, False, b"", None)
    if path.is_symlink() or not path.is_file():
        raise SshdConfigError(f"Managed sshd path is not a regular file: {path}")
    try:
        st = path.stat()
        return FileSnapshot(path, True, path.read_bytes(), st.st_mode & 0o777)
    except OSError as exc:
        raise SshdConfigError(f"Cannot snapshot sshd path: {path}") from exc


def _write_atomic(path: Path, content: str | bytes, *, create_parent: bool = False) -> None:
    path = Path(path)
    parent = path.parent
    if create_parent:
        parent.mkdir(parents=True, mode=0o755, exist_ok=True)
    if parent.is_symlink() or not parent.is_dir():
        raise SshdConfigError(f"Unsafe sshd parent directory: {parent}")
    if path.exists() and (path.is_symlink() or not path.is_file()):
        raise SshdConfigError(f"Unsafe managed sshd path: {path}")

    data = content.encode("utf-8") if isinstance(content, str) else content
    mode = path.stat().st_mode & 0o777 if path.is_file() else 0o644
    fd, staged_name = tempfile.mkstemp(prefix=".jb-sshd-", dir=parent)
    staged: Path | None = Path(staged_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(staged, mode)
        os.replace(staged, path)
        staged = None
    finally:
        if staged is not None and staged.exists():
            staged.unlink()


def restore(snapshot_value: FileSnapshot) -> None:
    snap = snapshot_value
    if snap.existed:
        _write_atomic(snap.path, snap.content)
        if snap.mode is not None:
            os.chmod(snap.path, snap.mode)
    elif snap.path.exists():
        if snap.path.is_symlink() or not snap.path.is_file():
            raise SshdConfigError(f"Unsafe managed sshd path during restore: {snap.path}")
        snap.path.unlink()


def restore_mutation(mutation: ManagedMutation) -> None:
    restore(mutation.main_snapshot)
    restore(mutation.dropin_snapshot)


def _global_include_patterns(config_path: Path) -> tuple[str, ...]:
    patterns: list[str] = []
    for line_no, raw in enumerate(_read_text(config_path).splitlines(), start=1):
        try:
            fields = shlex.split(raw, comments=True, posix=True)
        except ValueError as exc:
            raise SshdConfigError(
                f"Cannot parse sshd_config line {line_no}: {exc}"
            ) from exc
        if not fields:
            continue
        directive = fields[0].lower()
        if directive == "match":
            break
        if directive == "include":
            patterns.extend(fields[1:])
    return tuple(patterns)


def _include_matches_dropin(
    pattern: str,
    *,
    main_path: Path,
    dropin_dir: Path,
) -> bool:
    if not os.path.isabs(pattern):
        pattern = str(main_path.parent / pattern)
    pattern_parts = os.path.normpath(pattern).split(os.sep)
    probe_parts = os.path.normpath(str(dropin_dir / "sysapps-probe.conf")).split(os.sep)
    if len(pattern_parts) != len(probe_parts):
        return False
    return all(
        fnmatch.fnmatchcase(value, expected)
        for value, expected in zip(probe_parts, pattern_parts)
    )


def validate_sshd_config(
    *,
    paths: SshdConfigPaths = SshdConfigPaths(),
    runner: Runner = _default_runner,
) -> None:
    if not paths.main.is_file():
        raise SshdConfigError(f"Main sshd config does not exist: {paths.main}")
    result = runner(
        [_sshd_binary(), "-t", "-f", str(paths.main)],
        check=False,
        timeout=20,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise SshdConfigError(
            f"sshd -t rejected configuration: {detail or result.returncode}"
        )


def detect_sshd_config_backend(
    *,
    paths: SshdConfigPaths = SshdConfigPaths(),
    runner: Runner = _default_runner,
) -> str:
    """Select backend from the live validated Include capability."""
    validate_sshd_config(paths=paths, runner=runner)
    try:
        patterns = _global_include_patterns(paths.main)
    except SshdConfigError:
        raise
    if any(
        _include_matches_dropin(
            pattern,
            main_path=paths.main,
            dropin_dir=paths.dropin_dir,
        )
        for pattern in patterns
    ):
        return BACKEND_DROPIN
    return BACKEND_MAIN


def _markers(policy_id: str) -> tuple[str, str]:
    identity = _safe_policy_id(policy_id)
    return (
        f"# BEGIN SysApps managed SSHD: {identity}",
        f"# END SysApps managed SSHD: {identity}",
    )


def legacy_sftp_markers(user: str) -> tuple[tuple[str, str], ...]:
    """All supported historical SFTP main-config marker pairs for one user."""
    name = _safe_policy_id(user)
    return tuple(
        (f"# BEGIN {stem}{name}", f"# END {stem}{name}")
        for stem in _LEGACY_SFTP_MARKER_STEMS
    )


def _managed_marker(raw: str) -> tuple[str, str] | None:
    line = raw.strip()
    for kind in ("BEGIN", "END"):
        prefix = f"# {kind} "
        if line.startswith(prefix):
            identity = line[len(prefix):]
            if identity.startswith(_MANAGED_MARKER_STEMS):
                return kind, identity
    return None


def _managed_marker_depths(content: str) -> dict[str, int]:
    """Validate marker pairing, allowing existing nesting for leaf repair."""
    stack: list[str] = []
    depths: dict[str, int] = {}
    for raw in content.splitlines():
        marker = _managed_marker(raw)
        if marker is None:
            continue
        kind, identity = marker
        if kind == "BEGIN":
            if identity in depths:
                raise SshdConfigError(f"Duplicate SysApps sshd block: {identity}")
            depths[identity] = len(stack)
            stack.append(identity)
        elif not stack or stack[-1] != identity:
            raise SshdConfigError(f"Mismatched SysApps sshd block: {identity}")
        else:
            stack.pop()
    if stack:
        raise SshdConfigError(f"Unclosed SysApps sshd block: {stack[-1]}")
    return depths


def _remove_marker_pair(content: str, begin: str, end: str, label: str) -> str:
    lines = content.splitlines(keepends=True)
    starts = [idx for idx, line in enumerate(lines) if line.strip() == begin]
    ends = [idx for idx, line in enumerate(lines) if line.strip() == end]
    if not starts and not ends:
        return content
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise SshdConfigError(f"Malformed SysApps sshd block: {label}")
    # Refuse to remove a malformed block containing another managed policy.
    for raw in lines[starts[0] + 1 : ends[0]]:
        if _managed_marker(raw) is not None:
            raise SshdConfigError(
                f"Nested SysApps sshd block: {label}. "
                "Apply the enclosed policy first to separate the blocks."
            )
    del lines[starts[0] : ends[0] + 1]
    return "".join(lines)


def _remove_managed_main_block(
    content: str,
    policy_id: str,
    legacy_markers: tuple[tuple[str, str], ...] = (),
) -> str:
    _managed_marker_depths(content)
    begin, end = _markers(policy_id)
    cleaned = _remove_marker_pair(content, begin, end, policy_id)
    for index, (legacy_begin, legacy_end) in enumerate(legacy_markers):
        cleaned = _remove_marker_pair(
            cleaned,
            legacy_begin,
            legacy_end,
            f"{policy_id}:legacy:{index}",
        )
    return cleaned


def _first_match_line(lines: list[str]) -> int:
    for idx, raw in enumerate(lines):
        # Insert before the complete existing managed block, not between its
        # BEGIN marker and its first Match directive.
        marker = _managed_marker(raw)
        if marker is not None and marker[0] == "BEGIN":
            return idx
        try:
            fields = shlex.split(raw, comments=True, posix=True)
        except ValueError as exc:
            raise SshdConfigError(
                f"Cannot parse sshd_config while locating first Match: {exc}"
            ) from exc
        if fields and fields[0].lower() == "match":
            return idx
    return len(lines)


def _render_managed_main(
    content: str,
    policy_id: str,
    managed_content: str,
    legacy_markers: tuple[tuple[str, str], ...] = (),
) -> str:
    cleaned = _remove_managed_main_block(content, policy_id, legacy_markers)
    begin, end = _markers(policy_id)
    block = (
        begin
        + "\n"
        + managed_content.rstrip()
        + "\n"
        + end
        + "\n"
    )
    lines = cleaned.splitlines(keepends=True)
    idx = _first_match_line(lines)

    prefix = "".join(lines[:idx])
    suffix = "".join(lines[idx:])
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    if prefix and not prefix.endswith("\n\n"):
        prefix += "\n"
    if suffix and not block.endswith("\n\n"):
        block += "\n"
    return prefix + block + suffix


def apply_managed_config(
    policy_id: str,
    dropin_name: str,
    managed_content: str,
    *,
    paths: SshdConfigPaths = SshdConfigPaths(),
    runner: Runner = _default_runner,
    legacy_markers: tuple[tuple[str, str], ...] = (),
) -> ManagedMutation:
    """Write one managed sshd fragment through the active backend.

    The caller must validate its application-specific effective state. On any
    later failure call restore_mutation().
    """
    identity = _safe_policy_id(policy_id)
    filename = _safe_dropin_name(dropin_name)
    if not isinstance(managed_content, str) or not managed_content.strip():
        raise SshdConfigError("Managed sshd content must not be empty.")

    backend = detect_sshd_config_backend(paths=paths, runner=runner)
    dropin_path = paths.dropin_dir / filename
    main_snapshot = snapshot(paths.main)
    dropin_snapshot = snapshot(dropin_path)

    try:
        if backend == BACKEND_DROPIN:
            main_content = _read_text(paths.main)
            cleaned = _remove_managed_main_block(
                main_content,
                identity,
                legacy_markers,
            )
            if cleaned != main_content:
                _write_atomic(paths.main, cleaned)
            _write_atomic(
                dropin_path,
                managed_content.rstrip() + "\n",
                create_parent=True,
            )
            managed_path = dropin_path
        elif backend == BACKEND_MAIN:
            main_content = _read_text(paths.main)
            rendered = _render_managed_main(
                main_content,
                identity,
                managed_content,
                legacy_markers,
            )
            _write_atomic(paths.main, rendered)
            if dropin_path.exists():
                if dropin_path.is_symlink() or not dropin_path.is_file():
                    raise SshdConfigError(
                        f"Unsafe managed sshd drop-in path: {dropin_path}"
                    )
                dropin_path.unlink()
            managed_path = paths.main
        else:
            raise SshdConfigError(f"Unknown sshd backend: {backend}")

        validate_sshd_config(paths=paths, runner=runner)
        return ManagedMutation(
            backend=backend,
            managed_path=managed_path,
            main_snapshot=main_snapshot,
            dropin_snapshot=dropin_snapshot,
        )
    except Exception:
        restore(main_snapshot)
        restore(dropin_snapshot)
        raise


def remove_managed_config(
    policy_id: str,
    dropin_name: str,
    *,
    paths: SshdConfigPaths = SshdConfigPaths(),
    runner: Runner = _default_runner,
    legacy_markers: tuple[tuple[str, str], ...] = (),
) -> ManagedMutation:
    identity = _safe_policy_id(policy_id)
    filename = _safe_dropin_name(dropin_name)
    dropin_path = paths.dropin_dir / filename
    main_snapshot = snapshot(paths.main)
    dropin_snapshot = snapshot(dropin_path)

    try:
        main_content = _read_text(paths.main)
        cleaned = _remove_managed_main_block(
            main_content,
            identity,
            legacy_markers,
        )
        if cleaned != main_content:
            _write_atomic(paths.main, cleaned)
        if dropin_path.exists():
            if dropin_path.is_symlink() or not dropin_path.is_file():
                raise SshdConfigError(
                    f"Unsafe managed sshd drop-in path: {dropin_path}"
                )
            dropin_path.unlink()
        validate_sshd_config(paths=paths, runner=runner)
        backend = detect_sshd_config_backend(paths=paths, runner=runner)
        return ManagedMutation(
            backend=backend,
            managed_path=paths.main if backend == BACKEND_MAIN else dropin_path,
            main_snapshot=main_snapshot,
            dropin_snapshot=dropin_snapshot,
        )
    except Exception:
        restore(main_snapshot)
        restore(dropin_snapshot)
        raise


def managed_config_matches(
    policy_id: str,
    dropin_name: str,
    managed_content: str | None,
    *,
    paths: SshdConfigPaths = SshdConfigPaths(),
    runner: Runner = _default_runner,
    legacy_markers: tuple[tuple[str, str], ...] = (),
) -> bool:
    """Return whether the active backend contains exactly the requested state.

    managed_content=None means the policy must be absent from both backends.
    Legacy main-config marker pairs count as stale managed state and therefore
    make the result False until an explicit Apply/Remove migrates them away.
    """
    identity = _safe_policy_id(policy_id)
    filename = _safe_dropin_name(dropin_name)
    backend = detect_sshd_config_backend(paths=paths, runner=runner)
    dropin_path = paths.dropin_dir / filename
    main_content = _read_text(paths.main)

    cleaned_main = _remove_managed_main_block(
        main_content,
        identity,
        legacy_markers,
    )
    has_managed_main = cleaned_main != main_content

    if managed_content is None:
        return not has_managed_main and not dropin_path.exists()

    expected_content = managed_content.rstrip() + "\n"
    if backend == BACKEND_DROPIN:
        if has_managed_main:
            return False
        if not dropin_path.is_file() or dropin_path.is_symlink():
            return False
        try:
            return dropin_path.read_text(encoding="utf-8") == expected_content
        except (OSError, UnicodeError):
            return False

    if backend == BACKEND_MAIN:
        if dropin_path.exists() or not has_managed_main:
            return False
        begin, end = _markers(identity)
        primary_cleaned = _remove_marker_pair(main_content, begin, end, identity)
        if primary_cleaned == main_content or primary_cleaned != cleaned_main:
            return False
        # A previously inserted leaf inside another managed block is pending
        # even if its payload matches. Explicit Apply removes only that leaf
        # and inserts it before the complete outer block.
        if _managed_marker_depths(main_content).get(begin[len("# BEGIN "):], 0):
            return False
        # Other independent managed policies may precede this block. Compare
        # the complete owned fragment instead of moving it to the front.
        lines = main_content.splitlines(keepends=True)
        start = next(idx for idx, raw in enumerate(lines) if raw.strip() == begin)
        stop = next(idx for idx, raw in enumerate(lines) if raw.strip() == end)
        return "".join(lines[start + 1 : stop]) == expected_content

    return False


def effective_sshd_values(
    user: str,
    address: str,
    *,
    host: str = "localhost",
    paths: SshdConfigPaths = SshdConfigPaths(),
    runner: Runner = _default_runner,
) -> dict[str, str]:
    result = runner(
        [
            _sshd_binary(),
            "-T",
            "-f",
            str(paths.main),
            "-C",
            f"user={user},host={host},addr={address}",
        ],
        check=False,
        timeout=20,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise SshdConfigError(
            f"sshd -T -C failed: {detail or result.returncode}"
        )
    values: dict[str, str] = {}
    for raw in (result.stdout or "").splitlines():
        key, sep, value = raw.partition(" ")
        if sep:
            values[key.strip().lower()] = value.strip()
    return values


def keyboard_interactive_enabled(values: dict[str, str]) -> bool:
    """Read the effective keyboard-interactive flag, not its global legacy default.

    OpenSSH versions exposing both keys (e.g. 7.6) apply a Match override to
    kbdinteractiveauthentication; challengeresponseauthentication is the
    global input to that flag. OR-ing them discards the effective override.
    Use the legacy spelling only when the effective KbdInteractive key is absent.
    """
    for key in _KEYBOARD_EFFECTIVE_KEYS:
        if key in values:
            value = values[key].strip().lower()
            if value not in {"yes", "no"}:
                raise SshdConfigError(f"Invalid effective sshd {key}: {value!r}")
            return value == "yes"
    raise SshdConfigError(
        "sshd -T did not expose a keyboard-interactive/challenge-response setting."
    )


def detect_keyboard_interactive_directive(
    *,
    paths: SshdConfigPaths = SshdConfigPaths(),
    runner: Runner = _default_runner,
    probe_user: str = "root",
    probe_address: str = "127.0.0.1",
    match_scope: bool = False,
) -> str:
    """Return a directive accepted and effective in the requested parser scope.

    Global and Match capabilities are distinct: older OpenSSH accepts
    ChallengeResponseAuthentication globally but rejects it inside Match.
    Test the requested scope on a temporary copy of the live configuration,
    without requiring Include or changing the live config. Existing callers
    retain the global probe unless they explicitly request match_scope=True.
    """
    if not paths.main.is_file():
        raise SshdConfigError(f"Main sshd config does not exist: {paths.main}")

    parent = paths.main.parent
    for directive in _KEYBOARD_DIRECTIVES:
        fd, tmp_name = tempfile.mkstemp(
            prefix=".jb-sshd-cap-",
            suffix=".conf",
            dir=parent,
        )
        tmp = Path(tmp_name)
        try:
            live_text = _read_text(paths.main)
            if match_scope:
                lines = live_text.splitlines(keepends=True)
                index = _first_match_line(lines)
                prefix = "".join(lines[:index])
                if prefix and not prefix.endswith("\n"):
                    prefix += "\n"
                payload = (
                    prefix
                    + f"Match all\n    {directive} no\n"
                    + "".join(lines[index:])
                )
            else:
                payload = f"{directive} no\n" + live_text
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, 0o600)
            syntax = runner(
                [_sshd_binary(), "-t", "-f", str(tmp)],
                check=False,
                timeout=20,
            )
            if syntax.returncode != 0:
                continue
            result = runner(
                [
                    _sshd_binary(),
                    "-T",
                    "-f",
                    str(tmp),
                    "-C",
                    f"user={probe_user},host=localhost,addr={probe_address}",
                ],
                check=False,
                timeout=20,
            )
            if result.returncode == 0:
                values: dict[str, str] = {}
                for raw in (result.stdout or "").splitlines():
                    key, sep, value = raw.partition(" ")
                    if sep:
                        values[key.strip().lower()] = value.strip()
                try:
                    if not keyboard_interactive_enabled(values):
                        return directive
                except SshdConfigError:
                    pass
        finally:
            if tmp.exists():
                tmp.unlink()

    raise SshdConfigError(
        "Current sshd supports neither KbdInteractiveAuthentication "
        "nor ChallengeResponseAuthentication with an effective disabled "
        f"keyboard-interactive flag in the {'Match' if match_scope else 'global'} scope."
    )
