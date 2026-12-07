"""Parsing and validation of customer CSV files: sales history and the product catalogue.

Pure functions from the bytes of a file to canonical records and a data-quality report. Nothing here
touches the database or the blob store, so every rule can be tested on literal files.

Files must be UTF-8 text (a byte-order mark is allowed) separated by commas, semicolons or tabs. Column
names are matched case-insensitively with punctuation and spaces ignored, so ``Invoice Date``,
``invoice_date`` and ``InvoiceDate`` are the same header. Values are parsed strictly: numbers use ``.`` as
the decimal separator and no thousands separators, and a date is accepted only when it can be read one way.
Columns that are not recognised are never read; customer identifiers in particular are dropped before
parsing and never reach storage.

Every problem becomes an :class:`Issue` with a count and up to :data:`MAX_EXAMPLES` examples. Row numbers
count records, with the header as row 1 as in a spreadsheet; empty lines are not counted. Any issue of
severity ``error`` fails the file.
"""

from __future__ import annotations

import codecs
import csv
import io
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv as pa_csv

from almanac.engine.cleaning import clean_order_lines
from almanac.engine.types import SERIES

MAX_ROWS = 2_000_000
MAX_COLUMNS = 64
MAX_HEADER_CHARS = 16 * 1024
MAX_FIELD_CHARS = 1_000
MAX_SKU_CHARS = 64
MAX_NAME_CHARS = 200
MAX_EXAMPLES = 5
MAX_SHOWN_CHARS = 40
MAX_NAMES_SHOWN = 10
# Upper bounds that keep every stored value inside its database column: quantities are numeric(14, 3)
# (below 1e11), unit costs numeric(14, 4) (below 1e10) and revenue numeric(16, 2) (below 1e14). Order
# multiples are bounded well below the quantity limit so recommended orders stay storable.
MAX_QUANTITY = 1e9
MAX_DAILY_QUANTITY = 1e11
MAX_MONEY = 1e12
MAX_DAILY_REVENUE = 1e14
MAX_UNIT_COST = 1e9
MAX_STOCK = 1e10
MAX_ORDER_MULTIPLE = 1e7
SNIFF_CHARS = 64 * 1024
_ARROW_BLOCK_BYTES = 8 * 1024 * 1024
DELIMITERS = (",", ";", "\t")

Severity = Literal["error", "warning", "info"]
Layout = Literal["order_lines", "daily_totals", "weekly_totals"]
ORDER_LINES: Layout = "order_lines"
DAILY_TOTALS: Layout = "daily_totals"
WEEKLY_TOTALS: Layout = "weekly_totals"

_UTF16_BOMS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Control, invisible formatting (bidi overrides, zero-width), surrogate, private-use and unassigned
# characters and line or paragraph separators: they can make two codes look identical or reverse text.
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
_CUSTOMER_HINTS = ("customer", "client", "buyer", "email", "phone", "shopper")
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_TRUE = frozenset({"true", "yes", "y", "t", "1"})
_FALSE = frozenset({"false", "no", "n", "f", "0"})
_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}
_TIME = (
    r"(?:(?:T|\s+)(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2})(?:[.,]\d{1,9})?)?"
    r"(?:\s*(?P<ampm>[AaPp]\.?[Mm]\.?))?(?:\s*(?:Z|UTC|[+-]\d{2}(?::?\d{2})?))?)?"
)
_DATE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("ymd", r"^(?P<y>\d{4})(?P<sep>[-/.])(?P<m>\d{1,2})(?P=sep)(?P<d>\d{1,2})" + _TIME + "$"),
    ("numeric", r"^(?P<a>\d{1,2})(?P<sep>[-/.])(?P<b>\d{1,2})(?P=sep)(?P<y>\d{4})" + _TIME + "$"),
    (
        "day_month_name",
        r"^(?P<d>\d{1,2})(?:st|nd|rd|th)?[ -](?P<mon>[A-Za-z]{3,9})\.?,?[ -](?P<y>\d{4})" + _TIME + "$",
    ),
    (
        "month_name_day",
        r"^(?P<mon>[A-Za-z]{3,9})\.?[ -](?P<d>\d{1,2})(?:st|nd|rd|th)?,?[ -](?P<y>\d{4})" + _TIME + "$",
    ),
)


# --- issues ---------------------------------------------------------------------------------------


@dataclass(slots=True)
class Issue:
    severity: Severity
    code: str
    message: str
    count: int = 1
    examples: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "count": self.count,
            "examples": self.examples,
        }


class Issues:
    """The problems found in one file, in the order they were found."""

    def __init__(self) -> None:
        self.items: list[Issue] = []

    def add(
        self,
        severity: Severity,
        code: str,
        message: str,
        *,
        count: int = 1,
        examples: list[dict[str, Any]] | None = None,
    ) -> None:
        self.items.append(Issue(severity, code, message, count, examples or []))

    def add_rows(
        self,
        severity: Severity,
        code: str,
        message: str,
        flagged: pd.Series,
        explain: Callable[[Any], str],
    ) -> None:
        """Add an issue for the rows where ``flagged`` is true; ``explain`` describes one row by its label."""
        labels = flagged.index[flagged.to_numpy(dtype=bool)]
        if len(labels) == 0:
            return
        examples = [{"row": _row_number(label), "message": explain(label)} for label in labels[:MAX_EXAMPLES]]
        self.items.append(Issue(severity, code, message, len(labels), examples))

    def has_errors(self) -> bool:
        return any(issue.severity == "error" for issue in self.items)

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.items if issue.severity == "error"]

    def as_list(self) -> list[dict[str, Any]]:
        return [issue.as_dict() for issue in self.items]


