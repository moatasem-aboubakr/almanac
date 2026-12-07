"""Parsing and validation of uploaded CSV files (pure functions, no database)."""

from __future__ import annotations

import codecs
from datetime import date

import pandas as pd
import pytest

from almanac.services import ingest


def issue(result_issues: list[dict[str, object]], code: str) -> dict[str, object]:
    found = [item for item in result_issues if item["code"] == code]
    assert found, f"no {code!r} issue in {[i['code'] for i in result_issues]}"
    return found[0]


def codes(result_issues: list[dict[str, object]]) -> set[object]:
    return {item["code"] for item in result_issues}


def demand(result: ingest.SalesResult) -> dict[tuple[str, str], float]:
    return {
        (row.sku, row.day.date().isoformat()): row.quantity for row in result.daily.itertuples(index=False)
    }


# --- text, delimiters and structure ---------------------------------------------------------------


def test_bom_and_semicolons_are_accepted() -> None:
    data = codecs.BOM_UTF8 + b"Date;SKU;Qty\n2024-01-01;A-1;3\n2024-01-02;A-1;4.5\n"
    result = ingest.parse_sales(data)
    assert result.ok, result.report["issues"]
    assert result.layout == ingest.DAILY_TOTALS
    assert demand(result) == {("A-1", "2024-01-01"): 3.0, ("A-1", "2024-01-02"): 4.5}


def test_tab_delimiter_and_quoted_fields_with_delimiters_quotes_and_newlines() -> None:
    data = (
        b"order_id,sku,description,date,quantity,price\n"
        b'1,"A,1","plain",2024-01-01,2,1.50\n'
        b'2,"B ""big""","two\nlines, and a comma",2024-01-01,1,2\n'
        b"3,C,,2024-01-02,1,2\n"
    )
    result = ingest.parse_sales(data)
    assert result.ok, result.report["issues"]
    assert set(result.daily["sku"]) == {"A,1", 'B "big"', "C"}
    assert result.rows_read == 3
    tabbed = ingest.parse_sales(b"date\tsku\tqty\n2024-01-01\tA\t1\n")
    assert tabbed.ok
    assert demand(tabbed) == {("A", "2024-01-01"): 1.0}


def test_sku_codes_with_control_characters_are_rejected() -> None:
    result = ingest.parse_sales(b'date,sku,qty\n2024-01-01,"C\nD",1\n')
    assert not result.ok
    assert issue(result.report["issues"], "invalid_sku")["count"] == 1


def test_sniffer_prefers_the_delimiter_that_splits_the_header() -> None:
    assert ingest.sniff_delimiter("date;sku;qty\n2024-01-01;A;1,5\n") == ";"
    assert ingest.sniff_delimiter("date,sku,note\n2024-01-01,A,a;b\n") == ","
    assert ingest.sniff_delimiter("date\tsku\n2024-01-01\tA\n") == "\t"


def test_empty_file_and_whitespace_only_file() -> None:
    for data in (b"", b"\n\n  \n"):
        result = ingest.parse_sales(data)
        assert not result.ok
        assert codes(result.report["issues"]) == {"empty_file"}


def test_header_only_file() -> None:
    result = ingest.parse_sales(b"date,sku,quantity\n")
    assert not result.ok
    assert codes(result.report["issues"]) == {"no_rows"}
    assert result.report["rows_read"] == 0


def test_more_than_64_columns_is_rejected() -> None:
    header = ",".join(["date", "sku", "qty", *(f"extra{i}" for i in range(62))])
    result = ingest.parse_sales(f"{header}\n".encode())
    assert not result.ok
    assert "65 columns" in str(issue(result.report["issues"], "too_many_columns")["message"])


def test_binary_and_non_utf8_files_are_rejected() -> None:
    png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    assert "binary" in str(ingest.text_problem(png, final=True))
    utf16 = "date,sku,qty\n".encode("utf-16")
    assert "UTF-16" in str(ingest.text_problem(utf16, final=True))
    latin1 = "date,sku,qty\n2024-01-01,Café,1\n".encode("latin-1")
    message = ingest.text_problem(latin1, final=True)
    assert message is not None
    assert "position 27" in message
    result = ingest.parse_sales(png)
    assert codes(result.report["issues"]) == {"not_text"}


