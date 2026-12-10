from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Protocol

from .model import (
    DesiredStateDocument,
    DesiredStateError,
    Operation,
    ResourceStore,
)


class DesiredStateHandlerError(DesiredStateError):
    """Raised for capability registration or planning failures."""


class ChangeRisk(str, Enum):
    SAFE = "safe"
    GUARDED = "guarded"
    DESTRUCTIVE = "destructive"


@dataclass(frozen=True)
class PlanContext:
    device_id: str
    facts: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "facts", MappingProxyType(dict(self.facts)))


@dataclass(frozen=True)
class Change:
    operation_id: str
    capability: str
    action: str
    subject: str
    before: Any = None
    after: Any = None
    risk: ChangeRisk = ChangeRisk.SAFE
    reason: str = ""
    changed: bool = True


@dataclass(frozen=True)
class Plan:
    device_id: str
    operations: tuple[Operation, ...]
    changes: tuple[Change, ...]

    @property
    def has_changes(self) -> bool:
        return any(change.changed for change in self.changes)

    @property
    def guarded(self) -> bool:
        return any(
            change.changed and change.risk is not ChangeRisk.SAFE
            for change in self.changes
        )


class DesiredStateHandler(Protocol):
    capability: str

    def plan(
        self,
        operation: Operation,
        *,
        context: PlanContext,
        resources: ResourceStore,
    ) -> tuple[Change, ...]:
        ...


class HandlerRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, DesiredStateHandler] = {}

    def register(self, handler: DesiredStateHandler) -> None:
        capability = str(getattr(handler, "capability", "") or "").strip().lower()
        if not capability:
            raise DesiredStateHandlerError(
                "Desired-state handler must expose a capability name"
            )
        if capability in self._handlers:
            raise DesiredStateHandlerError(
                f"Desired-state capability already registered: {capability}"
            )
        self._handlers[capability] = handler

    def get(self, capability: str) -> DesiredStateHandler:
        key = str(capability or "").strip().lower()
        try:
            return self._handlers[key]
        except KeyError as exc:
            raise DesiredStateHandlerError(
                f"No desired-state handler registered for capability: {key}"
            ) from exc

    def capabilities(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))


class Planner:
    def __init__(self, registry: HandlerRegistry) -> None:
        self.registry = registry

    def plan(
        self,
        document: DesiredStateDocument,
        *,
        device_id: str,
        facts: Mapping[str, Any] | None = None,
    ) -> Plan:
        context = PlanContext(
            device_id=str(device_id or "").strip(),
            facts={} if facts is None else facts,
        )
        if not context.device_id:
            raise DesiredStateHandlerError("device_id must not be empty")

        operations = document.operations_for(context.device_id)
        changes: list[Change] = []
        for operation in operations:
            handler = self.registry.get(operation.capability)
            planned = handler.plan(
                operation,
                context=context,
                resources=document.resources,
            )
            if not isinstance(planned, tuple):
                raise DesiredStateHandlerError(
                    f"Handler {operation.capability!r} must return tuple[Change, ...]"
                )
            for change in planned:
                if not isinstance(change, Change):
                    raise DesiredStateHandlerError(
                        f"Handler {operation.capability!r} returned invalid change"
                    )
                if change.operation_id != operation.operation_id:
                    raise DesiredStateHandlerError(
                        f"Handler {operation.capability!r} returned change for "
                        f"operation {change.operation_id!r}; expected "
                        f"{operation.operation_id!r}"
                    )
                if change.capability != operation.capability:
                    raise DesiredStateHandlerError(
                        f"Handler {operation.capability!r} returned mismatched capability"
                    )
                changes.append(change)
        return Plan(
            device_id=context.device_id,
            operations=operations,
            changes=tuple(changes),
        )
