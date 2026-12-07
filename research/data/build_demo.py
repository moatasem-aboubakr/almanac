"""Build the demo dataset bundled with the backend from UCI Online Retail II.

Usage (after ``python research/data/download.py``, with the backend environment active)::

    python research/data/build_demo.py [--raw-dir DIR] [--out-dir DIR]

Writes into ``backend/src/almanac/demo/``:

* ``online_retail_sales.csv.gz``: every order line of the :data:`TOP_SKUS` product codes with the most
  units sold net of cancellations, plus the lines of codes that are not products (postage, bank charges,
  fees, test codes, gift vouchers), as the retailer recorded them: cancellations, duplicated lines and
  zero-price lines are kept so that loading the demo exercises the same cleaning as a real export. Columns:
  ``invoice``, ``stock_code``, ``invoice_date``, ``quantity``, ``price``. Customer IDs, countries and
  descriptions are dropped.
* ``demo_catalog.csv``: one row per SKU of the sales file, with its most common description from the data
  and synthetic planning values (unit cost, lead time, stock on hand and on order, MOQ, pack size) drawn
  from a seeded generator and scaled to each SKU's recent demand. They are not the retailer's figures.

The output is deterministic: the same input gives byte-identical files (the gzip header carries no
timestamp). Both files are checked with the upload parser before the script ends.
"""

from __future__ import annotations

import argparse
import gzip
import importlib.util
import io
from pathlib import Path

import numpy as np
import pandas as pd

from almanac.engine.calendar import daily_to_weekly
from almanac.engine.cleaning import NON_PRODUCT_PATTERNS, clean_order_lines
from almanac.services import ingest

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parents[1] / "backend" / "src" / "almanac" / "demo"
TOP_SKUS = 150
SEED = 20101201
PRODUCT_CODE = r"\d{5}[A-Za-z]*"
RECENT_WEEKS = 26
LEAD_TIMES = (1, 2, 3, 4, 6, 8)
LEAD_TIME_WEIGHTS = (0.10, 0.25, 0.25, 0.20, 0.12, 0.08)
MOQS = (0, 0, 12, 24, 48, 100)
PACK_SIZES = (1, 6, 12, 24)


def read_lines(raw_dir: Path) -> pd.DataFrame:
    """Both workbook sheets as one table, with the overlap removed exactly as ``prepare.py`` does."""
    spec = importlib.util.spec_from_file_location("prepare", HERE / "prepare.py")
    assert spec is not None
    assert spec.loader is not None
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    lines, source = prepare.read_online_retail(raw_dir / "online_retail_ii" / "online_retail_II.xlsx")
    print(f"read {source['lines']:,} lines ({source['overlap_rows_removed']:,} overlapping rows removed)")
    return lines


def select_lines(lines: pd.DataFrame) -> pd.DataFrame:
    """The lines of the top product codes by units sold net of cancellations (letter case ignored), so that
    every chosen code keeps demand after cleaning, and the lines of non-product codes."""
    code = lines["StockCode"].astype(str).str.strip()
    key = code.str.upper()
    is_product = code.str.fullmatch(PRODUCT_CODE)
    priced = is_product & lines["Price"].gt(0)
    top = lines.loc[priced].groupby(key[priced])["Quantity"].sum().nlargest(TOP_SKUS).index
    non_product = code.str.fullmatch("|".join(f"(?:{p})" for p in NON_PRODUCT_PATTERNS), case=False)
    chosen = lines.loc[key.isin(top) | non_product]
    print(f"selected {len(chosen):,} lines of {TOP_SKUS} products and of non-product codes")
    return chosen


def sales_csv(lines: pd.DataFrame) -> bytes:
    frame = pd.DataFrame(
        {
            "invoice": lines["Invoice"],
            "stock_code": lines["StockCode"],
            "invoice_date": lines["InvoiceDate"].dt.strftime("%Y-%m-%d %H:%M"),
            "quantity": lines["Quantity"].astype(int),
            "price": lines["Price"].map(lambda p: f"{p:.3f}".rstrip("0").rstrip(".")),
        }
    )
    return frame.to_csv(index=False, lineterminator="\n").encode("utf-8")