def test_a_multibyte_character_cut_by_the_sniff_window_is_not_an_error() -> None:
    head = "sku\nCafé".encode()[:-1]
    assert ingest.text_problem(head, final=False) is None
    assert ingest.text_problem(head, final=True) is not None


def test_rows_with_the_wrong_number_of_fields_fail_with_their_row_numbers() -> None:
    result = ingest.parse_sales(b"date,sku,qty\n2024-01-01,A,1\n2024-01-02,A,1,5\n2024-01-03,B\n")
    assert not result.ok
    found = issue(result.report["issues"], "wrong_field_count")
    assert found["count"] == 2
    assert found["examples"] == [{"row": 3, "message": "4 fields"}, {"row": 4, "message": "2 fields"}]


def test_missing_required_columns_list_the_accepted_headers() -> None:
    result = ingest.parse_sales(b"when,product,units\n2024-01-01,A,1\n")
    assert not result.ok
    found = issue(result.report["issues"], "missing_column")
    assert "date" in str(found["message"])
    assert "order_date" in str(found["message"])
    assert result.daily.empty


def test_two_columns_for_one_field_are_ambiguous() -> None:
    result = ingest.parse_sales(b"date,sku,qty,quantity\n2024-01-01,A,1,1\n")
    assert codes(result.report["issues"]) == {"ambiguous_columns"}


def test_headers_match_case_and_punctuation_insensitively() -> None:
    result = ingest.parse_sales(b"Invoice Date,Stock-Code,QTY\n2024-01-01,A,1\n")
    assert result.ok, result.report["issues"]


def test_customer_columns_are_dropped_and_reported() -> None:
    data = b"date,sku,qty,Customer ID,customer_email\n2024-01-01,A,1,12345,someone@example.com\n"
    result = ingest.parse_sales(data)
    assert result.ok
    found = issue(result.report["issues"], "customer_data_dropped")
    assert "Customer ID" in str(found["message"])
    assert list(result.daily.columns) == ["sku", "day", "quantity", "revenue", "stockout"]
    assert "12345" not in result.daily.to_csv()


def test_too_many_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest, "MAX_ROWS", 3)
    rows = "".join(f"2024-01-0{d},A,1\n" for d in range(1, 5))
    result = ingest.parse_sales(f"date,sku,qty\n{rows}".encode())
    assert codes(result.report["issues"]) == {"too_many_rows"}


def test_overlong_values_are_rejected() -> None:
    long_value = "x" * (ingest.MAX_FIELD_CHARS + 1)
    result = ingest.parse_sales(f"date,sku,qty\n2024-01-01,{long_value},1\n".encode())
    found = issue(result.report["issues"], "value_too_long")
    assert found["examples"] == [{"row": 2, "message": "1,001 characters"}]
    result = ingest.parse_sales(f"date,sku,qty\n2024-01-01,{'S' * 65},1\n".encode())
    assert codes(result.report["issues"]) == {"invalid_sku"}


def test_blank_rows_are_skipped_and_do_not_count() -> None:
    result = ingest.parse_sales(b"date,sku,qty\n2024-01-01,A,1\n,,\n2024-01-02,A,2\n")
    assert result.ok
    assert result.rows_read == 2
    assert issue(result.report["issues"], "blank_rows")["count"] == 1


# --- typed values ---------------------------------------------------------------------------------


def test_bad_dates_are_reported_with_rows_and_reasons() -> None:
    data = b"date,sku,qty\n2024-01-01,A,1\n2024-02-30,A,1\nyesterday,A,1\n,A,1\n24-01-05,A,1\n"
    result = ingest.parse_sales(data)
    assert not result.ok
    invalid = issue(result.report["issues"], "invalid_date")
    assert invalid["count"] == 3
    assert invalid["examples"] == [
        {"row": 3, "message": "'2024-02-30' is not a valid calendar date"},
        {"row": 4, "message": "'yesterday' is not a date in a recognised format"},
        {"row": 6, "message": "'24-01-05' is not a date in a recognised format"},
    ]
    assert issue(result.report["issues"], "missing_value")["examples"] == [{"row": 5, "message": "empty"}]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2024-03-31", "2024-03-31 00:00:00"),
        ("2024-03-31T14:05:09Z", "2024-03-31 14:05:09"),
        ("2024-03-31 14:05+02:00", "2024-03-31 14:05:00"),
        ("2024/3/31", "2024-03-31 00:00:00"),
        ("31 Mar 2024", "2024-03-31 00:00:00"),
        ("31-March-2024 9:30", "2024-03-31 09:30:00"),
        ("Mar 31 2024", "2024-03-31 00:00:00"),
        ("2024-03-31 12:15 AM", "2024-03-31 00:15:00"),
        ("2024-03-31 1:15 pm", "2024-03-31 13:15:00"),
    ],
)
def test_accepted_date_formats(text: str, expected: str) -> None:
    issues = ingest.Issues()
    parsed = ingest.parse_dates(pd.Series([text]), issues, "date")
    assert not issues.items
    assert str(parsed.iloc[0]) == expected


