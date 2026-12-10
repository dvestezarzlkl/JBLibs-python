from __future__ import annotations

from dataclasses import dataclass, field
import base64
import re

from .model import (
    DesiredStateValidationError,
    SourceLocation,
    TargetKind,
    TargetSelector,
)


@dataclass(frozen=True)
class LegacyInstruction:
    opcode: str
    arguments: tuple[str, ...]
    location: SourceLocation


@dataclass(frozen=True)
class LegacyTargetBlock:
    selector: TargetSelector
    instructions: tuple[LegacyInstruction, ...]
    location: SourceLocation


@dataclass(frozen=True)
class LegacyResource:
    name: str
    data: bytes
    location: SourceLocation


@dataclass(frozen=True)
class LegacyDocument:
    targets: tuple[LegacyTargetBlock, ...]
    resources: dict[str, LegacyResource] = field(default_factory=dict)
    source: str = "<memory>"


_REGEX_SELECTOR = re.compile(r"^\?\?/(.*)/([im]*)$")
_OPCODE = re.compile(r"^([+=!-][A-Za-z][A-Za-z0-9_-]*)(?:\s+(.*))?$")
_RESOURCE_NAME = re.compile(r"^[A-Za-z0-9_.:-]+$")


def parse_legacy_selector(line: str) -> TargetSelector:
    value = line.strip()
    if value == "*a":
        return TargetSelector(TargetKind.ALL)
    if value.startswith("**") and len(value) > 2:
        return TargetSelector(TargetKind.DEVICE, value[2:].strip())
    match = _REGEX_SELECTOR.match(value)
    if match:
        pattern, raw_flags = match.groups()
        flags = 0
        for flag in raw_flags:
            if flag == "i":
                flags |= re.IGNORECASE
            elif flag == "m":
                flags |= re.MULTILINE
        try:
            re.compile(pattern, flags)
        except re.error as exc:
            raise DesiredStateValidationError(
                f"Invalid legacy target regex {pattern!r}: {exc}"
            ) from exc
        return TargetSelector(TargetKind.REGEX, pattern, flags)
    raise DesiredStateValidationError(
        f"Unsupported legacy target selector: {line!r}"
    )


def parse_legacy(
    text: str,
    *,
    source: str = "<memory>",
) -> LegacyDocument:
    blocks: list[LegacyTargetBlock] = []
    resources: dict[str, LegacyResource] = {}
    selector: TargetSelector | None = None
    selector_location = SourceLocation(source=source)
    instructions: list[LegacyInstruction] = []
    in_resources = False

    def finish_block() -> None:
        nonlocal selector, instructions, selector_location
        if selector is None:
            return
        blocks.append(
            LegacyTargetBlock(
                selector=selector,
                instructions=tuple(instructions),
                location=selector_location,
            )
        )
        selector = None
        instructions = []

    for line_no, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        location = SourceLocation(source=source, line=line_no)

        if stripped == "__res__":
            finish_block()
            in_resources = True
            continue

        if in_resources:
            name, sep, payload = stripped.partition(" ")
            if not sep or not _RESOURCE_NAME.fullmatch(name):
                raise DesiredStateValidationError(
                    f"{location.render()}: invalid legacy resource line"
                )
            if name in resources:
                raise DesiredStateValidationError(
                    f"{location.render()}: duplicate legacy resource {name!r}"
                )
            try:
                data = base64.b64decode(payload.strip(), validate=True)
            except ValueError as exc:
                raise DesiredStateValidationError(
                    f"{location.render()}: invalid base64 for resource {name!r}"
                ) from exc
            resources[name] = LegacyResource(
                name=name,
                data=data,
                location=location,
            )
            continue

        if stripped == "*a" or stripped.startswith("**") or stripped.startswith("??/"):
            finish_block()
            selector = parse_legacy_selector(stripped)
            selector_location = location
            continue

        if selector is None:
            raise DesiredStateValidationError(
                f"{location.render()}: instruction outside a target block"
            )

        match = _OPCODE.match(stripped)
        if not match:
            raise DesiredStateValidationError(
                f"{location.render()}: invalid legacy instruction"
            )
        opcode, remainder = match.groups()
        args = tuple(remainder.split()) if remainder else ()
        instructions.append(
            LegacyInstruction(
                opcode=opcode,
                arguments=args,
                location=location,
            )
        )

    finish_block()
    if not blocks:
        raise DesiredStateValidationError(
            "legacy desired-state document has no target blocks"
        )
    return LegacyDocument(
        targets=tuple(blocks),
        resources=resources,
        source=source,
    )
