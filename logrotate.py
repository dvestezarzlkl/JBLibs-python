"""Typed, fixed-directive logrotate plans; callers own confirmation and log selection.

Linux only at use time. No scripts, shell directives, service restart or forced
rotation are accepted. copytruncate preserves the writer's file descriptor but
has logrotate's documented small copy/truncate race.
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

from .managed_fs import (
    ManagedPathSnapshot, ensure_managed_file, inspect_managed_path, restore_managed_path, snapshot_managed_path,
)


MARKER = b"# Managed by JBLibs logrotate v1\n"
_SYSTEM_PATH = os.defpath + ":/usr/sbin:/sbin"


class LogrotateError(ValueError):
    """The selected log or existing rotation policy cannot be managed safely."""


@dataclass(frozen=True)
class LogrotatePolicy:
    """Daily rotation, also bounded by max_bytes; sizes are bytes, copies exclude live log."""

    paths: tuple[Path, ...]
    copies: int = 14
    max_bytes: int = 10 * 1024 * 1024


@dataclass(frozen=True)
class LogrotatePlan:
    """Exact config snapshot plus public disk-capacity and competing-policy audit."""

    policy: LogrotatePolicy
    before: ManagedPathSnapshot
    content: bytes
    audit_paths: tuple[Path, ...]
    forbidden: tuple[Path, ...]
    free_bytes: int
    required_bytes: int
    conflicts: tuple[Path, ...]


def _literal_path(path: Path) -> str:
    value = str(path)
    if not path.is_absolute() or ".." in path.parts or re.fullmatch(r"/[A-Za-z0-9_./ @:+-]+", value) is None:
        raise LogrotateError("logrotate requires a literal absolute path")
    return value


def render_logrotate(policy: LogrotatePolicy) -> bytes:
    """Render only fixed safe directives; wildcards and executable hooks are unsupported."""
    if (not policy.paths or len(policy.paths) > 32 or len(set(policy.paths)) != len(policy.paths)
            or type(policy.copies) is not int or not 1 <= policy.copies <= 365
            or type(policy.max_bytes) is not int or not 1024 <= policy.max_bytes <= 1024**3):
        raise LogrotateError("invalid log rotation policy")
    names = " ".join('"' + _literal_path(path) + '"' for path in policy.paths)
    return MARKER + (f"{names} {{\n    daily\n    rotate {policy.copies}\n    maxsize {policy.max_bytes}\n"
                     "    missingok\n    notifempty\n    compress\n    delaycompress\n"
                     "    copytruncate\n    su root root\n}\n").encode("utf-8")


def _competing(paths: tuple[Path, ...], sources: tuple[Path, ...], exclude: Path) -> tuple[Path, ...]:
    conflicts: set[Path] = set()
    for source in sources:
        if not source.exists():
            continue
        files = sorted(source.iterdir()) if source.is_dir() else [source]
        if len(files) > 1024:
            raise LogrotateError("too many rotation policies")
        for file in files:
            if file == exclude or file.is_dir():
                continue
            state = snapshot_managed_path(file, max_file_bytes=128 * 1024)
            if state.kind != "file" or state.uid != os.geteuid() or state.mode is None or state.mode & 0o022:
                raise LogrotateError("untrusted rotation policy")
            # Inspect literal or glob path tokens before each stanza, without executing includes/scripts.
            tokens = shlex.split(state.data.decode("utf-8"), comments=True)
            for token in tokens:
                if token.startswith("/") and any(fnmatch.fnmatchcase(str(path), token) for path in paths):
                    conflicts.add(file)
    return tuple(sorted(conflicts))


def review_logrotate(
    destination: Path, policy: LogrotatePolicy, *, forbidden: tuple[Path, ...] = (),
    audit_paths: tuple[Path, ...] = (Path("/etc/logrotate.conf"), Path("/etc/logrotate.d")),
) -> LogrotatePlan:
    """Audit exact log identities, competing policies, capacity and managed ownership; no writes."""
    _literal_path(destination)
    content = render_logrotate(policy)
    before = snapshot_managed_path(destination, max_file_bytes=128 * 1024)
    if before.kind not in {"missing", "file"} or (before.kind == "file" and (
            before.uid != os.geteuid() or before.mode is None or before.mode & 0o022
            or not before.data.startswith(MARKER))):
        raise LogrotateError("refusing to replace an unmanaged rotation policy")
    required, free = 0, 2**63 - 1
    for path in policy.paths:
        state = inspect_managed_path(path)
        parent = inspect_managed_path(path.parent)
        if parent.kind != "directory" or parent.uid != os.geteuid() or parent.mode is None or parent.mode & 0o022:
            raise LogrotateError("untrusted log directory")
        if path in forbidden or any(item.exists() and path.exists() and os.path.samefile(path, item) for item in forbidden):
            raise LogrotateError("a protected/status file cannot be rotated")
        if state.kind not in {"missing", "file"} or (state.kind == "file" and (
                state.uid != os.geteuid() or state.mode is None or state.mode & 0o022)):
            raise LogrotateError("untrusted log file")
        capacity = shutil.disk_usage(path.parent).free
        free = min(free, capacity)
        required += 2 * max(state.size, policy.max_bytes)
    return LogrotatePlan(policy, before, content, audit_paths, forbidden, free, required,
                         _competing(policy.paths, audit_paths, destination))


def dry_run_logrotate(plan: LogrotatePlan) -> str:
    """Run logrotate --debug only: no log writes, rotations or state-file updates."""
    if plan.conflicts:
        raise LogrotateError("another policy already matches the selected log")
    if plan.free_bytes < plan.required_bytes:
        raise LogrotateError("insufficient free disk capacity for copytruncate")
    executable = shutil.which("logrotate", path=_SYSTEM_PATH)
    if executable is None:
        raise LogrotateError("logrotate is not installed")
    with tempfile.TemporaryDirectory(prefix="jblibs-logrotate-") as temporary:
        config = Path(temporary) / "policy.conf"
        config.write_bytes(plan.content)
        result = subprocess.run([executable, "--debug", "--state", "/dev/null", str(config)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                env={"PATH": _SYSTEM_PATH, "LC_ALL": "C"}, timeout=30, check=False)
    if result.returncode:
        raise LogrotateError("logrotate rejected the proposed configuration: " + result.stdout[-3000:])
    return result.stdout[-12000:]


def apply_logrotate(plan: LogrotatePlan) -> None:
    """Revalidate under the caller's lock, dry-run, atomically install and verify or restore."""
    current = review_logrotate(plan.before.path, plan.policy, forbidden=plan.forbidden, audit_paths=plan.audit_paths)
    if current.before != plan.before or current.content != plan.content:
        raise LogrotateError("rotation policy changed after preview")
    dry_run_logrotate(current)
    try:
        ensure_managed_file(plan.before.path, plan.content, mode=0o644)
        if snapshot_managed_path(plan.before.path).data != plan.content:
            raise LogrotateError("rotation policy did not verify")
    except Exception:
        actual = snapshot_managed_path(plan.before.path)
        if actual.kind == "file" and actual.data == plan.content:
            restore_managed_path(plan.before)
        raise