def _row_number(label: Any) -> int:
    """Spreadsheet row of a data row: the header is row 1, so the first data row (label 0) is row 2."""
    return int(label) + 2


def _clip(value: object) -> str:
    """A value from the file shortened for a message: reports are stored and served, so their size must
    not depend on the file."""
    text = str(value)
    return f"{text[:MAX_SHOWN_CHARS]}…" if len(text) > MAX_SHOWN_CHARS else text


def _show(value: object) -> str:
    return f"'{_clip(value)}'"


def has_hidden_characters(text: str) -> bool:
    """Whether ``text`` holds a character of :data:`HIDDEN_CATEGORIES`."""
    if text.isascii():
        return _CONTROL.search(text) is not None
    return any(unicodedata.category(char) in HIDDEN_CATEGORIES for char in text)


def _hidden(values: pd.Series) -> pd.Series:
    codes, uniques = pd.factorize(values)
    flags = np.fromiter(
        (has_hidden_characters(str(value)) for value in uniques), dtype=bool, count=len(uniques)
    )
    return pd.Series(flags[codes], index=values.index)


# --- text and table -------------------------------------------------------------------------------


def text_problem(data: bytes, *, final: bool) -> str | None:
    """Why ``data`` is not UTF-8 text, or None. With ``final`` false, ``data`` is only the start of a file,
    so a multi-byte character cut at its end is not an error."""
    if data.startswith(_UTF16_BOMS):
        return "The file is saved as UTF-16. Save it as UTF-8 (in Excel: 'CSV UTF-8') and upload it again."
    if b"\x00" in data:
        return "The file contains binary data, not text. Upload a CSV file saved as UTF-8."
    bom = len(codecs.BOM_UTF8) if data.startswith(codecs.BOM_UTF8) else 0
    try:
        codecs.getincrementaldecoder("utf-8")().decode(data[bom:], final=final)
    except UnicodeDecodeError as exc:
        return (
            f"The file is not UTF-8 text (invalid byte at position {exc.start + bom}). "
            "Save it as UTF-8 (in Excel: 'CSV UTF-8') and upload it again."
        )
    return None


def sniff_delimiter(text: str) -> str:
    """The delimiter among comma, semicolon and tab that splits the header into the most columns while
    giving the following rows the same number of fields."""
    sample = text[:SNIFF_CHARS]
    truncated = len(text) > len(sample)
    best, best_score = DELIMITERS[0], (False, 0.0, 0)
    for delimiter in DELIMITERS:
        widths: list[int] = []
        reader = csv.reader(io.StringIO(sample), delimiter=delimiter)
        try:
            for record in reader:
                if record:
                    widths.append(len(record))
                if len(widths) > 100:
                    break
        except csv.Error:
            pass  # the sample ends inside a quoted value; the records read so far decide
        if truncated and len(widths) > 1:
            widths.pop()
        if not widths:
            continue
        consistent = sum(width == widths[0] for width in widths) / len(widths)
        score = (widths[0] > 1, consistent, widths[0])
        if score > best_score:
            best, best_score = delimiter, score
    return best


def _key(header: str) -> str:
    return re.sub(r"[^0-9a-z]", "", header.strip().lower())


@dataclass(frozen=True, slots=True)
class FieldSpec:
    name: str
    label: str
    aliases: tuple[str, ...]
    required: bool = False


SKU_ALIASES = ("sku", "product", "product_id", "stock_code", "stockcode", "item", "variant_sku")

SALES_FIELDS = (
    FieldSpec("date", "date", ("date", "order_date", "invoice_date", "timestamp", "day", "week"), True),
    FieldSpec("sku", "SKU", SKU_ALIASES, True),
    FieldSpec("quantity", "quantity", ("quantity", "qty", "units", "units_sold"), True),
    FieldSpec("order_id", "order ID", ("order_id", "order", "invoice", "order_number")),
    FieldSpec("unit_price", "unit price", ("unit_price", "price")),
    FieldSpec("revenue", "revenue", ("revenue", "sales", "amount")),
    FieldSpec("stockout", "stockout flag", ("stockout", "out_of_stock")),
    FieldSpec("in_stock", "in-stock flag", ("in_stock",)),
)

CATALOG_FIELDS = (
    FieldSpec("sku", "SKU", SKU_ALIASES, True),
    FieldSpec("name", "name", ("name", "product_name", "title", "description")),
    FieldSpec("unit_cost", "unit cost", ("unit_cost", "cost")),
    FieldSpec("lead_time_weeks", "lead time in weeks", ("lead_time_weeks",)),
    FieldSpec("lead_time_days", "lead time in days", ("lead_time_days",)),
    FieldSpec("review_period_weeks", "review period", ("review_period_weeks",)),
    FieldSpec("service_level", "service level", ("service_level",)),
    FieldSpec("on_hand", "on hand", ("on_hand", "stock_on_hand", "quantity_on_hand")),
    FieldSpec("on_order", "on order", ("on_order",)),
    FieldSpec("on_order_eta", "on-order arrival date", ("on_order_eta",)),
    FieldSpec("moq", "minimum order quantity", ("moq", "min_order_qty", "minimum_order_quantity")),
    FieldSpec("pack_size", "pack size", ("pack_size", "case_pack")),
    FieldSpec("active", "active flag", ("active", "is_active")),
)


@dataclass(frozen=True, slots=True)
class Table:
    """The recognised columns of a file as text, one frame column per field, and their original headers."""

    frame: pd.DataFrame
    headers: dict[str, str]
    rows_read: int

    def has(self, name: str) -> bool:
        return name in self.headers


