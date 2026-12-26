"""Shared CSV export helpers: formula-safe cells, row rendering and downloads.

CSV exports repeat the same OWASP formula-injection rule (a cell whose first
non-whitespace character starts a spreadsheet formula gets a literal-text
apostrophe prefix) and the same UTF-8 BOM attachment response. Keeping the
rules here gives every export one implementation.

This module is deliberately framework-free: services use the rendering
helpers, and API routes pass their response class into :func:`csv_response`
so this module never imports FastAPI below the API layer.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from typing import Protocol

#: UTF-8 byte-order mark so Excel recognizes exported files as UTF-8.
CSV_BOM = "\ufeff"
CSV_MEDIA_TYPE = "text/csv; charset=utf-8"

#: Leading characters spreadsheet apps treat as formula entry (OWASP CSV
#: injection guidance): =, +, -, @, | and % (the latter two are DDE /
#: legacy formula triggers still honoured by some spreadsheet engines).
_FORMULA_PREFIXES = frozenset("=+-@|%")


class _ResponseFactory[T](Protocol):
    def __call__(
        self,
        content: str,
        *,
        media_type: str,
        headers: dict[str, str],
    ) -> T: ...


def csv_cell(value: object) -> str:
    """Neutralise spreadsheet formula injection in one CSV cell.

    A cell whose first non-whitespace character is a formula trigger gets a
    single-quote prefix, which spreadsheets display as a literal-text marker
    instead of evaluating the cell. ``None`` renders as an empty cell.
    """
    text = "" if value is None else str(value)
    stripped = text.lstrip(" \t\r\n")
    if stripped and stripped[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def csv_row(values: Sequence[object]) -> list[str]:
    """Formula-safe string cells for one CSV row."""
    return [csv_cell(value) for value in values]


def render_csv_rows(
    rows: Sequence[Sequence[object]],
    *,
    lineterminator: str = "\n",
) -> str:
    """Render formula-safe CSV rows with a consistent line terminator."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator=lineterminator)
    for row in rows:
        writer.writerow(csv_row(row))
    return buffer.getvalue()


def csv_response[T](body: str, filename: str, response_class: _ResponseFactory[T]) -> T:
    """Build a UTF-8 CSV attachment response with exactly one leading BOM.

    ``body`` may already start with the BOM (the project export service
    includes it in its rendered string); the factory avoids doubling it.
    """
    content = body if body.startswith(CSV_BOM) else CSV_BOM + body
    return response_class(
        content,
        media_type=CSV_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
