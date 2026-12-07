"""Build the processed research datasets from the raw downloads.

Usage (after ``python research/data/download.py``, with the backend environment active)::

    python research/data/prepare.py [--raw-dir DIR] [--out-dir DIR]

Writes into ``research/data/processed/``; every panel follows the regular panel contract of
``almanac.engine.types`` (weeks start on Monday, each series runs from its first sale to the last week):

* ``vn1/panel_phase0.parquet``: phase 0 history (to 2023-10-02), with ``price``, ``static_client`` and
  ``static_warehouse``. ``vn1/panel_phase01.parquet``: phases 0 and 1 (to 2024-01-01), the history of the
  phase 2 forecast. ``vn1/actuals_phase2.parquet``: phase 2 sales of every series, scored weeks only.
* ``vn2/panel_week_<k>.parquet`` for k = 0..8: sales and in-stock flags as known after week k (the VN2
  sales file of that week). Week 0 is the history before round 1; the replay uses weeks 1 to 8.
  ``vn2/master.parquet``: the store and product hierarchy, rows in the competition's template order.
  ``vn2/initial_state.parquet``: stock and orders in transit at the end of week 0.
* ``online_retail/daily.parquet`` and ``weekly.parquet``: demand cleaned by ``engine.cleaning``;
  ``cleaning_report.json``; ``daily_naive.parquet`` and ``weekly_naive.parquet``: only negative and
  cancellation lines dropped, to measure what cleaning changes; ``summary.json``: loading and aggregation
  counts. Customer identifiers are used for netting only and never written.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from almanac.engine.calendar import daily_to_weekly, regularize
from almanac.engine.cleaning import NON_PRODUCT_PATTERNS, clean_order_lines
from almanac.engine.types import IN_STOCK, PERIOD, PRICE, SERIES, TARGET

HERE = Path(__file__).resolve().parent
VN1_IDS = ["Client", "Warehouse", "Product"]
VN2_IDS = ["Store", "Product"]
UCI_NON_PRODUCT_PATTERNS = (
    *NON_PRODUCT_PATTERNS,
    # Single-letter accounting codes of this retailer: M manual, D discount, S samples, B bad-debt adjustment.
    r"m|d|s|b",
    # DOT is dotcom postage, C2 and C3 carriage, CRUK a charity commission, PADS a 0.001 adjustment line.
    r"dot|c2|c3|cruk|pads",
)


def read_wide(path: Path, ids: list[str]) -> pd.DataFrame:
    """A competition file (one row per series, one column per Monday) indexed by ``series_id``."""
    wide = pd.read_csv(path, dtype=dict.fromkeys(ids, str))
    weeks = pd.to_datetime(wide.columns.drop(ids), format="%Y-%m-%d")
    if (weeks.weekday != 0).any():
        raise ValueError(f"{path.name}: week columns must be Monday dates")
    wide.index = pd.Index(wide[ids].agg("-".join, axis=1), name=SERIES)
    return wide.drop(columns=ids).set_axis(weeks, axis=1)


def to_long(wide: pd.DataFrame, value: str) -> pd.DataFrame:
    long = wide.reset_index().melt(id_vars=SERIES, var_name=PERIOD, value_name=value)
    return long.astype({PERIOD: "datetime64[ns]"})


def snake_case(name: str) -> str:
    return re.sub(r"[^0-9a-z]+", "_", re.sub(r"(?<=[a-z])(?=[A-Z])", "_", name).lower()).strip("_")


def write(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)
    print(f"  wrote {path}: {len(frame):,} rows, {frame[SERIES].nunique():,} series")


def prepare_vn1(raw: Path, out: Path) -> None:
    print("VN1")
    sales = [read_wide(raw / f"Phase {phase} - Sales.csv", VN1_IDS) for phase in (0, 1, 2)]
    prices = [read_wide(raw / f"Phase {phase} - Price.csv", VN1_IDS) for phase in (0, 1)]
    if not all(frame.index.equals(sales[0].index) for frame in (*sales, *prices)):
        raise ValueError("VN1 files must list the same series in the same order")

    history = pd.concat([sales[0], sales[1]], axis=1)
    price = pd.concat([prices[0], prices[1]], axis=1)
    free = int((price <= 0).sum().sum())
    print(f"  {free:,} weeks with sales at a non-positive price: price set to NaN")
    rows = to_long(history, TARGET).merge(
        to_long(price.where(price > 0), PRICE), on=[SERIES, PERIOD], validate="one_to_one"
    )
    codes = sales[0].index.to_series().str.split("-", expand=True)
    static = pd.DataFrame(
        {
            SERIES: sales[0].index,
            "static_client": codes[0].to_numpy(),
            "static_warehouse": codes[1].to_numpy(),
        }
    )
    for name, end in (("panel_phase0", sales[0].columns.max()), ("panel_phase01", sales[1].columns.max())):
        panel = regularize(rows, end=pd.Timestamp(end)).merge(static, on=SERIES, validate="many_to_one")
        write(panel, out / "vn1" / f"{name}.parquet")
    write(to_long(sales[2], TARGET), out / "vn1" / "actuals_phase2.parquet")


def prepare_vn2(raw: Path, out: Path) -> None:
    print("VN2")
    data = raw / "Data"
    in_stock = to_long(read_wide(data / "Week 0 - In Stock.csv", VN2_IDS).astype(bool), IN_STOCK)
    for week in range(9):
        (path,) = data.glob(f"Week {week} - *-*-* - Sales.csv")
        sales = to_long(read_wide(path, VN2_IDS), TARGET)
        rows = sales.merge(in_stock, on=[SERIES, PERIOD], how="left", validate="one_to_one")
        if rows[IN_STOCK].isna().any():
            raise ValueError(f"{path.name}: weeks without an in-stock flag")
        panel = regularize(rows.astype({IN_STOCK: bool}), end=rows[PERIOD].max())
        write(panel, out / "vn2" / f"panel_week_{week}.parquet")

    for name, file in (
        ("master", "Week 0 - Master.csv"),
        ("initial_state", "Week 0 - 2024-04-08 - Initial State.csv"),
    ):
        table = pd.read_csv(data / file, dtype=dict.fromkeys(VN2_IDS, str))
        table.insert(0, SERIES, table[VN2_IDS].agg("-".join, axis=1))
        write(table.rename(columns=snake_case), out / "vn2" / f"{name}.parquet")


def read_online_retail(xlsx: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Both sheets as one table of lines. The sheets overlap on 2010-12-01..09: the earlier sheet's copies
    of invoices that the later sheet also holds are removed, so no transaction is counted twice."""
    first, second = pd.read_excel(xlsx, sheet_name=None, dtype={"Invoice": str, "StockCode": str}).values()
    overlap = first["Invoice"].isin(set(second["Invoice"]))
    lines = pd.concat([first.loc[~overlap], second], ignore_index=True)
    source = {
        "sheet_rows": [len(first), len(second)],
        "overlap_rows_removed": int(overlap.sum()),
        "overlap_invoices": int(first.loc[overlap, "Invoice"].nunique()),
        "lines": len(lines),
        "first_timestamp": str(lines["InvoiceDate"].min()),
        "last_timestamp": str(lines["InvoiceDate"].max()),
    }
    return lines, source


