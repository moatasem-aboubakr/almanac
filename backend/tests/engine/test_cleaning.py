import time
from collections import defaultdict

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from almanac.engine.calendar import daily_to_weekly
from almanac.engine.cleaning import NETTING_WINDOW, NON_PRODUCT_PATTERNS, clean_order_lines

DAY0 = pd.Timestamp("2024-01-01 09:30")


def order_lines(*rows: tuple[str, int, float, str | None], price: float = 2.0) -> pd.DataFrame:
    """Lines from (sku, day offset, quantity, customer) tuples, one order per line, at a common price."""
    return pd.DataFrame(
        {
            "sku": [r[0] for r in rows],
            "timestamp": [DAY0 + pd.Timedelta(days=r[1]) for r in rows],
            "quantity": [r[2] for r in rows],
            "order_id": [f"o{i}" for i in range(len(rows))],
            "unit_price": price,
            "customer_ref": [r[3] for r in rows],
        }
    )


def daily_quantities(daily: pd.DataFrame) -> dict[tuple[str, int], float]:
    days = (daily["date"] - DAY0.normalize()).dt.days
    return dict(zip(zip(daily["series_id"], days, strict=True), daily["quantity"], strict=True))


def test_cancellation_removes_the_spike_on_its_own_date() -> None:
    lines = order_lines(
        ("A", 0, 2, "c1"), ("A", 3, 500, "c2"), ("A", 5, 3, "c1"), ("A", 20, -500, "c2"), ("A", 21, 1, "c3")
    )
    daily, report = clean_order_lines(lines)
    assert daily_quantities(daily) == {("A", 0): 2.0, ("A", 5): 3.0, ("A", 21): 1.0}
    assert report.rules["negative_lines_netted"] == 1
    assert report.rules["sale_lines_fully_netted"] == 1
    assert report.output_rows == 3


def test_netting_uses_the_most_recent_earlier_line_that_covers_the_return() -> None:
    # Day 3 is more recent but too small; day 5 is after the return; day 1 covers it.
    lines = order_lines(
        ("A", 0, 1, None), ("A", 1, 5, None), ("A", 3, 2, None), ("A", 4, -3, None), ("A", 5, 4, None)
    )
    daily, _ = clean_order_lines(lines)
    assert daily_quantities(daily) == {("A", 0): 1.0, ("A", 1): 2.0, ("A", 3): 2.0, ("A", 5): 4.0}


def test_netting_matches_the_customer_when_known_and_any_customer_otherwise() -> None:
    lines = order_lines(
        ("A", 0, 4, "c1"),
        ("A", 1, 4, "c2"),
        ("A", 2, -3, "c1"),
        ("B", 0, 4, "c1"),
        ("B", 1, 4, "c2"),
        ("B", 2, -3, None),
    )
    daily, _ = clean_order_lines(lines)
    assert daily_quantities(daily) == {("A", 0): 1.0, ("A", 1): 4.0, ("B", 0): 4.0, ("B", 1): 1.0}


def test_return_of_a_customer_without_a_matching_sale_is_dropped() -> None:
    lines = order_lines(("A", 0, 4, "c1"), ("A", 1, -2, "c2"))
    daily, report = clean_order_lines(lines)
    assert daily_quantities(daily) == {("A", 0): 4.0}
    assert report.rules["negative_lines_unmatched"] == 1


def test_netting_window_is_inclusive_and_never_looks_forward() -> None:
    window = NETTING_WINDOW.days
    lines = order_lines(
        ("A", 0, 5, None),
        ("A", window, -5, None),
        ("B", 0, 5, None),
        ("B", window + 1, -5, None),
        ("C", 0, -2, None),
        ("C", 1, 2, None),
    )
    daily, report = clean_order_lines(lines)
    assert daily_quantities(daily) == {("B", 0): 5.0, ("C", 1): 2.0}
    assert report.rules["negative_lines_netted"] == 1
    assert report.rules["negative_lines_unmatched"] == 2


def test_cancellation_flag_reverses_a_line_with_positive_quantity() -> None:
    lines = order_lines(("A", 0, 6, "c1"), ("A", 2, 6, "c1"))
    lines["is_cancellation"] = [False, True]
    daily, report = clean_order_lines(lines)
    assert daily.empty
    assert report.rules["negative_lines_netted"] == 1