def test_numeric_dates_follow_the_order_the_column_proves() -> None:
    issues = ingest.Issues()
    day_first = ingest.parse_dates(pd.Series(["13/04/2024", "03/04/2024", "05/05/2024"]), issues, "d")
    assert [str(v.date()) for v in day_first] == ["2024-04-13", "2024-04-03", "2024-05-05"]
    month_first = ingest.parse_dates(pd.Series(["04/13/2024", "03/04/2024"]), issues, "d")
    assert [str(v.date()) for v in month_first] == ["2024-04-13", "2024-03-04"]
    same = ingest.parse_dates(pd.Series(["01.01.2024", "07.07.2024"]), issues, "d")
    assert [str(v.date()) for v in same] == ["2024-01-01", "2024-07-07"]
    assert not issues.items


def test_ambiguous_and_mixed_numeric_dates_are_rejected() -> None:
    ambiguous = ingest.parse_sales(b"date,sku,qty\n03/04/2024,A,1\n05/06/2024,A,1\n2024-01-01,A,1\n")
    found = issue(ambiguous.report["issues"], "ambiguous_dates")
    assert found["count"] == 2
    assert "invalid_date" not in codes(ambiguous.report["issues"])
    mixed = ingest.parse_sales(b"date,sku,qty\n13/04/2024,A,1\n04/14/2024,A,1\n")
    assert "mixes day-first" in str(issue(mixed.report["issues"], "ambiguous_dates")["message"])


def test_numbers_must_use_a_dot_and_no_separators() -> None:
    data = b'date;sku;qty;price\n2024-01-01;A;1,5;2\n2024-01-02;A;1;"1,000.00"\n2024-01-03;A;2;$3\n'
    result = ingest.parse_sales(data)
    invalid = [item for item in result.report["issues"] if item["code"] == "invalid_number"]
    assert [item["count"] for item in invalid] == [1, 2]
    assert invalid[0]["examples"] == [{"row": 2, "message": "'1,5' is not a number"}]


def test_quantities_out_of_range_are_rejected() -> None:
    result = ingest.parse_sales(b"date,sku,qty\n2024-01-01,A,2000000000\n")
    assert codes(result.report["issues"]) == {"out_of_range"}


# --- layouts --------------------------------------------------------------------------------------


def test_order_lines_net_cancellations_and_drop_duplicates_and_non_products() -> None:
    data = (
        b"invoice,stock_code,invoice_date,quantity,price\n"
        b"1,A,2024-01-01 10:00,5,2.5\n"
        b"1,A,2024-01-01 10:00,5,2.5\n"
        b"C2,A,2024-01-03 09:00,-2,2.5\n"
        b"3,POST,2024-01-03 09:00,1,18\n"
        b"4,B,2024-01-08 12:00,1,4\n"
    )
    result = ingest.parse_sales(data)
    assert result.ok, result.report["issues"]
    assert result.layout == ingest.ORDER_LINES
    assert demand(result) == {("A", "2024-01-01"): 3.0, ("B", "2024-01-08"): 1.0}
    cleaning = result.report["cleaning"]
    assert cleaning["duplicate_lines"] == 1
    assert cleaning["negative_lines_netted"] == 1
    assert cleaning["non_product_codes"] == 1
    assert result.report["rows_used"] == 2
    revenue = dict(zip(result.daily["sku"], result.daily["revenue"], strict=True))
    assert revenue == {"A": 7.5, "B": 4.0}
    assert (result.date_from, result.date_to) == (date(2024, 1, 1), date(2024, 1, 8))


def test_repeated_sku_days_without_order_ids_are_order_lines_and_all_kept() -> None:
    result = ingest.parse_sales(b"date,sku,qty\n2024-01-01,A,1\n2024-01-01,A,1\n2024-01-02,A,-1\n")
    assert result.ok
    assert result.layout == ingest.ORDER_LINES
    assert demand(result) == {("A", "2024-01-01"): 1.0}
    assert result.report["cleaning"]["duplicate_lines"] == 0
    assert "no_order_ids" in codes(result.report["issues"])