def _decode(data: bytes, issues: Issues) -> str | None:
    if not data.strip():
        issues.add("error", "empty_file", "The file is empty.")
        return None
    problem = text_problem(data, final=True)
    if problem is not None:
        issues.add("error", "not_text", problem)
        return None
    return data.removeprefix(codecs.BOM_UTF8).decode("utf-8")


def _map_columns(header: list[str], fields: tuple[FieldSpec, ...], issues: Issues) -> dict[str, int]:
    keys = [_key(name) for name in header]
    mapping: dict[str, int] = {}
    recognised: set[int] = set()
    for spec in fields:
        accepted = {_key(alias) for alias in spec.aliases}
        hits = [position for position, key in enumerate(keys) if key in accepted]
        recognised.update(hits)
        if len(hits) > 1:
            names = _names([header[position] for position in hits])
            issues.add(
                "error",
                "ambiguous_columns",
                f"Columns {names} all look like the {spec.label}. Keep one of them or rename the others.",
            )
        elif hits:
            mapping[spec.name] = hits[0]
        elif spec.required:
            issues.add(
                "error",
                "missing_column",
                f"No {spec.label} column was found. Accepted headers: {', '.join(spec.aliases)}.",
            )
    unused = [name for position, name in enumerate(header) if position not in recognised and name.strip()]
    customer = [name for name in unused if any(hint in _key(name) for hint in _CUSTOMER_HINTS)]
    if customer:
        issues.add(
            "info",
            "customer_data_dropped",
            f"Customer columns ({_names(customer)}) were dropped without being read; Almanac does not store "
            "customer data.",
        )
    others = [name for name in unused if name not in customer]
    if others:
        issues.add("info", "ignored_columns", f"Columns not used: {_names(others)}.")
    return mapping


def _names(names: list[str]) -> str:
    shown = ", ".join(_show(name) for name in names[:MAX_NAMES_SHOWN])
    more = len(names) - MAX_NAMES_SHOWN
    return shown + (f" and {more} more" if more > 0 else "")


def load_table(data: bytes, fields: tuple[FieldSpec, ...], issues: Issues) -> Table | None:
    """Decode, sniff and read the recognised columns of a CSV file as text, enforcing the size limits."""
    text = _decode(data, issues)
    if text is None:
        return None
    delimiter = sniff_delimiter(text)
    header = _read_header(text, delimiter, issues)
    if header is None:
        return None
    mapping = _map_columns(header, fields, issues)
    if issues.has_errors():
        return None
    frame = _read_columns(data, delimiter, header, mapping, issues)
    if frame is None:
        return None
    headers = {name: _clip(header[position].strip()) for name, position in mapping.items()}
    frame = _check_rows(frame, headers, issues)
    if frame is None:
        return None
    return Table(frame=frame, headers=headers, rows_read=len(frame))


def _read_header(text: str, delimiter: str, issues: Issues) -> list[str] | None:
    # Only the start of the file is read, and the header must end within it.
    start = io.StringIO(text[: MAX_HEADER_CHARS + 1])
    try:
        header = next(csv.reader(start, delimiter=delimiter))
    except (StopIteration, csv.Error):
        issues.add("error", "no_header", "The file has no header row.")
        return None
    if start.tell() > MAX_HEADER_CHARS:
        issues.add(
            "error",
            "header_too_long",
            f"The header row is longer than {MAX_HEADER_CHARS:,} characters. Check that the first row holds "
            "the column names.",
        )
        return None
    if len(header) > MAX_COLUMNS:
        issues.add(
            "error",
            "too_many_columns",
            f"The file has {len(header)} columns; at most {MAX_COLUMNS} are allowed.",
        )
        return None
    return header


def _read_columns(
    data: bytes, delimiter: str, header: list[str], mapping: dict[str, int], issues: Issues
) -> pd.DataFrame | None:
    """The mapped columns as text, one frame column per field name.

    Every row must have as many fields as the header: a row with more or fewer usually means a value holds
    the delimiter without quotes, and reading on would shift values into the wrong columns. Columns that
    are not mapped are skipped by the reader and never materialized.
    """
    positions = sorted(mapping.values())
    names = [f"c{position}" for position in range(len(header))]
    used = [names[position] for position in positions]
    malformed: list[tuple[int | None, int]] = []

    def on_invalid_row(row: Any) -> str:
        malformed.append((row.number, row.actual_columns))
        return "skip"

    try:
        arrow = pa_csv.read_csv(
            io.BytesIO(data.removeprefix(codecs.BOM_UTF8)),
            read_options=pa_csv.ReadOptions(
                skip_rows=1, column_names=names, use_threads=False, block_size=_ARROW_BLOCK_BYTES
            ),
            parse_options=pa_csv.ParseOptions(
                delimiter=delimiter, newlines_in_values=True, invalid_row_handler=on_invalid_row
            ),
            convert_options=pa_csv.ConvertOptions(
                column_types=dict.fromkeys(used, pa.string()),
                include_columns=used,
                strings_can_be_null=False,
                quoted_strings_can_be_null=False,
            ),
        )
    except pa.ArrowInvalid:
        issues.add(
            "error",
            "malformed_csv",
            "The file could not be read as CSV. Check that values containing the delimiter or quotes are "
            "enclosed in double quotes.",
        )
        return None
    if malformed:
        issues.add(
            "error",
            "wrong_field_count",
            f"Some rows do not have {len(header)} fields like the header. A value probably contains the "
            "delimiter without being enclosed in double quotes.",
            count=len(malformed),
            examples=[
                {"row": number, "message": f"{seen} fields"} for number, seen in malformed[:MAX_EXAMPLES]
            ],
        )
        return None
    frame: pd.DataFrame = arrow.to_pandas()
    by_position = {position: name for name, position in mapping.items()}
    frame.columns = pd.Index([by_position[position] for position in positions])
    return frame


