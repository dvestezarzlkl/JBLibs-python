"""Declarative tables for terminal output and selectable menu labels."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import re
import unicodedata
from typing import Literal, NamedTuple, cast

from .term import ANSI_ESCAPE_RE, text_remove_terminal_ASCII_ESC


CellFormatter = str | Callable[[object], str]
CellDecorator = Callable[[object, str], str]
ColumnAlignment = Literal["left", "right"]
TableRow = Sequence[object] | Mapping[str | int, object]
_NUM_FORMAT = re.compile(r"num(?:\|(\d+)|\((\d+)\))?")


@dataclass(frozen=True)
class TableField:
    heading: str
    format: CellFormatter = "raw"
    on_done: CellDecorator | None = None
    max_width: int | None = None
    align: ColumnAlignment = "left"

    def __post_init__(self) -> None:
        if not isinstance(self.heading, str):
            raise TypeError("A table heading must be a string")
        if not callable(self.format) and (
            not isinstance(self.format, str)
            or (self.format not in ("raw", "int") and not _NUM_FORMAT.fullmatch(self.format))
        ):
            raise ValueError(f"Unknown table field format: {self.format}")
        if self.on_done is not None and not callable(self.on_done):
            raise TypeError("A table field callback must be callable")
        if self.max_width is not None and (type(self.max_width) is not int or self.max_width < 1):
            raise ValueError("A table field width must be a positive integer")
        if self.align not in ("left", "right"):
            raise ValueError("A table field alignment must be left or right")


TableFieldSpec = TableField | Sequence[str | CellFormatter | CellDecorator | int | None]


class TableResult(NamedTuple):
    text: str
    max_row_width: int


class RenderedTableRow(str):
    """String for display with the same formatted cells before width clipping."""

    search_text: str

    def __new__(cls, label: str, search_text: str | None = None) -> "RenderedTableRow":
        row = super().__new__(cls, label)
        row.search_text = search_text if search_text is not None else label
        return row


class TableRowsResult(NamedTuple):
    rows: list[str]
    max_row_width: int


def _field(spec: TableFieldSpec) -> TableField:
    if isinstance(spec, TableField):
        return spec
    if isinstance(spec, str) or not 1 <= len(spec) <= 5:
        raise ValueError("A table field needs a heading and up to four options")
    heading, formatter, callback, width, align = (*spec, *("raw", None, None, "left")[len(spec) - 1:])
    return TableField(cast(str, heading), cast(CellFormatter, formatter),
                      cast(CellDecorator | None, callback), cast(int | None, width),
                      cast(ColumnAlignment, align))


def _char_width(char: str) -> int:
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def _visible_width(text: str) -> int:
    return sum(map(_char_width, text_remove_terminal_ASCII_ESC(text)))


def _clip(text: str, width: int | None) -> str:
    if width is None or _visible_width(text) <= width:
        return text
    remaining = width - 1
    parts: list[str] = []
    start = 0
    clipped = False
    for escape in (*ANSI_ESCAPE_RE.finditer(text), None):
        end = escape.start() if escape else len(text)
        if not clipped:
            for char in text[start:end]:
                cells = _char_width(char)
                if cells > remaining:
                    parts.append("…")
                    clipped = True
                    break
                parts.append(char)
                remaining -= cells
        if escape:
            # Keep style resets from the original cell even after clipping its text.
            parts.append(escape.group())
            start = escape.end()
    return "".join(parts)


def _inline(text: str) -> str:
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")


def _format_cell(raw: object, formatter: CellFormatter) -> str:
    if callable(formatter):
        return _inline(formatter(raw))
    plain = _inline(text_remove_terminal_ASCII_ESC(str(raw))) if raw is not None else ""
    if formatter == "raw" or not plain:
        return plain
    try:
        number = Decimal(plain)
    except InvalidOperation:
        return plain
    if not number.is_finite():
        return plain
    if formatter == "int":
        return str(int(number))
    match = _NUM_FORMAT.fullmatch(formatter)
    assert match is not None
    precision = match[1] or match[2]
    if precision is None:
        return format(number, "f")
    with localcontext() as context:
        context.rounding = ROUND_HALF_UP
        return format(number, f".{int(precision)}f")


def _search_positions(
    keys: Sequence[str | int], columns: Sequence[str | int],
) -> tuple[int, ...]:
    """Resolve public field names or zero-based display positions once per table."""
    if isinstance(columns, (str, bytes)) or not isinstance(columns, Sequence):
        raise TypeError("search_columns must be a sequence of names or positions")
    positions: set[int] = set()
    for column in columns:
        if isinstance(column, str) and column in keys:
            positions.add(keys.index(column))
        elif type(column) is int and 0 <= column < len(keys):
            positions.add(column)
        else:
            raise ValueError(f"Unknown search column: {column!r}")
    return tuple(sorted(positions))


def render_table_rows(
    rows: Iterable[TableRow], fields: Mapping[str | int, TableFieldSpec], *, separator: str = " | ",
    max_width: int | None = None,
    search_columns: Sequence[str | int] | None = None,
) -> TableRowsResult:
    """Render the header and data as individual rows and return their visible width.

    Mapping rows use the field keys; sequence rows use integer keys or the
    position of named fields. A shorthand field is
    `[heading, format, on_done, max_width, align]` with optional trailing entries.
    The callback receives the original value and the formatted single-line
    cell before clipping. Widths ignore terminal escape sequences. If a
    table-wide limit is given, shrink the widest columns first. search_columns
    selects formatted F3 cells by field name or zero-based display position.
    None searches all rendered fields, an empty sequence searches none.
    """
    columns = tuple((key, _field(spec)) for key, spec in fields.items())
    positions = None if search_columns is None else _search_positions(
        tuple(key for key, _ in columns), search_columns,
    )
    if not columns:
        return TableRowsResult([], 0)
    separator = _inline(separator)
    separators = (len(columns) - 1) * _visible_width(separator)
    if max_width is not None and (type(max_width) is not int or max_width < separators + len(columns)):
        raise ValueError("Table width must fit separators and one character per field")
    cells = [tuple(_inline(field.heading) for _, field in columns)]
    for row in rows:
        values: list[str] = []
        for position, (key, field) in enumerate(columns):
            if isinstance(row, Mapping):
                raw = row.get(key)
            else:
                index = key if isinstance(key, int) else position
                raw = row[index] if 0 <= index < len(row) else None
            display = _format_cell(raw, field.format)
            if field.on_done is not None:
                display = _inline(field.on_done(raw, display))
            values.append(display)
        cells.append(tuple(values))
    widths: list[int] = []
    for (_, field), column in zip(columns, zip(*cells, strict=True), strict=True):
        natural = max(map(_visible_width, column))
        widths.append(min(natural, field.max_width) if field.max_width else natural)
    if max_width is not None and sum(widths) + separators > max_width:
        remaining = max_width - separators
        # Share the available space among wide fields after fitting smaller ones.
        for count, index in enumerate(sorted(range(len(widths)), key=widths.__getitem__)):
            widths[index] = min(widths[index], remaining // (len(widths) - count))
            remaining -= widths[index]
    lines: list[str] = []
    for index, row in enumerate(cells):
        aligned: list[str] = []
        for cell, width, (_, field) in zip(row, widths, columns, strict=True):
            cell = _clip(cell, width)
            padding = " " * (width - _visible_width(cell))
            aligned.append(padding + cell if field.align == "right" else cell + padding)
        line = separator.join(aligned)
        if index:
            # Keep the original text for existing regex filters. Explicit scopes
            # search only selected public cells, without decoration or separators.
            searchable = separator.join(row) if positions is None else " ".join(row[i] for i in positions)
            line = RenderedTableRow(line, text_remove_terminal_ASCII_ESC(searchable))
        lines.append(line)
    return TableRowsResult(lines, sum(widths) + separators)


def render_table(
    rows: Iterable[TableRow], fields: Mapping[str | int, TableFieldSpec], *, separator: str = " | ",
    max_width: int | None = None,
) -> TableResult:
    """Render a table for printing using the same rows and width as render_table_rows()."""
    lines, width = render_table_rows(rows, fields, separator=separator, max_width=max_width)
    return TableResult("\n".join(lines), width)