def test_negative_daily_totals_count_as_zero_with_a_warning() -> None:
    result = ingest.parse_sales(b"date,sku,qty,revenue\n2024-01-01,A,3,30\n2024-01-02,A,-2,-20\n")
    assert result.ok
    assert demand(result) == {("A", "2024-01-01"): 3.0}
    found = issue(result.report["issues"], "negative_quantity")
    assert found["severity"] == "warning"
    assert found["examples"] == [{"row": 3, "message": "-2 counted as 0"}]
    assert result.report["rows_used"] == 1


def test_weekly_totals_cover_whole_weeks() -> None:
    result = ingest.parse_sales(b"week,sku,units\n2024-01-01,A,7\n2024-01-08,A,0\n2024-01-15,A,3\n")
    assert result.ok
    assert result.layout == ingest.WEEKLY_TOTALS
    assert (result.date_from, result.date_to) == (date(2024, 1, 1), date(2024, 1, 21))
    assert result.report["weeks_complete"] == 3
    assert demand(result) == {("A", "2024-01-01"): 7.0, ("A", "2024-01-15"): 3.0}
    sundays = ingest.parse_sales(b"date,sku,qty\n2024-01-07,A,1\n2024-01-14,A,1\n2024-01-21,A,1\n")
    assert sundays.layout == ingest.WEEKLY_TOTALS
    assert (sundays.date_from, sundays.date_to) == (date(2024, 1, 1), date(2024, 1, 21))


def test_a_week_column_with_mixed_weekdays_is_rejected() -> None:
    result = ingest.parse_sales(b"week,sku,qty\n2024-01-01,A,1\n2024-01-09,A,1\n")
    assert codes(result.report["issues"]) == {"irregular_weeks"}


def test_stockout_flags_keep_zero_demand_days() -> None:
    result = ingest.parse_sales(
        b"date,sku,qty,in_stock\n2024-01-01,A,2,yes\n2024-01-02,A,0,no\n2024-01-03,A,0,\n"
    )
    assert result.ok
    rows = {(r.day.date().isoformat(), r.quantity, r.stockout) for r in result.daily.itertuples()}
    assert rows == {("2024-01-01", 2.0, False), ("2024-01-02", 0.0, True)}
    invalid = ingest.parse_sales(b"date,sku,qty,stockout\n2024-01-01,A,2,maybe\n")
    assert codes(invalid.report["issues"]) == {"invalid_boolean"}


def test_complete_weeks() -> None:
    assert ingest.complete_weeks(date(2024, 1, 1), date(2024, 1, 7)) == 1
    assert ingest.complete_weeks(date(2024, 1, 2), date(2024, 1, 14)) == 1
    assert ingest.complete_weeks(date(2024, 1, 2), date(2024, 1, 13)) == 0


# --- catalogue ------------------------------------------------------------------------------------


def test_catalog_values_are_converted_and_blanks_left_missing() -> None:
    data = (
        b"sku,name,unit_cost,lead_time_days,service_level,active,on_order_eta,pack_size\n"
        b"A,Widget,1.5,10,95,yes,2024-02-01,6\n"
        b"B,,,14,0.9,,,\n"
    )
    result = ingest.parse_catalog(data)
    assert result.ok, result.issues
    records = result.records.set_index("code")
    assert records.loc["A", "lead_time_weeks"] == 2
    assert records.loc["B", "lead_time_weeks"] == 2
    assert records.loc["A", "service_level"] == pytest.approx(0.95)
    assert records.loc["B", "service_level"] == pytest.approx(0.9)
    assert pd.isna(records.loc["B", "name"])
    assert pd.isna(records.loc["B", "unit_cost"])
    assert pd.isna(records.loc["B", "active"])
    assert result.fields == (
        "name",
        "unit_cost",
        "lead_time_weeks",
        "service_level",
        "on_order_eta",
        "pack_size",
        "active",
    )
    assert issue(result.issues, "lead_time_rounded")["count"] == 1