def _check_rows(frame: pd.DataFrame, headers: dict[str, str], issues: Issues) -> pd.DataFrame | None:
    """Enforce the row and field limits and drop rows whose recognised fields are all blank."""
    if len(frame) > MAX_ROWS:
        issues.add("error", "too_many_rows", f"The file has more than {MAX_ROWS:,} rows. Split it by date.")
        return None
    blank_rows = frame.apply(_blank).all(axis=1)
    if blank_rows.any():
        issues.add("info", "blank_rows", "Blank rows were skipped.", count=int(blank_rows.sum()))
        frame = frame.loc[~blank_rows]
    if frame.empty:
        issues.add("error", "no_rows", "The file has a header but no data rows.")
        return None
    for name in frame.columns:
        lengths = frame[name].str.len()
        issues.add_rows(
            "error",
            "value_too_long",
            f"Some values in '{headers[name]}' are longer than {MAX_FIELD_CHARS:,} characters.",
            lengths > MAX_FIELD_CHARS,
            _describe_length(lengths),
        )
    return None if issues.has_errors() else frame


def _describe_length(lengths: pd.Series) -> Callable[[Any], str]:
    return lambda label: f"{int(lengths[label]):,} characters"


# --- typed values ---------------------------------------------------------------------------------


def _by_unique(raw: pd.Series, parse: Callable[[pd.Series], pd.DataFrame]) -> pd.DataFrame:
    """Apply ``parse`` to each distinct value once and spread the result back over the rows."""
    codes, uniques = pd.factorize(raw)
    parsed = parse(pd.Series(uniques, dtype=object).astype(str))
    spread = parsed.iloc[codes]
    spread.index = raw.index
    return spread


def _blank(raw: pd.Series) -> pd.Series:
    return raw.str.strip().eq("")


def report_missing(raw: pd.Series, issues: Issues, header: str) -> None:
    issues.add_rows(
        "error",
        "missing_value",
        f"Some rows have no value in '{header}', which is required.",
        _blank(raw),
        lambda label: "empty",
    )


def parse_codes(raw: pd.Series, issues: Issues, header: str) -> pd.Series:
    """SKU codes, trimmed. Overlong codes and codes with control or invisible characters are reported."""
    codes = raw.str.strip()
    issues.add_rows(
        "error",
        "invalid_sku",
        f"Some values in '{header}' are longer than {MAX_SKU_CHARS} characters.",
        codes.str.len() > MAX_SKU_CHARS,
        lambda label: _show(codes[label]),
    )
    issues.add_rows(
        "error",
        "invalid_sku",
        f"Some values in '{header}' contain control or invisible formatting characters.",
        _hidden(codes),
        lambda label: _show(codes[label].encode("unicode_escape").decode("ascii")),
    )
    return codes


def parse_numbers(
    raw: pd.Series,
    issues: Issues,
    header: str,
    *,
    low: float,
    high: float,
    low_inclusive: bool = True,
    integer: bool = False,
) -> pd.Series:
    """Numbers with '.' decimals, NaN where blank. Malformed and out-of-range values are reported."""

    def parse(values: pd.Series) -> pd.DataFrame:
        text = values.str.strip()
        well_formed = text.str.fullmatch(_NUMBER)
        numbers = pd.to_numeric(text.where(well_formed), errors="coerce").astype("float64")
        return pd.DataFrame({"value": numbers, "malformed": ~well_formed & text.ne("")})

    parsed = _by_unique(raw, parse)
    values = parsed["value"]
    issues.add_rows(
        "error",
        "invalid_number",
        f"Some values in '{header}' are not numbers. Use digits with '.' as the decimal separator and no "
        "thousands separators or currency symbols.",
        parsed["malformed"],
        lambda label: f"{_show(raw[label].strip())} is not a number",
    )
    below = values.lt(low) if low_inclusive else values.le(low)
    outside = below | values.gt(high)
    if integer:
        outside |= values.notna() & values.ne(values.round())
    kind = "a whole number" if integer else "a number"
    bound = "from" if low_inclusive else "above"
    issues.add_rows(
        "error",
        "out_of_range",
        f"Some values in '{header}' are out of range: each must be {kind} {bound} {low:g} up to {high:g}.",
        outside,
        lambda label: f"{_show(raw[label].strip())} is out of range",
    )
    return values.where(~outside)


def parse_booleans(raw: pd.Series, issues: Issues, header: str) -> pd.Series:
    """true/false, yes/no, y/n, t/f or 1/0 in any letter case; NA where blank."""
    text = raw.str.strip().str.lower()
    values = pd.Series(pd.NA, index=raw.index, dtype="boolean")
    values[text.isin(_TRUE)] = True
    values[text.isin(_FALSE)] = False
    issues.add_rows(
        "error",
        "invalid_boolean",
        f"Some values in '{header}' are not true or false (also accepted: yes/no, 1/0).",
        values.isna() & text.ne(""),
        lambda label: f"{_show(raw[label].strip())} is not true or false",
    )
    return values


