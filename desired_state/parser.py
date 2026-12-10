from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
import json
import re

from .model import (
    DesiredStateDocument,
    DesiredStateValidationError,
    Operation,
    Resource,
    ResourceEncoding,
    ResourceStore,
    SourceLocation,
    TargetBlock,
    TargetKind,
    TargetSelector,
)

FORMAT_NAME = "jb-desired-state"
FORMAT_VERSION = 1

_CAPABILITY_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")
_ACTION_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")
_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
_RESOURCE_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise DesiredStateValidationError(f"{label} must be an object")
    return value


def _sequence(value: Any, label: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise DesiredStateValidationError(f"{label} must be an array")
    return value


def _string(value: Any, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise DesiredStateValidationError(f"{label} must be a string")
    result = value.strip()
    if not result and not allow_empty:
        raise DesiredStateValidationError(f"{label} must not be empty")
    return result


def _parse_selector(raw: Any) -> TargetSelector:
    item = _mapping(raw, "target selector")
    allowed = {"kind", "value", "flags"}
    extra = set(item) - allowed
    if extra:
        raise DesiredStateValidationError(
            f"Unknown target selector fields: {', '.join(sorted(extra))}"
        )

    try:
        kind = TargetKind(_string(item.get("kind"), "target selector kind"))
    except ValueError as exc:
        raise DesiredStateValidationError(
            f"Unsupported target selector kind: {item.get('kind')!r}"
        ) from exc

    value = _string(
        item.get("value", ""),
        "target selector value",
        allow_empty=kind is TargetKind.ALL,
    )
    flags = 0
    raw_flags = item.get("flags", "")
    if raw_flags:
        flag_text = _string(raw_flags, "target selector flags")
        for flag in flag_text:
            if flag == "i":
                flags |= re.IGNORECASE
            elif flag == "m":
                flags |= re.MULTILINE
            else:
                raise DesiredStateValidationError(
                    f"Unsupported target regex flag: {flag!r}"
                )

    if kind is TargetKind.ALL and value:
        raise DesiredStateValidationError("all target selector must not have a value")
    if kind is not TargetKind.REGEX and flags:
        raise DesiredStateValidationError(
            "regex flags are only valid for regex target selectors"
        )
    if kind is TargetKind.REGEX:
        try:
            re.compile(value, flags)
        except re.error as exc:
            raise DesiredStateValidationError(
                f"Invalid target regex {value!r}: {exc}"
            ) from exc
    return TargetSelector(kind=kind, value=value, flags=flags)


def _parse_operation(raw: Any, index: int) -> Operation:
    item = _mapping(raw, f"operation #{index + 1}")
    allowed = {"id", "capability", "action", "subject", "params"}
    extra = set(item) - allowed
    if extra:
        raise DesiredStateValidationError(
            f"Unknown operation fields: {', '.join(sorted(extra))}"
        )

    operation_id = _string(item.get("id"), "operation id")
    if not _ID_RE.fullmatch(operation_id):
        raise DesiredStateValidationError(
            f"Invalid operation id: {operation_id!r}"
        )
    capability = _string(item.get("capability"), "operation capability").lower()
    if not _CAPABILITY_RE.fullmatch(capability):
        raise DesiredStateValidationError(
            f"Invalid capability name: {capability!r}"
        )
    action = _string(item.get("action"), "operation action").lower()
    if not _ACTION_RE.fullmatch(action):
        raise DesiredStateValidationError(
            f"Invalid action name: {action!r}"
        )
    subject = _string(
        item.get("subject", ""),
        "operation subject",
        allow_empty=True,
    )
    params = item.get("params", {})
    if not isinstance(params, Mapping):
        raise DesiredStateValidationError("operation params must be an object")
    return Operation(
        operation_id=operation_id,
        capability=capability,
        action=action,
        subject=subject,
        params=dict(params),
    )


def _parse_resources(raw: Any) -> ResourceStore:
    if raw is None:
        return ResourceStore()
    data = _mapping(raw, "resources")
    resources: dict[str, Resource] = {}
    for name_raw, value_raw in data.items():
        name = _string(name_raw, "resource name")
        if not _RESOURCE_RE.fullmatch(name):
            raise DesiredStateValidationError(
                f"Invalid resource name: {name!r}"
            )
        item = _mapping(value_raw, f"resource {name!r}")
        allowed = {"encoding", "value", "media_type"}
        extra = set(item) - allowed
        if extra:
            raise DesiredStateValidationError(
                f"Unknown resource fields for {name!r}: "
                + ", ".join(sorted(extra))
            )
        try:
            encoding = ResourceEncoding(
                _string(item.get("encoding"), f"resource {name!r} encoding")
            )
        except ValueError as exc:
            raise DesiredStateValidationError(
                f"Unsupported resource encoding for {name!r}"
            ) from exc
        value = _string(
            item.get("value", ""),
            f"resource {name!r} value",
            allow_empty=encoding is ResourceEncoding.TEXT,
        )
        media_type = item.get("media_type")
        if media_type is not None:
            media_type = _string(
                media_type,
                f"resource {name!r} media_type",
            )
        resource = Resource(
            name=name,
            encoding=encoding,
            value=value,
            media_type=media_type,
        )
        if encoding is ResourceEncoding.BASE64:
            resource.as_bytes()
        resources[name] = resource
    return ResourceStore(resources)


def parse_document(raw: Mapping[str, Any], *, source: str = "<memory>") -> DesiredStateDocument:
    item = _mapping(raw, "desired-state document")
    allowed = {"format", "version", "metadata", "targets", "resources"}
    extra = set(item) - allowed
    if extra:
        raise DesiredStateValidationError(
            f"Unknown desired-state document fields: {', '.join(sorted(extra))}"
        )

    format_name = _string(item.get("format"), "document format")
    if format_name != FORMAT_NAME:
        raise DesiredStateValidationError(
            f"Unsupported desired-state format: {format_name!r}"
        )
    version = item.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise DesiredStateValidationError("document version must be an integer")
    if version != FORMAT_VERSION:
        raise DesiredStateValidationError(
            f"Unsupported desired-state version: {version}"
        )

    metadata = item.get("metadata", {})
    if not isinstance(metadata, Mapping):
        raise DesiredStateValidationError("metadata must be an object")

    raw_targets = _sequence(item.get("targets"), "targets")
    if not raw_targets:
        raise DesiredStateValidationError("targets must not be empty")

    seen_ids: set[str] = set()
    blocks: list[TargetBlock] = []
    for block_index, raw_block in enumerate(raw_targets):
        block = _mapping(raw_block, f"target block #{block_index + 1}")
        allowed_block = {"selectors", "operations"}
        extra_block = set(block) - allowed_block
        if extra_block:
            raise DesiredStateValidationError(
                f"Unknown target block fields: {', '.join(sorted(extra_block))}"
            )
        selectors = tuple(
            _parse_selector(value)
            for value in _sequence(block.get("selectors"), "target selectors")
        )
        if not selectors:
            raise DesiredStateValidationError(
                f"target block #{block_index + 1} has no selectors"
            )
        operations: list[Operation] = []
        for op_index, raw_operation in enumerate(
            _sequence(block.get("operations"), "operations")
        ):
            operation = _parse_operation(raw_operation, op_index)
            if operation.operation_id in seen_ids:
                raise DesiredStateValidationError(
                    f"Duplicate operation id: {operation.operation_id}"
                )
            seen_ids.add(operation.operation_id)
            operations.append(operation)
        blocks.append(
            TargetBlock(
                selectors=selectors,
                operations=tuple(operations),
                location=SourceLocation(source=source),
            )
        )

    return DesiredStateDocument(
        format_name=format_name,
        version=version,
        targets=tuple(blocks),
        resources=_parse_resources(item.get("resources")),
        metadata=dict(metadata),
        source=source,
    )


def parse_json(text: str, *, source: str = "<memory>") -> DesiredStateDocument:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DesiredStateValidationError(
            f"{source}:{exc.lineno}:{exc.colno}: invalid JSON: {exc.msg}"
        ) from exc
    return parse_document(_mapping(raw, "desired-state document"), source=source)