def test_catalog_validation_errors() -> None:
    data = b"sku,lead_time_weeks,service_level,pack_size,on_hand\nA,1.5,0.4,0,-1\nA,60,99.95,1,1\n"
    result = ingest.parse_catalog(data)
    assert not result.ok
    assert issue(result.issues, "duplicate_sku")["count"] == 2
    ranges = [item for item in result.issues if item["code"] == "out_of_range"]
    assert sorted(item["count"] for item in ranges) == [1, 1, 2, 2]
    both = ingest.parse_catalog(b"sku,lead_time_weeks,lead_time_days\nA,1,7\n")
    assert codes(both.issues) == {"ambiguous_columns"}


# --- hostile input: report size, database limits, hidden characters ------------------------------


def _report_size(issues: list[dict[str, object]], errors: tuple[str, ...]) -> int:
    return len(repr(issues)) + len(repr(errors))


def test_long_headers_are_shortened_and_capped_in_the_report() -> None:
    long_header = "sku" + "\U0001f600" * 150  # every character but 'sku' is ignored when matching
    header = ",".join([long_header] * ingest.MAX_COLUMNS)
    result = ingest.parse_catalog(f"{header}\nA\n".encode())
    assert not result.ok
    found = issue(result.issues, "ambiguous_columns")
    assert "and 54 more" in str(found["message"])
    assert _report_size(result.issues, result.errors) < 2_000
    sales = ingest.parse_sales(f"date,{long_header},qty\n2024-01-01,{'S' * 65},1\n".encode())
    assert _report_size(sales.report["issues"], sales.errors) < 2_000


def test_a_huge_header_row_is_rejected_before_parsing_with_a_small_report() -> None:
    long_header = "sku" + "\U0001f600" * 131_000
    data = (",".join([long_header] * 4) + "\nA,B,C,D\n").encode()
    result = ingest.parse_catalog(data)
    assert codes(result.issues) == {"header_too_long"}
    assert _report_size(result.issues, result.errors) < 1_000
    sales = ingest.parse_sales(data)
    assert codes(sales.report["issues"]) == {"header_too_long"}


def test_catalog_numbers_must_fit_the_database_columns() -> None:
    data = (
        b"sku,unit_cost,moq,pack_size,on_hand\n"
        b"A,99999999999,1,1,1\n"
        b"B,1,10000001,1,1\n"
        b"C,1,1,9999999999,1\n"
        b"D,1,1,1,100000000000\n"
        b"E,1000000000,10000000,10000000,10000000000\n"
    )
    result = ingest.parse_catalog(data)
    assert not result.ok
    ranges = {
        str(item["message"]).split("'")[1]: item["count"]
        for item in result.issues
        if item["code"] == "out_of_range"
    }
    assert ranges == {"unit_cost": 1, "moq": 1, "pack_size": 1, "on_hand": 1}


def test_sales_revenue_must_fit_the_database_column() -> None:
    lines = b"date,sku,quantity,unit_price\n2024-01-01,A,1000000,999999999999\n2024-01-02,A,1,1\n"
    result = ingest.parse_sales(lines)
    assert not result.ok
    assert "revenue" in str(issue(result.report["issues"], "out_of_range")["message"])
    orders = b"order_id,date,sku,quantity,price\n1,2024-01-01,A,1000000,999999999999\n2,2024-01-02,A,1,1\n"
    assert not ingest.parse_sales(orders).ok
    fits = b"date,sku,quantity,unit_price\n2024-01-01,A,1000,999999999\n"
    assert ingest.parse_sales(fits).ok


@pytest.mark.parametrize("hidden", ["\u202e", "\u200b", "\u2060", "\ufeff", "\x85", "\u2028", "\ue000"])
def test_codes_and_names_with_invisible_or_bidi_characters_are_rejected(hidden: str) -> None:
    sales = ingest.parse_sales(f"date,sku,qty\n2024-01-01,AB{hidden}C-1,1\n".encode())
    assert codes(sales.report["issues"]) == {"invalid_sku"}
    catalog = ingest.parse_catalog(f"sku,name\nA-{hidden}1,Widget\nB,Wid{hidden}get\n".encode())
    assert codes(catalog.issues) == {"invalid_sku", "invalid_name"}


def test_ordinary_unicode_in_codes_and_names_is_kept() -> None:
    result = ingest.parse_catalog("sku,name\nCAFÉ-1,Crème brûlée 東京 ✓\n".encode())
    assert result.ok, result.issues
    assert result.records.loc[0, "code"] == "CAFÉ-1"