def parse_dates(raw: pd.Series, issues: Issues, header: str) -> pd.Series:
    """Timestamps (naive wall time; a time-zone suffix is ignored), NaT where blank or invalid.

    Accepted: ISO 8601 (``2024-03-31``, ``2024-03-31T14:05:00Z``), year-first with ``/`` or ``.``,
    ``31/03/2024`` or ``03/31/2024`` when the column shows which comes first (some day above 12), and
    month names (``31 Mar 2024``, ``March 31, 2024``), each optionally followed by a time. Two-digit
    years are not accepted.
    """
    text = raw.str.strip()
    codes, uniques_array = pd.factorize(text)
    uniques = pd.Series(uniques_array, dtype=object).astype(str)
    parsed = _parse_unique_dates(uniques)
    values = pd.Series(parsed.stamps[codes], index=raw.index)
    unparsed = pd.Series(parsed.unparsed[codes], index=raw.index)
    recognised = pd.Series(parsed.recognised[codes], index=raw.index)
    held = pd.Series(parsed.held[codes], index=raw.index)
    if parsed.order_problem is not None:
        issues.add_rows(
            "error", "ambiguous_dates", parsed.order_problem, held, lambda label: _show(text[label])
        )
    issues.add_rows(
        "error",
        "invalid_date",
        f"Some values in '{header}' are not valid dates. Use YYYY-MM-DD, for example 2024-03-31.",
        unparsed & ~held,
        lambda label: (
            f"{_show(text[label])} is not a valid calendar date"
            if recognised[label]
            else f"{_show(text[label])} is not a date in a recognised format"
        ),
    )
    return values


@dataclass(frozen=True, slots=True)
class _DateParse:
    stamps: np.ndarray
    unparsed: np.ndarray
    recognised: np.ndarray
    held: np.ndarray
    order_problem: str | None


def _parse_unique_dates(values: pd.Series) -> _DateParse:
    n = len(values)
    nan = np.full(n, np.nan)
    year, month, day = nan.copy(), nan.copy(), nan.copy()
    hour, minute, second = np.zeros(n), np.zeros(n), np.zeros(n)
    first, second_part = nan.copy(), nan.copy()
    valid_time = np.ones(n, dtype=bool)
    matched = np.zeros(n, dtype=bool)
    empty = values.eq("").to_numpy()

    for kind, pattern in _DATE_PATTERNS:
        todo = np.flatnonzero(~matched & ~empty)
        if todo.size == 0:
            break
        found = values.iloc[todo].str.extract(pattern)
        hit = found["y"].notna().to_numpy()
        if not hit.any():
            continue
        rows, parts = todo[hit], found.loc[hit]
        matched[rows] = True
        year[rows] = parts["y"].astype(float)
        if kind == "numeric":
            first[rows] = parts["a"].astype(float)
            second_part[rows] = parts["b"].astype(float)
        elif kind == "ymd":
            month[rows] = parts["m"].astype(float)
            day[rows] = parts["d"].astype(float)
        else:
            month[rows] = parts["mon"].str.lower().map(_MONTHS).astype(float)
            day[rows] = parts["d"].astype(float)
        h = parts["H"].astype(float).fillna(0).to_numpy()
        ampm = parts["ampm"].fillna("").str.lower().str.replace(".", "", regex=False).to_numpy(dtype=str)
        twelve_hour = ampm != ""
        valid_time[rows] = ~twelve_hour | ((h >= 1) & (h <= 12))
        h = np.where(twelve_hour, h % 12 + np.where(ampm == "pm", 12, 0), h)
        hour[rows] = h
        minute[rows] = parts["M"].astype(float).fillna(0).to_numpy()
        second[rows] = parts["S"].astype(float).fillna(0).to_numpy()

    held, order_problem = _resolve_day_month_order(first, second_part, day, month)
    complete = (
        matched
        & ~held
        & ~np.isnan(month)
        & ~np.isnan(day)
        & valid_time
        & (year >= 1900)
        & (year <= 2100)
        & (hour <= 23)
        & (minute <= 59)
        & (second <= 59)
    )
    stamps = np.full(n, np.datetime64("NaT"), dtype="datetime64[ns]")
    if complete.any():
        parts_frame = pd.DataFrame(
            {
                "year": year[complete],
                "month": month[complete],
                "day": day[complete],
                "hour": hour[complete],
                "minute": minute[complete],
                "second": second[complete],
            }
        ).astype("int64")
        stamps[complete] = pd.to_datetime(parts_frame, errors="coerce").to_numpy(dtype="datetime64[ns]")
    unparsed = ~empty & np.isnat(stamps)
    return _DateParse(stamps, unparsed, matched, held & ~empty, order_problem)


def _resolve_day_month_order(
    first: np.ndarray, second: np.ndarray, day: np.ndarray, month: np.ndarray
) -> tuple[np.ndarray, str | None]:
    """Decide for the whole column whether all-numeric dates (``a/b/yyyy``) are day-first or month-first,
    and fill ``day`` and ``month`` in place. Returns the rows held back and the problem when no single
    reading is possible."""
    numeric = ~np.isnan(first)
    held = np.zeros(len(first), dtype=bool)
    if not numeric.any():
        return held, None
    a, b = first[numeric], second[numeric]
    day_first, month_first = bool((a > 12).any()), bool((b > 12).any())
    if day_first and month_first:
        return numeric, (
            "The file mixes day-first dates (such as 31/03/2024) and month-first dates (such as "
            "03/31/2024). Use one order, preferably YYYY-MM-DD."
        )
    if not day_first and not month_first and bool((a != b).any()):
        return numeric, (
            "Dates such as 03/04/2024 could be read day-first or month-first, and no date in the file "
            "settles it. Use YYYY-MM-DD dates."
        )
    day[numeric], month[numeric] = (a, b) if day_first or not month_first else (b, a)
    return held, None