def test_competing_returns_are_netted_oldest_first() -> None:
    # Both returns could use the day-1 line; the older one takes it, the newer one falls back to day 0.
    lines = order_lines(("A", 0, 3, None), ("A", 1, 3, None), ("A", 2, -3, None), ("A", 3, -3, None))
    daily, report = clean_order_lines(lines)
    assert daily.empty
    assert report.rules["negative_lines_netted"] == 2


def test_stock_write_off_without_price_is_not_netted_against_sales() -> None:
    lines = order_lines(("A", 0, 10, "c1"), ("A", 1, -10, None))
    lines.loc[1, "unit_price"] = 0.0
    daily, report = clean_order_lines(lines)
    assert daily_quantities(daily) == {("A", 0): 10.0}
    assert report.rules["invalid_unit_price"] == 1
    assert report.rules["negative_lines_netted"] == 0


def test_lines_with_missing_values_zero_quantity_or_bad_price_are_dropped() -> None:
    lines = order_lines(
        ("A", 0, 1, None), ("  ", 0, 1, None), ("A", 1, 0, None), ("A", 2, 3, None), ("A", 3, 2, None)
    )
    lines.loc[0, "timestamp"] = pd.NaT
    lines.loc[3, "unit_price"] = np.nan
    lines.loc[4, "unit_price"] = -1.0
    daily, report = clean_order_lines(lines)
    assert daily.empty
    assert list(daily.columns) == ["series_id", "date", "quantity", "revenue", "quantity_outlier"]
    assert report.rules["missing_required"] == 3
    assert report.rules["invalid_unit_price"] == 2


def test_non_finite_quantity_or_price_is_dropped() -> None:
    lines = order_lines(("A", 0, 1, None), ("A", 1, np.inf, None), ("A", 2, 1, None))
    lines.loc[2, "unit_price"] = np.inf
    daily, report = clean_order_lines(lines)
    assert daily_quantities(daily) == {("A", 0): 1.0}
    assert report.rules["missing_required"] == 1
    assert report.rules["invalid_unit_price"] == 1


def test_fractional_returns_net_despite_round_off() -> None:
    # 0.3 - 0.1 is 0.19999999999999998 in floating point, which must still cover a return of 0.2.
    lines = order_lines(("A", 0, 0.3, None), ("A", 1, -0.1, None), ("A", 2, -0.2, None), ("B", 0, 0.7, None))
    lines = pd.concat([lines, order_lines(("B", 1, -0.1, None), ("B", 2, -0.2, None))], ignore_index=True)
    lines["order_id"] = [f"o{i}" for i in range(len(lines))]
    daily, report = clean_order_lines(lines)
    assert daily_quantities(daily) == {("B", 0): pytest.approx(0.4)}
    assert report.rules["negative_lines_netted"] == 4
    assert report.rules["sale_lines_fully_netted"] == 1


def test_exact_duplicates_are_dropped_but_identical_lines_of_other_orders_are_kept() -> None:
    lines = order_lines(("A", 0, 2, "c1"), ("A", 0, 2, "c1"))
    duplicated = pd.concat([lines, lines.iloc[[0]]], ignore_index=True)
    daily, report = clean_order_lines(duplicated)
    assert daily_quantities(daily) == {("A", 0): 4.0}
    assert report.rules["duplicate_lines"] == 1


def test_codes_differing_only_in_case_merge_under_the_most_frequent_spelling() -> None:
    lines = order_lines(
        ("85123A", 0, 1, None), ("85123a", 1, 1, None), ("85123A", 2, 1, None), (" 85123A ", 3, 1, None)
    )
    daily, report = clean_order_lines(lines)
    assert set(daily["series_id"]) == {"85123A"}
    assert report.rules["sku_variants_merged"] == 1


@pytest.mark.parametrize(
    "code",
    [
        "POST",
        "postage",
        "SHIPPING",
        "Shipping-Express",
        "DELIVERY",
        "CARRIAGE",
        "BANK CHARGES",
        "AMAZONFEE",
        "paypal_fee",
        "SURCHARGE",
        "ADJUST",
        "ADJUST2",
        "Manual",
        "DISCOUNT",
        "SAMPLES",
        "TEST001",
        "test product",
        "gift_0001_20",
        "GIFT",
        "GIFT-CARD-50",
        "VOUCHER",
    ],
)
def test_default_patterns_drop_non_product_codes(code: str) -> None:
    _, report = clean_order_lines(order_lines((code, 0, 1, None), ("22423", 0, 1, None)))
    assert report.rules["non_product_codes"] == 1