def weekly_panel(daily: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> tuple[pd.DataFrame, int]:
    weekly, dropped = daily_to_weekly(daily, data_start=start, data_end=end)
    return regularize(weekly, end=weekly[PERIOD].max()), dropped


def prepare_online_retail(raw: Path, out: Path) -> None:
    print("Online Retail II")
    started = time.perf_counter()
    lines, summary = read_online_retail(raw / "online_retail_II.xlsx")
    summary["read_seconds"] = round(time.perf_counter() - started, 1)
    print(f"  read {summary['lines']:,} lines in {summary['read_seconds']} s")
    order_lines = pd.DataFrame(
        {
            "sku": lines["StockCode"],
            "timestamp": lines["InvoiceDate"],
            "quantity": lines["Quantity"],
            "order_id": lines["Invoice"],
            "unit_price": lines["Price"],
            "customer_ref": lines["Customer ID"],
            "is_cancellation": lines["Invoice"].str.startswith("C"),
        }
    )
    start, end = order_lines["timestamp"].min().normalize(), order_lines["timestamp"].max().normalize()
    target = out / "online_retail"

    started = time.perf_counter()
    daily, report = clean_order_lines(order_lines, non_product_patterns=UCI_NON_PRODUCT_PATTERNS)
    summary["cleaning_seconds"] = round(time.perf_counter() - started, 1)
    print(f"  cleaned in {summary['cleaning_seconds']} s: {report.rules}")
    weekly, summary["partial_weeks_dropped"] = weekly_panel(daily, start, end)
    write(daily, target / "daily.parquet")
    write(weekly, target / "weekly.parquet")
    (target / "cleaning_report.json").write_text(json.dumps(asdict(report), indent=2) + "\n")

    naive = order_lines.loc[(order_lines["quantity"] >= 0) & ~order_lines["is_cancellation"]]
    summary["naive_lines_dropped"] = len(order_lines) - len(naive)
    daily_naive = (
        naive.assign(date=naive["timestamp"].dt.normalize(), revenue=naive["quantity"] * naive["unit_price"])
        .groupby(["sku", "date"], as_index=False)
        .agg(quantity=("quantity", "sum"), revenue=("revenue", "sum"))
        .rename(columns={"sku": SERIES})
        .astype({"quantity": np.float64})
    )
    weekly_naive, _ = weekly_panel(daily_naive, start, end)
    write(daily_naive, target / "daily_naive.parquet")
    write(weekly_naive, target / "weekly_naive.parquet")

    summary |= {"data_start": str(start.date()), "data_end": str(end.date())}
    (target / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--raw-dir", type=Path, default=HERE / "raw")
    parser.add_argument("--out-dir", type=Path, default=HERE / "processed")
    args = parser.parse_args()
    prepare_vn1(args.raw_dir / "vn1", args.out_dir)
    prepare_vn2(args.raw_dir / "vn2", args.out_dir)
    prepare_online_retail(args.raw_dir / "online_retail_ii", args.out_dir)


if __name__ == "__main__":
    main()