# --- sales ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SalesResult:
    """A parsed sales file. ``daily`` has one row per SKU and day: ``sku``, ``day`` (datetime64, midnight),
    ``quantity`` (non-negative), ``revenue`` (NaN when unknown) and ``stockout``."""

    ok: bool
    report: dict[str, Any]
    daily: pd.DataFrame
    layout: Layout | None
    rows_read: int
    date_from: date | None
    date_to: date | None
    errors: tuple[str, ...]


_EMPTY_DAILY = pd.DataFrame(
    {
        "sku": pd.Series(dtype=str),
        "day": pd.Series(dtype="datetime64[ns]"),
        "quantity": pd.Series(dtype="float64"),
        "revenue": pd.Series(dtype="float64"),
        "stockout": pd.Series(dtype=bool),
    }
)


def _failed_sales(issues: Issues, *, rows_read: int, layout: Layout | None = None) -> SalesResult:
    report: dict[str, Any] = {
        "layout": layout,
        "rows_read": rows_read,
        "rows_used": 0,
        "skus": 0,
        "date_from": None,
        "date_to": None,
        "weeks_complete": 0,
        "cleaning": {},
        "notes": [],
        "issues": issues.as_list(),
    }
    return SalesResult(
        ok=False,
        report=report,
        daily=_EMPTY_DAILY,
        layout=layout,
        rows_read=rows_read,
        date_from=None,
        date_to=None,
        errors=tuple(issue.message for issue in issues.errors),
    )


@dataclass(frozen=True, slots=True)
class _SalesColumns:
    sku: pd.Series
    stamps: pd.Series
    quantity: pd.Series
    order_id: pd.Series | None
    unit_price: pd.Series | None
    revenue: pd.Series | None
    stockout: pd.Series


def parse_sales(data: bytes) -> SalesResult:
    """Parse and validate a sales file and turn it into daily demand per SKU."""
    issues = Issues()
    table = load_table(data, SALES_FIELDS, issues)
    if table is None:
        return _failed_sales(issues, rows_read=0)
    columns = _parse_sales_columns(table, issues)
    if issues.has_errors():
        return _failed_sales(issues, rows_read=table.rows_read)

    day = columns.stamps.dt.normalize()
    layout = _detect_layout(table, columns.sku, day, issues)
    if issues.has_errors():
        return _failed_sales(issues, rows_read=table.rows_read, layout=layout)
    if layout == ORDER_LINES:
        daily, rows_used, cleaning, notes = _clean_lines(columns, issues)
    else:
        daily, rows_used = _totals(columns, day, issues)
        cleaning, notes = {}, []

    date_from, date_to = day.min(), day.max()
    if layout == WEEKLY_TOTALS:
        date_from = date_from - pd.Timedelta(days=date_from.weekday())
        date_to = date_to - pd.Timedelta(days=date_to.weekday()) + pd.Timedelta(days=6)
        issues.add(
            "info",
            "weekly_totals",
            "Weekly totals: each total counts in the Monday-to-Sunday week that contains its date.",
        )
    if daily.empty:
        issues.add("error", "no_demand", "No rows with positive demand remain after cleaning.")
    too_big = daily["quantity"].round(3) >= MAX_DAILY_QUANTITY
    if too_big.any():
        issues.add(
            "error",
            "out_of_range",
            f"Some daily totals are {MAX_DAILY_QUANTITY:,.0f} units or more, which cannot be stored.",
            count=int(too_big.sum()),
        )
    too_much = daily["revenue"].abs().round(2) >= MAX_DAILY_REVENUE
    if too_much.any():
        issues.add(
            "error",
            "out_of_range",
            f"Some daily revenue totals are {MAX_DAILY_REVENUE:,.0f} or more, which cannot be stored. "
            "Check the quantities and prices.",
            count=int(too_much.sum()),
        )
    if issues.has_errors():
        return _failed_sales(issues, rows_read=table.rows_read, layout=layout)

    first, last = date_from.date(), date_to.date()
    report = {
        "layout": layout,
        "rows_read": table.rows_read,
        "rows_used": rows_used,
        "skus": int(daily["sku"].nunique()),
        "date_from": first.isoformat(),
        "date_to": last.isoformat(),
        "weeks_complete": complete_weeks(first, last),
        "cleaning": cleaning,
        "notes": notes,
        "issues": issues.as_list(),
    }
    return SalesResult(
        ok=True,
        report=report,
        daily=daily.reset_index(drop=True),
        layout=layout,
        rows_read=table.rows_read,
        date_from=first,
        date_to=last,
        errors=(),
    )


def _parse_sales_columns(table: Table, issues: Issues) -> _SalesColumns:
    frame, headers = table.frame, table.headers
    for name in ("date", "sku", "quantity"):
        report_missing(frame[name], issues, headers[name])

    def money(name: str) -> pd.Series | None:
        if not table.has(name):
            return None
        return parse_numbers(frame[name], issues, headers[name], low=-MAX_MONEY, high=MAX_MONEY)

    stockout = pd.Series(False, index=frame.index)
    if table.has("stockout") and table.has("in_stock"):
        issues.add(
            "error",
            "ambiguous_columns",
            f"Use either '{headers['stockout']}' or '{headers['in_stock']}' for stockouts, not both.",
        )
    elif table.has("stockout"):
        stockout = parse_booleans(frame["stockout"], issues, headers["stockout"]).fillna(False).astype(bool)
    elif table.has("in_stock"):
        stockout = ~parse_booleans(frame["in_stock"], issues, headers["in_stock"]).fillna(True).astype(bool)
    return _SalesColumns(
        sku=parse_codes(frame["sku"], issues, headers["sku"]),
        stamps=parse_dates(frame["date"], issues, headers["date"]),
        quantity=parse_numbers(
            frame["quantity"], issues, headers["quantity"], low=-MAX_QUANTITY, high=MAX_QUANTITY
        ),
        order_id=frame["order_id"].str.strip() if table.has("order_id") else None,
        unit_price=money("unit_price"),
        revenue=money("revenue"),
        stockout=stockout,
    )