@pytest.mark.parametrize(
    "code", ["85123A", "POSTER", "POST-IT-NOTES", "COFFEE", "GIFTBOX-RED", "TESTER", "ADJUSTABLE-STAND", "M"]
)
def test_default_patterns_keep_product_codes(code: str) -> None:
    _, report = clean_order_lines(order_lines((code, 0, 1, None)))
    assert report.rules["non_product_codes"] == 0


def test_custom_patterns_extend_or_disable_the_default_list() -> None:
    lines = order_lines(("M", 0, 1, None), ("POST", 0, 1, None), ("22423", 0, 1, None))
    _, extended = clean_order_lines(lines, non_product_patterns=(*NON_PRODUCT_PATTERNS, "m|d"))
    _, disabled = clean_order_lines(lines, non_product_patterns=())
    assert extended.rules["non_product_codes"] == 2
    assert disabled.rules["non_product_codes"] == 0


def test_large_lines_are_flagged_not_dropped() -> None:
    # The 95th percentile line is 2 units, so only lines above 40 units are flagged.
    lines = order_lines(
        *[("A", day, 2, None) for day in range(100)], ("A", 100, 41, None), ("A", 101, 40, None)
    )
    daily, report = clean_order_lines(lines)
    assert report.rules["quantity_outliers_flagged"] == 1
    flagged = daily.loc[daily["quantity_outlier"]]
    assert flagged["quantity"].tolist() == [41.0]
    assert daily["quantity"].sum() == 200 + 41 + 40


def test_revenue_is_net_quantity_times_price_summed_per_day() -> None:
    lines = order_lines(("A", 0, 5, None), ("A", 0, 1, None), ("A", 2, -2, None))
    lines["unit_price"] = [3.0, 10.0, 3.0]
    daily, _ = clean_order_lines(lines)
    assert daily["quantity"].tolist() == [4.0]
    assert daily["revenue"].tolist() == [3.0 * 3 + 10.0]


def test_minimal_export_without_prices_or_customers() -> None:
    lines = order_lines(("A", 0, 5, None), ("A", 1, -1, None))[["sku", "timestamp", "quantity"]]
    daily, report = clean_order_lines(lines)
    assert "revenue" not in daily.columns
    assert daily_quantities(daily) == {("A", 0): 4.0}
    assert any("No unit prices" in note for note in report.notes)
    assert any("No customer references" in note for note in report.notes)


def test_time_zone_aware_timestamps_keep_their_local_date() -> None:
    lines = order_lines(("A", 0, 1, None))
    lines["timestamp"] = pd.Series([pd.Timestamp("2024-03-01 23:30", tz="America/New_York")])
    daily, _ = clean_order_lines(lines)
    assert daily["date"].tolist() == [pd.Timestamp("2024-03-01")]


def test_text_timestamps_in_mixed_formats_are_parsed() -> None:
    lines = order_lines(("A", 0, 1, None), ("A", 1, 1, None))
    lines["timestamp"] = ["2024-01-01 10:00", "2024-01-02"]
    daily, report = clean_order_lines(lines)
    assert report.rules["missing_required"] == 0
    assert len(daily) == 2


def test_missing_required_column_is_an_error() -> None:
    with pytest.raises(ValueError, match="quantity"):
        clean_order_lines(pd.DataFrame({"sku": ["A"], "timestamp": [DAY0]}))


def test_output_aggregates_to_weeks() -> None:
    lines = order_lines(*[("A", day, 1, None) for day in range(14)])
    daily, _ = clean_order_lines(lines)
    weekly, dropped = daily_to_weekly(daily, data_start=DAY0, data_end=DAY0 + pd.Timedelta(days=13))
    assert dropped == 0
    assert weekly["y"].tolist() == [7.0, 7.0]
    assert weekly["price"].tolist() == [2.0, 2.0]