def catalog_csv(lines: pd.DataFrame) -> bytes:
    """Names from the data; every planning value synthetic, scaled to the SKU's recent weekly demand."""
    order_lines = pd.DataFrame(
        {
            "sku": lines["StockCode"],
            "timestamp": lines["InvoiceDate"],
            "quantity": lines["Quantity"],
            "order_id": lines["Invoice"],
            "unit_price": lines["Price"],
        }
    )
    daily, report = clean_order_lines(order_lines)
    print(f"cleaning: {dict(report.rules)}")
    start, end = lines["InvoiceDate"].min().normalize(), lines["InvoiceDate"].max().normalize()
    weekly, _ = daily_to_weekly(daily, data_start=start, data_end=end)
    recent = weekly.loc[weekly["period"] > weekly["period"].max() - pd.Timedelta(weeks=RECENT_WEEKS)]
    weekly_mean = recent.groupby("series_id")["y"].sum() / RECENT_WEEKS

    codes = sorted(daily["series_id"].unique())
    key = lines["StockCode"].astype(str).str.strip().str.upper()
    names = (
        lines.assign(key=key)
        .dropna(subset=["Description"])
        .groupby("key")["Description"]
        .agg(lambda d: d.astype(str).str.strip().value_counts().index[0])
    )
    prices = (
        lines.loc[lines["Price"].gt(0) & lines["Quantity"].gt(0)]
        .assign(key=key)
        .groupby("key")["Price"]
        .median()
    )

    rng = np.random.default_rng(SEED)
    rows = []
    for code in codes:
        mean = float(weekly_mean.get(code, 0.0))
        lead = int(rng.choice(LEAD_TIMES, p=LEAD_TIME_WEIGHTS))
        ordered = bool(rng.random() < 0.3)
        on_order = round(mean * rng.uniform(2, 6)) if ordered else 0
        eta = (
            (end + pd.Timedelta(weeks=int(rng.integers(1, lead + 1)))).date().isoformat() if on_order else ""
        )
        rows.append(
            {
                "sku": code,
                "name": names[code.upper()],
                "unit_cost": round(float(prices[code.upper()]) * rng.uniform(0.35, 0.6), 2),
                "lead_time_weeks": lead,
                "on_hand": round(mean * rng.uniform(0, 8)),
                "on_order": on_order,
                "on_order_eta": eta,
                "moq": int(rng.choice(MOQS)),
                "pack_size": int(rng.choice(PACK_SIZES)),
            }
        )
    return pd.DataFrame(rows).to_csv(index=False, lineterminator="\n").encode("utf-8")


def gzip_bytes(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, compresslevel=9, mtime=0) as out:
        out.write(data)
    return buffer.getvalue()


def check(sales: bytes, catalog: bytes) -> None:
    parsed = ingest.parse_sales(sales)
    if not parsed.ok:
        raise ValueError(f"the demo sales file does not pass validation: {parsed.report['issues']}")
    listed = ingest.parse_catalog(catalog)
    if not listed.ok:
        raise ValueError(f"the demo catalogue does not pass validation: {listed.issues}")
    if set(listed.records["code"]) != set(parsed.daily["sku"]):
        raise ValueError("the catalogue must list exactly the SKUs of the cleaned sales")
    report = parsed.report
    print(
        f"validated: {report['layout']}, {report['rows_read']:,} rows read, {report['rows_used']:,} used, "
        f"{report['skus']} SKUs, {report['date_from']} to {report['date_to']}, "
        f"{report['weeks_complete']} complete weeks"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--raw-dir", type=Path, default=HERE / "raw")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    lines = select_lines(read_lines(args.raw_dir))
    sales, catalog = sales_csv(lines), catalog_csv(lines)
    check(sales, catalog)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "online_retail_sales.csv.gz").write_bytes(gzip_bytes(sales))
    (args.out_dir / "demo_catalog.csv").write_bytes(catalog)
    for name in ("online_retail_sales.csv.gz", "demo_catalog.csv"):
        print(f"wrote {args.out_dir / name}: {(args.out_dir / name).stat().st_size / 1e6:.2f} MB")
    print(f"uncompressed sales file: {len(sales) / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
