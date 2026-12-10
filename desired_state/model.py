from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping
import base64
import re


class DesiredStateError(Exception):
    """Base error for desired-state parsing/planning."""


class DesiredStateValidationError(DesiredStateError):
    """Raised when a desired-state document is structurally invalid."""


class DesiredStateResourceError(DesiredStateError):
    """Raised when a named resource cannot be resolved safely."""


class TargetKind(str, Enum):
    ALL = "all"
    DEVICE = "device"
    REGEX = "regex"


@dataclass(frozen=True)
class SourceLocation:
    source: str = "<memory>"
    line: int | None = None
    column: int | None = None

    def render(self) -> str:
        value = self.source
        if self.line is not None:
            value += f":{self.line}"
            if self.column is not None:
                value += f":{self.column}"
        return value


@dataclass(frozen=True)
class TargetSelector:
    kind: TargetKind
    value: str = ""
    flags: int = 0

    def matches(self, device_id: str) -> bool:
        device = str(device_id or "").strip()
        if self.kind is TargetKind.ALL:
            return True
        if self.kind is TargetKind.DEVICE:
            return device == self.value
        if self.kind is TargetKind.REGEX:
            try:
                return re.search(self.value, device, self.flags) is not None
            except re.error as exc:
                raise DesiredStateValidationError(
                    f"Invalid target regex {self.value!r}: {exc}"
                ) from exc
        raise DesiredStateValidationError(
            f"Unsupported target selector kind: {self.kind!r}"
        )


class ResourceEncoding(str, Enum):
    TEXT = "text"
    BASE64 = "base64"
    REFERENCE = "reference"


@dataclass(frozen=True)
class Resource:
    name: str
    encoding: ResourceEncoding
    value: str
    media_type: str | None = None
    location: SourceLocation = field(default_factory=SourceLocation)

    def as_bytes(self) -> bytes:
        if self.encoding is ResourceEncoding.TEXT:
            return self.value.encode("utf-8")
        if self.encoding is ResourceEncoding.BASE64:
            try:
                return base64.b64decode(self.value, validate=True)
            except ValueError as exc:
                raise DesiredStateResourceError(
                    f"Resource {self.name!r} contains invalid base64 data"
                ) from exc
        raise DesiredStateResourceError(
            f"Resource {self.name!r} is an external reference and has no inline bytes"
        )

    @property
    def reference(self) -> str | None:
        if self.encoding is ResourceEncoding.REFERENCE:
            return self.value
        return None


@dataclass(frozen=True)
class ResourceStore:
    _resources: Mapping[str, Resource] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_resources",
            MappingProxyType(dict(self._resources)),
        )

    def names(self) -> tuple[str, ...]:
        return tuple(self._resources.keys())

    def get(self, name: str) -> Resource:
        try:
            return self._resources[name]
        except KeyError as exc:
            raise DesiredStateResourceError(
                f"Unknown desired-state resource: {name}"
            ) from exc

    def __contains__(self, name: object) -> bool:
        return name in self._resources


@dataclass(frozen=True)
class Operation:
    operation_id: str
    capability: str
    action: str
    subject: str = ""
    params: Mapping[str, Any] = field(default_factory=dict)
    location: SourceLocation = field(default_factory=SourceLocation)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "params",
            MappingProxyType(dict(self.params)),
        )


@dataclass(frozen=True)
class TargetBlock:
    selectors: tuple[TargetSelector, ...]
    operations: tuple[Operation, ...]
    location: SourceLocation = field(default_factory=SourceLocation)

    def matches(self, device_id: str) -> bool:
        return any(selector.matches(device_id) for selector in self.selectors)


@dataclass(frozen=True)
class DesiredStateDocument:
    format_name: str
    version: int
    targets: tuple[TargetBlock, ...]
    resources: ResourceStore = field(default_factory=ResourceStore)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    source: str = "<memory>"

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "metadata",
            MappingProxyType(dict(self.metadata)),
        )

    def operations_for(self, device_id: str) -> tuple[Operation, ...]:
        operations: list[Operation] = []
        for block in self.targets:
            if block.matches(device_id):
                operations.extend(block.operations)
        return tuple(operations)