def complete_weeks(first: date, last: date) -> int:
    """Number of Monday-to-Sunday weeks that lie entirely within [first, last]."""
    first_monday = first.toordinal() + (7 - first.weekday()) % 7
    last_sunday = last.toordinal() - (last.weekday() + 1) % 7
    return max(0, (last_sunday - first_monday + 1) // 7)


def _detect_layout(table: Table, sku: pd.Series, day: pd.Series, issues: Issues) -> Layout:
    """Order lines when there is an order ID or a SKU appears twice on one day; weekly totals when every
    date falls on the same weekday (at least three dates, or a header named 'week'); else daily totals."""
    if table.has("order_id") or pd.DataFrame({"sku": sku, "day": day}).duplicated().any():
        return ORDER_LINES
    weekdays = pd.Series(day.unique()).dt.weekday
    named_week = _key(table.headers["date"]) == "week"
    one_weekday = weekdays.nunique() == 1
    if named_week and not one_weekday:
        issues.add(
            "error",
            "irregular_weeks",
            f"The '{table.headers['date']}' column holds weekly totals, so every date must fall on the same "
            "weekday (for example every Monday).",
        )
    if one_weekday and (named_week or len(weekdays) >= 3):
        return WEEKLY_TOTALS
    return DAILY_TOTALS


def _clean_lines(
    columns: _SalesColumns, issues: Issues
) -> tuple[pd.DataFrame, int, dict[str, int], list[str]]:
    sku, stamps, quantity = columns.sku, columns.stamps, columns.quantity
    lines = pd.DataFrame({"sku": sku, "timestamp": stamps, "quantity": quantity})
    if columns.order_id is None:
        # Without order IDs a repeated sale cannot be told from a duplicated row, so every line is kept:
        # a distinct key per line stops the duplicate rule from removing real sales.
        lines["order_id"] = sku.index.astype(str)
        issues.add(
            "info",
            "no_order_ids",
            "The file has no order ID column, so identical lines were all kept as separate sales.",
        )
    else:
        lines["order_id"] = columns.order_id
    if columns.unit_price is not None:
        lines["unit_price"] = columns.unit_price
    elif columns.revenue is not None:
        lines["unit_price"] = (columns.revenue / quantity).where(quantity.ne(0))
    daily, cleaning = clean_order_lines(lines)
    daily = daily.rename(columns={SERIES: "sku", "date": "day"})
    if "revenue" not in daily.columns:
        daily["revenue"] = np.nan
    daily = _with_stockouts(daily[["sku", "day", "quantity", "revenue"]], sku, stamps, columns.stockout)

    rules = dict(cleaning.rules)
    removed = sum(
        rules.get(rule, 0)
        for rule in (
            "missing_required",
            "duplicate_lines",
            "non_product_codes",
            "invalid_unit_price",
            "negative_lines_netted",
            "negative_lines_unmatched",
            "sale_lines_fully_netted",
        )
    )
    return daily, cleaning.input_rows - removed, rules, list(cleaning.notes)


def _with_stockouts(
    daily: pd.DataFrame, sku: pd.Series, stamps: pd.Series, stockout: pd.Series
) -> pd.DataFrame:
    """Mark the SKU-days flagged as out of stock on any line. Cleaning may have changed the letter case of
    a code, so flags are matched by case-folded code; flags of SKUs with no demand left are dropped."""
    daily = daily.assign(stockout=False)
    if not stockout.any():
        return daily
    flagged = pd.DataFrame(
        {"key": sku[stockout].str.casefold(), "day": stamps[stockout].dt.normalize()}
    ).drop_duplicates()
    codes = pd.Series(daily["sku"].unique())
    canonical = pd.Series(codes.to_numpy(), index=codes.str.casefold())
    flagged = flagged.loc[flagged["key"].isin(canonical.index)]
    flagged = flagged.assign(sku=flagged["key"].map(canonical), stockout=True).drop(columns="key")
    merged = daily.drop(columns="stockout").merge(flagged, on=["sku", "day"], how="outer")
    merged["quantity"] = merged["quantity"].fillna(0.0)
    merged["stockout"] = merged["stockout"].fillna(False).astype(bool)
    return merged.sort_values(["sku", "day"]).reset_index(drop=True)


def _totals(columns: _SalesColumns, day: pd.Series, issues: Issues) -> tuple[pd.DataFrame, int]:
    quantity, revenue, unit_price = columns.quantity, columns.revenue, columns.unit_price
    negative = quantity < 0
    issues.add_rows(
        "warning",
        "negative_quantity",
        "Some totals are negative (more returned than sold). Demand cannot be negative, so they count as "
        "zero.",
        negative,
        lambda label: f"{quantity[label]:g} counted as 0",
    )
    if revenue is None and unit_price is not None:
        revenue = unit_price * quantity
    amount = revenue.where(~negative) if revenue is not None else pd.Series(np.nan, index=quantity.index)
    daily = pd.DataFrame(
        {
            "sku": columns.sku,
            "day": day,
            "quantity": quantity.clip(lower=0.0),
            "revenue": amount.astype("float64"),
            "stockout": columns.stockout,
        }
    )
    keep = daily["quantity"].gt(0) | daily["stockout"]
    return daily.loc[keep].sort_values(["sku", "day"]), int(keep.sum())


# --- catalogue ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CatalogResult:
    """A parsed catalogue. ``records`` has ``code`` and one column per field in ``fields``; a blank cell is
    missing (NaN or NA) and leaves the stored value unchanged."""

    ok: bool
    rows_read: int
    records: pd.DataFrame
    fields: tuple[str, ...]
    issues: list[dict[str, Any]]
    errors: tuple[str, ...]


CATALOG_COLUMNS = (
    "name",
    "unit_cost",
    "lead_time_weeks",
    "review_period_weeks",
    "service_level",
    "on_hand",
    "on_order",
    "on_order_eta",
    "moq",
    "pack_size",
    "active",
)


def parse_catalog(data: bytes) -> CatalogResult:
    """Parse and validate a product catalogue."""
    issues = Issues()
    table = load_table(data, CATALOG_FIELDS, issues)
    if table is None:
        return _catalog_result(issues, 0, pd.DataFrame({"code": pd.Series(dtype=str)}), ())
    frame, headers = table.frame, table.headers
    report_missing(frame["sku"], issues, headers["sku"])
    codes = parse_codes(frame["sku"], issues, headers["sku"])
    repeated = codes.duplicated(keep=False) & codes.ne("")
    issues.add_rows(
        "error",
        "duplicate_sku",
        f"Some SKUs appear on more than one row in '{headers['sku']}'. Keep one row per SKU.",
        repeated,
        lambda label: f"{_show(codes[label])} is repeated",
    )
    records = pd.DataFrame({"code": codes})

    def number(
        name: str, *, low: float, high: float, low_inclusive: bool = True, integer: bool = False
    ) -> None:
        if table.has(name):
            records[name] = parse_numbers(
                frame[name],
                issues,
                headers[name],
                low=low,
                high=high,
                low_inclusive=low_inclusive,
                integer=integer,
            )

    if table.has("name"):
        names = frame["name"].str.strip()
        issues.add_rows(
            "error",
            "invalid_name",
            f"Some values in '{headers['name']}' are longer than {MAX_NAME_CHARS} characters.",
            names.str.len() > MAX_NAME_CHARS,
            lambda label: f"{len(names[label])} characters",
        )
        issues.add_rows(
            "error",
            "invalid_name",
            f"Some values in '{headers['name']}' contain control or invisible formatting characters.",
            _hidden(names),
            lambda label: _show(names[label].encode("unicode_escape").decode("ascii")),
        )
        records["name"] = names.mask(names.eq(""))
    number("unit_cost", low=0, high=MAX_UNIT_COST)
    number("lead_time_weeks", low=0, high=52, integer=True)
    number("review_period_weeks", low=1, high=12, integer=True)
    number("on_hand", low=0, high=MAX_STOCK)
    number("on_order", low=0, high=MAX_STOCK)
    number("moq", low=0, high=MAX_ORDER_MULTIPLE)
    number("pack_size", low=0, high=MAX_ORDER_MULTIPLE, low_inclusive=False)
    if table.has("lead_time_weeks") and table.has("lead_time_days"):
        issues.add(
            "error",
            "ambiguous_columns",
            f"Use either '{headers['lead_time_weeks']}' or '{headers['lead_time_days']}', not both.",
        )
    elif table.has("lead_time_days"):
        days = parse_numbers(
            frame["lead_time_days"], issues, headers["lead_time_days"], low=0, high=364, integer=True
        )
        records["lead_time_weeks"] = np.ceil(days / 7)
        rounded = days.notna() & days.mod(7).ne(0)
        if rounded.any():
            issues.add(
                "info",
                "lead_time_rounded",
                "Lead times in days were rounded up to whole weeks.",
                count=int(rounded.sum()),
            )
    if table.has("service_level"):
        level = parse_numbers(frame["service_level"], issues, headers["service_level"], low=0, high=100)
        as_fraction = level.where(level.between(0.5, 0.999)).fillna(
            level.where(level.between(50, 99.9)) / 100
        )
        issues.add_rows(
            "error",
            "out_of_range",
            f"Some values in '{headers['service_level']}' are not service levels: use 0.5 to 0.999 or 50 to "
            "99.9 (percent).",
            level.notna() & as_fraction.isna(),
            lambda label: f"{_show(str(frame.at[label, 'service_level']).strip())} is out of range",
        )
        records["service_level"] = as_fraction.round(3)
    if table.has("on_order_eta"):
        records["on_order_eta"] = parse_dates(
            frame["on_order_eta"], issues, headers["on_order_eta"]
        ).dt.normalize()
    if table.has("active"):
        records["active"] = parse_booleans(frame["active"], issues, headers["active"])
    for name in ("lead_time_weeks", "review_period_weeks"):
        if name in records.columns:
            records[name] = records[name].round().astype("Int64")
    fields = tuple(name for name in CATALOG_COLUMNS if name in records.columns)
    return _catalog_result(issues, table.rows_read, records, fields)


def _catalog_result(
    issues: Issues, rows_read: int, records: pd.DataFrame, fields: tuple[str, ...]
) -> CatalogResult:
    return CatalogResult(
        ok=not issues.has_errors(),
        rows_read=rows_read,
        records=records.reset_index(drop=True),
        fields=fields,
        issues=issues.as_list(),
        errors=tuple(issue.message for issue in issues.errors),
    )