def reference_netting(lines: pd.DataFrame) -> dict[tuple[str, int], float]:
    """Brute-force statement of the netting rule, for small inputs with no other rule in play."""
    rows = lines.to_dict("records")
    is_reversal = [r["quantity"] < 0 or r["is_cancellation"] for r in rows]
    remaining = {i: float(r["quantity"]) for i, r in enumerate(rows) if not is_reversal[i]}
    for i in sorted((i for i in range(len(rows)) if is_reversal[i]), key=lambda i: (rows[i]["timestamp"], i)):
        line, need = rows[i], abs(rows[i]["quantity"])
        candidates = [
            j
            for j, left in remaining.items()
            if rows[j]["sku"] == line["sku"]
            and (line["customer_ref"] is None or rows[j]["customer_ref"] == line["customer_ref"])
            and line["timestamp"] - NETTING_WINDOW <= rows[j]["timestamp"] <= line["timestamp"]
            and left >= need
        ]
        if candidates:
            remaining[max(candidates, key=lambda j: (rows[j]["timestamp"], j))] -= need
    totals: dict[tuple[str, int], float] = defaultdict(float)
    for j, left in remaining.items():
        if left > 0:
            totals[(rows[j]["sku"], (rows[j]["timestamp"].normalize() - DAY0.normalize()).days)] += left
    return dict(totals)


line_strategy = st.tuples(
    st.sampled_from(["A", "B"]),
    st.sampled_from([None, "c1", "c2"]),
    st.integers(min_value=0, max_value=100 * 24),
    st.integers(min_value=-6, max_value=8).filter(lambda q: q != 0),
    st.booleans(),
)


@settings(max_examples=200, deadline=None)
@given(st.lists(line_strategy, min_size=1, max_size=40))
def test_netting_matches_the_reference_rule(rows: list[tuple[str, str | None, int, int, bool]]) -> None:
    lines = pd.DataFrame(
        {
            "sku": [r[0] for r in rows],
            "customer_ref": [r[1] for r in rows],
            "timestamp": [DAY0 + pd.Timedelta(hours=r[2]) for r in rows],
            "quantity": [r[3] for r in rows],
            "is_cancellation": [r[4] and r[3] > 0 and i % 3 == 0 for i, r in enumerate(rows)],
            "order_id": [str(i) for i in range(len(rows))],
            "unit_price": 1.0,
        }
    )
    daily, report = clean_order_lines(lines)

    assert daily_quantities(daily) == pytest.approx(reference_netting(lines))
    assert (daily["quantity"] > 0).all()
    assert not daily.duplicated(["series_id", "date"]).any()
    n_reversals = int(((lines["quantity"] < 0) | lines["is_cancellation"]).sum())
    assert report.rules["negative_lines_netted"] + report.rules["negative_lines_unmatched"] == n_reversals
    assert report.rules["sale_lines_fully_netted"] <= report.rules["negative_lines_netted"]
    assert daily["revenue"].to_numpy() == pytest.approx(daily["quantity"].to_numpy())


@pytest.mark.slow
def test_a_million_lines_clean_within_a_minute() -> None:
    rng = np.random.default_rng(0)
    n = 1_100_000
    quantity = rng.integers(1, 13, size=n).astype(float)
    reversal = rng.random(n) < 0.02
    quantity[reversal] *= -1
    customers = rng.integers(0, 6_000, size=n).astype(str).astype(object)
    customers[rng.random(n) < 0.2] = None
    lines = pd.DataFrame(
        {
            "sku": rng.integers(0, 5_000, size=n).astype(str),
            "timestamp": pd.Timestamp("2023-01-01")
            + pd.to_timedelta(rng.integers(0, 730 * 1440, n), unit="min"),
            "quantity": quantity,
            "order_id": rng.integers(0, 50_000, size=n).astype(str),
            "unit_price": rng.uniform(0.5, 20.0, size=n).round(2),
            "customer_ref": customers,
        }
    )
    start = time.perf_counter()
    daily, report = clean_order_lines(lines)
    assert time.perf_counter() - start < 60.0
    assert report.rules["negative_lines_netted"] + report.rules["negative_lines_unmatched"] == int(
        reversal.sum()
    )
    assert daily["quantity"].sum() <= quantity[~reversal].sum()
