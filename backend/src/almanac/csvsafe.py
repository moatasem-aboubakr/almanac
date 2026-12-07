"""CSV output that is safe to open in spreadsheet software.

Spreadsheets execute a cell that starts with ``=``, ``+``, ``-`` or ``@`` as a formula, and some also do
after a leading tab or carriage return, so a SKU name such as ``=HYPERLINK(...)`` from an uploaded file
could run in a customer's spreadsheet. Every text cell that starts with one of those characters is
written with a leading single quote, which spreadsheets show as text.

Numbers, dates and booleans are formatted by this module, never taken from user text, so they are written
as they are: prefixing a negative number would turn it into text for every reader of the file.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import BinaryIO

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_FLUSH_BYTES = 64 * 1024


def neutralize(text: str) -> str:
    """Return ``text`` with a leading single quote when a spreadsheet would treat it as a formula."""
    return "'" + text if text.startswith(FORMULA_PREFIXES) else text


def cell(value: object) -> str:
    """Format one value as a CSV cell.

    ``None`` is an empty cell, booleans are ``true``/``false``, dates and timestamps are ISO 8601, and
    mappings or lists are compact JSON. Everything that ends up as free text is neutralized.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float | Decimal | uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict | list | tuple):
        return neutralize(
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        )
    return neutralize(str(value))


def iter_csv(header: Sequence[str], rows: Iterable[Sequence[object]]) -> Iterator[bytes]:
    """Yield a UTF-8 CSV document (header row first, CRLF line endings) in chunks of about 64 KiB."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([neutralize(name) for name in header])
    for row in rows:
        writer.writerow([cell(value) for value in row])
        if buffer.tell() >= _FLUSH_BYTES:
            yield buffer.getvalue().encode("utf-8")
            buffer.seek(0)
            buffer.truncate()
    if buffer.tell():
        yield buffer.getvalue().encode("utf-8")


def write_csv(out: BinaryIO, header: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    """Write a CSV document to a binary stream; see :func:`iter_csv`."""
    for chunk in iter_csv(header, rows):
        out.write(chunk)
