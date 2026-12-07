from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from almanac import csvsafe


def _parse(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))


@pytest.mark.parametrize(
    "text",
    [
        '=HYPERLINK("http://evil.example","x")',
        "+1+cmd|' /C calc'!A0",
        "-2+3",
        "@SUM(A1:A2)",
        "\t=1+1",
        "\r=1+1",
    ],
)
def test_text_that_a_spreadsheet_would_evaluate_gets_a_leading_quote(text: str) -> None:
    assert csvsafe.cell(text) == "'" + text
    out = io.BytesIO()
    csvsafe.write_csv(out, ["name"], [[text]])
    assert _parse(out.getvalue())[1] == ["'" + text]


@pytest.mark.parametrize("text", ["plain", "a=b", " =1", "'already", "", "Ünïcødé ☃"])
def test_other_text_is_unchanged(text: str) -> None:
    assert csvsafe.cell(text) == text


def test_typed_values_are_formatted_and_not_prefixed() -> None:
    row_id = uuid.uuid4()
    values = [
        None,
        True,
        False,
        -3,
        -1.5,
        Decimal("-2.500"),
        date(2026, 1, 5),
        datetime(2026, 1, 5, 12, 30, tzinfo=UTC),
        row_id,
    ]
    assert [csvsafe.cell(v) for v in values] == [
        "",
        "true",
        "false",
        "-3",
        "-1.5",
        "-2.500",
        "2026-01-05",
        "2026-01-05T12:30:00+00:00",
        str(row_id),
    ]


def test_structures_are_compact_json_and_strings_inside_them_cannot_lead_a_cell() -> None:
    assert csvsafe.cell({"b": 1, "a": "=x"}) == '{"a":"=x","b":1}'
    assert csvsafe.cell([0.1, 0.9]) == "[0.1,0.9]"


def test_header_and_quoting_round_trip_through_a_csv_reader() -> None:
    rows = [["A,1", 'say "hi"', "line\nbreak"], ["=evil", 2, None]]
    data = b"".join(csvsafe.iter_csv(["sku", "name", "note"], rows))
    assert data.startswith(b"sku,name,note\r\n")
    assert _parse(data) == [
        ["sku", "name", "note"],
        ["A,1", 'say "hi"', "line\nbreak"],
        ["'=evil", "2", ""],
    ]


def test_large_outputs_are_yielded_in_chunks() -> None:
    rows = ([f"SKU-{i}", "x" * 100] for i in range(5_000))
    chunks = list(csvsafe.iter_csv(["sku", "pad"], rows))
    assert len(chunks) > 1
    parsed = _parse(b"".join(chunks))
    assert len(parsed) == 5_001
    assert parsed[-1] == ["SKU-4999", "x" * 100]


def test_header_only_when_there_are_no_rows() -> None:
    assert b"".join(csvsafe.iter_csv(["a", "b"], [])) == b"a,b\r\n"
