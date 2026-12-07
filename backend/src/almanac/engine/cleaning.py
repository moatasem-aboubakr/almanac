"""Order-line cleaning: a seller's order-line export to daily demand per SKU.

Input columns (other columns are ignored):

* ``sku`` (required): product code. Compared as text after trimming surrounding whitespace.
* ``timestamp`` (required): when the line was ordered, preferably as datetimes (text is parsed value by
  value, which is slow for large exports). Time-zone aware values keep their local wall time.
* ``quantity`` (required): units, negative for returns and cancellations.
* ``order_id`` (optional): only used to tell exact duplicates from repeated lines.
* ``unit_price`` (optional): price of one unit; enables revenue and the price rule.
* ``customer_ref`` (optional): opaque customer key used for netting, never returned.
* ``is_cancellation`` (optional, bool): the line reverses an earlier sale whatever the sign of its quantity.

Rules, in the order they are applied, each counted in the :class:`CleaningReport`:

1. ``missing_required``: a missing or unparseable ``sku``, ``timestamp`` or ``quantity``, or a zero or
   non-finite quantity, which carries no usable demand.
2. ``duplicate_lines``: exact duplicates of an earlier line.
3. ``sku_variants_merged``: codes that differ only in letter case are the same SKU; each line takes the
   most frequent spelling. Nothing is dropped; the count is of lines whose code changed.
4. ``non_product_codes``: codes matching one of the ``non_product_patterns`` (postage, fees, adjustments,
   tests, gift vouchers), see :data:`NON_PRODUCT_PATTERNS`.
5. ``invalid_unit_price``: when the export has prices, lines whose price is missing, infinite or not
   positive. This runs before netting so that stock write-offs (negative quantity at a zero price, no
   customer) are not mistaken for returns and netted against real sales.
6. Netting of reversal lines (negative quantity or ``is_cancellation``), oldest first. Each is matched to
   the most recent sale line of the same SKU at or before it, within :data:`NETTING_WINDOW`, whose
   remaining quantity covers it, and from the same customer when the reversal's customer is known. The
   sale line is reduced on its own date, so a cancelled spike disappears where it happened.
   ``negative_lines_netted`` and ``negative_lines_unmatched`` count the reversal lines (unmatched ones are
   dropped); ``sale_lines_fully_netted`` counts sale lines reduced to zero.
7. ``quantity_outliers_flagged``: sale lines above :data:`OUTLIER_MULTIPLE` times their SKU's
   :data:`OUTLIER_QUANTILE` line quantity are flagged, not dropped.

Output: one row per SKU and day with ``series_id``, ``date`` (midnight), ``quantity``, ``revenue`` (only
when prices are present) and ``quantity_outlier`` (a flagged line contributed to the day). It is the input
of :func:`almanac.engine.calendar.daily_to_weekly`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.types import SERIES, CleaningReport

NON_PRODUCT_PATTERNS: tuple[str, ...] = (
    # Postage, shipping and delivery: POST, POSTAGE, SHIPPING, SHIPPING-EXPRESS, DELIVERY, FREIGHT, CARRIAGE.
    r"post|(postage|shipping|carriage|delivery|freight)([\W_].*)?",
    # Fees, charges and commissions: FEE, BANK CHARGES, AMAZONFEE, PAYPAL_FEE, SURCHARGE, COMMISSION.
    r"((amazon|ebay|etsy|paypal|stripe|shopify|bank|card|payment|service|handling|admin|transaction)[\W_]?)?"
    r"(fees?|charges?)|surcharges?|commissions?",
    # Manual adjustments, discounts and samples: ADJUST, ADJUST2, ADJUSTMENT, MANUAL, DISCOUNT, SAMPLES.
    r"(adjust(ment)?s?|manual|discounts?|samples?)([\W_]?\d+)?",
    # Test codes: TEST, TEST001, TEST-SKU, "TEST PRODUCT" (but not TESTER).
    r"test([\W_]?\d+|[\W_].*)?",
    # Gift vouchers and cards: GIFT, GIFTCARD, GIFT-VOUCHER-50, gift_0001_20, VOUCHER (but not GIFTBOX).
    r"gift([\W_]?(cards?|vouchers?|certificates?))?([\W_]?\d+)*|vouchers?([\W_]?\d+)*",
)
"""Default codes that are not products. Each pattern must match the whole code, ignoring letter case.

They cover the usual non-product lines of web-shop and accounting exports. A seller with other conventions
(single-letter accounting codes, a carrier's own code) passes its own list, usually this one plus extras.
"""

NETTING_WINDOW = pd.Timedelta(days=60)
OUTLIER_QUANTILE = 0.95
OUTLIER_MULTIPLE = 20.0
_ROUNDING = 1e-9

_REQUIRED = ("sku", "timestamp", "quantity")
_OPTIONAL = ("order_id", "unit_price", "customer_ref", "is_cancellation")

FloatArray = npt.NDArray[np.float64]
BoolArray = npt.NDArray[np.bool_]
IntArray = npt.NDArray[np.int64]


def clean_order_lines(
    lines: pd.DataFrame, *, non_product_patterns: Sequence[str] = NON_PRODUCT_PATTERNS
) -> tuple[pd.DataFrame, CleaningReport]:
    """Clean order lines into daily demand per SKU, following the rules in the module docstring."""
    absent = [column for column in _REQUIRED if column not in lines.columns]
    if absent:
        raise ValueError(f"order lines are missing columns: {absent}")
    frame = _canonical(lines)
    rules: dict[str, int] = {}

    quantity = frame["quantity"]
    complete = frame[list(_REQUIRED)].notna().all(axis=1) & quantity.ne(0) & np.isfinite(quantity)
    rules["missing_required"] = int((~complete).sum())
    frame = frame.loc[complete]

    duplicated = frame.duplicated()
    rules["duplicate_lines"] = int(duplicated.sum())
    frame = frame.loc[~duplicated]

    frame, rules["sku_variants_merged"] = _merge_case_variants(frame)

    non_product = _matches_any(frame["sku"], non_product_patterns)
    rules["non_product_codes"] = int(non_product.sum())
    frame = frame.loc[~non_product]

    has_price = "unit_price" in frame.columns
    valid_price = (
        frame["unit_price"].gt(0) & np.isfinite(frame["unit_price"])
        if has_price
        else pd.Series(True, index=frame.index)
    )
    rules["invalid_unit_price"] = int((~valid_price).sum())
    frame = frame.loc[valid_price].reset_index(drop=True)

    remaining, reversal, matched = _net_reversals(frame)
    rules["negative_lines_netted"] = int(matched.sum())
    rules["negative_lines_unmatched"] = int(reversal.sum() - matched.sum())
    rules["sale_lines_fully_netted"] = int((~reversal & (remaining == 0)).sum())

    keep = remaining > 0
    kept = frame.loc[keep].assign(quantity=remaining[keep])
    kept["quantity_outlier"] = _quantity_outliers(kept)
    rules["quantity_outliers_flagged"] = int(kept["quantity_outlier"].sum())

    daily = _to_daily(kept, has_price=has_price)
    notes = _notes(frame, remaining, reversal, matched, has_price=has_price)
    report = CleaningReport(input_rows=len(lines), output_rows=len(daily), rules=rules, notes=notes)
    return daily, report


def _canonical(lines: pd.DataFrame) -> pd.DataFrame:
    """The canonical columns with clean types; text codes are trimmed and empty text counts as missing."""
    lines = lines[[c for c in (*_REQUIRED, *_OPTIONAL) if c in lines.columns]].reset_index(drop=True)
    frame = pd.DataFrame(
        {
            "sku": _text(lines["sku"]),
            "timestamp": _timestamps(lines["timestamp"]),
            "quantity": pd.to_numeric(lines["quantity"], errors="coerce").astype("float64"),
        }
    )
    if "order_id" in lines.columns:
        frame["order_id"] = _text(lines["order_id"])
    if "unit_price" in lines.columns:
        frame["unit_price"] = pd.to_numeric(lines["unit_price"], errors="coerce").astype("float64")
    if "customer_ref" in lines.columns:
        frame["customer_ref"] = _text(lines["customer_ref"])
    if "is_cancellation" in lines.columns:
        frame["is_cancellation"] = lines["is_cancellation"].astype("boolean").fillna(False).astype(bool)
    else:
        frame["is_cancellation"] = False
    return frame


def _text(values: pd.Series) -> pd.Series:
    text = values.astype("string[pyarrow]").str.strip()
    return text.mask(text == "")


def _timestamps(values: pd.Series) -> pd.Series:
    """Datetimes as naive wall time. Text is parsed value by value, so mixed formats do not become NaT."""
    if pd.api.types.is_datetime64_any_dtype(values):
        stamps = values
    else:
        stamps = pd.to_datetime(values, errors="coerce", format="mixed")
    if isinstance(stamps.dtype, pd.DatetimeTZDtype):
        stamps = stamps.dt.tz_localize(None)
    return stamps.astype("datetime64[ns]")


def _merge_case_variants(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Give every line the most frequent spelling among the codes equal to its own up to letter case."""
    key = frame["sku"].str.casefold()
    spellings = pd.DataFrame({"key": key, "sku": frame["sku"]}).value_counts().reset_index(name="lines")
    spellings = spellings.sort_values(["key", "lines", "sku"], ascending=[True, False, True])
    canonical = key.map(spellings.drop_duplicates("key").set_index("key")["sku"])
    changed = int((canonical != frame["sku"]).sum())
    return frame.assign(sku=canonical), changed


def _matches_any(codes: pd.Series, patterns: Sequence[str]) -> pd.Series:
    """Whether each code fully matches one of the patterns, ignoring case (distinct codes tested once)."""
    if not patterns:
        return pd.Series(False, index=codes.index)
    regex = re.compile("|".join(f"(?:{pattern})" for pattern in patterns), re.IGNORECASE)
    flagged = [code for code in codes.unique() if regex.fullmatch(code)]
    return codes.isin(flagged)


def _net_reversals(frame: pd.DataFrame) -> tuple[FloatArray, BoolArray, BoolArray]:
    """Net reversal lines against earlier sale lines.

    Returns the quantity left on each line (zero for reversal lines), the reversal mask and the mask of
    reversal lines that found a sale to net against.

    Candidate windows are found with one vectorized search: sale lines are indexed twice, by SKU and by
    SKU-customer pair, and sorted by (group, time). Only the greedy matching, whose outcome depends on
    earlier matches, loops, and only over reversal lines.
    """
    quantity = frame["quantity"].to_numpy(dtype=np.float64)
    reversal = (quantity < 0) | frame["is_cancellation"].to_numpy(dtype=bool)
    need = np.abs(quantity)
    remaining = np.where(reversal, 0.0, quantity)
    matched = np.zeros(len(frame), dtype=bool)
    if not reversal.any():
        return remaining, reversal, matched

    time = frame["timestamp"].to_numpy(dtype="datetime64[ns]").view(np.int64)
    sku = pd.factorize(frame["sku"])[0].astype(np.int64)
    if "customer_ref" in frame.columns:
        customer = pd.factorize(frame["customer_ref"])[0].astype(np.int64)
    else:
        customer = np.full(len(frame), -1, dtype=np.int64)
    known = customer >= 0
    # Group codes: a SKU is 0..n_sku-1, a SKU-customer pair is n_sku and above.
    n_sku = int(sku.max()) + 1
    pair = n_sku + pd.factorize(sku * (int(customer.max()) + 2) + customer + 1)[0].astype(np.int64)

    # Sale lines keyed by (group, rank of their time among distinct sale times); the rank keeps keys
    # within int64. A stable sort keeps equal keys in line order, so the last candidate is the latest line.
    sales = np.flatnonzero(~reversal)
    stamps, rank = np.unique(time[sales], return_inverse=True)
    span = len(stamps) + 1
    with_customer = known[sales]
    entry_line = np.concatenate([sales, sales[with_customer]])
    keys = np.concatenate([sku[sales] * span + rank, pair[sales[with_customer]] * span + rank[with_customer]])
    order = np.argsort(keys, kind="stable")
    entry_line, keys = entry_line[order], keys[order]

    reversals = np.flatnonzero(reversal)
    group = np.where(known[reversals], pair[reversals], sku[reversals])
    earliest = np.searchsorted(stamps, time[reversals] - NETTING_WINDOW.value, side="left")
    latest = np.searchsorted(stamps, time[reversals], side="right")
    lower = np.searchsorted(keys, group * span + earliest, side="left")
    upper = np.searchsorted(keys, group * span + latest, side="left")

    for k in np.lexsort((reversals, time[reversals])):
        if lower[k] == upper[k]:
            continue
        line = reversals[k]
        candidates = entry_line[lower[k] : upper[k]]
        # The slack absorbs round-off of earlier subtractions when quantities are fractional.
        slack = _ROUNDING * quantity[candidates]
        fits = np.flatnonzero(remaining[candidates] + slack >= need[line])
        if fits.size:
            sale = candidates[fits[-1]]
            left = remaining[sale] - need[line]
            remaining[sale] = left if left > slack[fits[-1]] else 0.0
            matched[line] = True
    return remaining, reversal, matched


def _quantity_outliers(sales: pd.DataFrame) -> pd.Series:
    threshold = sales.groupby("sku")["quantity"].quantile(OUTLIER_QUANTILE) * OUTLIER_MULTIPLE
    return sales["quantity"] > sales["sku"].map(threshold)


def _to_daily(sales: pd.DataFrame, *, has_price: bool) -> pd.DataFrame:
    lines = sales.assign(date=sales["timestamp"].dt.normalize())
    aggregations: dict[str, tuple[str, str]] = {"quantity": ("quantity", "sum")}
    if has_price:
        lines["revenue"] = lines["quantity"] * lines["unit_price"]
        aggregations["revenue"] = ("revenue", "sum")
    aggregations["quantity_outlier"] = ("quantity_outlier", "any")
    daily = lines.groupby(["sku", "date"], as_index=False, sort=True).agg(**aggregations)
    daily = daily.rename(columns={"sku": SERIES})
    daily[SERIES] = daily[SERIES].astype(str)
    daily["date"] = daily["date"].astype("datetime64[ns]")
    daily["quantity_outlier"] = daily["quantity_outlier"].astype(bool)
    return daily


def _notes(
    frame: pd.DataFrame, remaining: FloatArray, reversal: BoolArray, matched: BoolArray, *, has_price: bool
) -> tuple[str, ...]:
    need = frame["quantity"].abs().to_numpy(dtype=np.float64)
    notes = [
        f"Netted {need[matched].sum():,.10g} units of returns and cancellations against earlier sales; "
        f"dropped {need[reversal & ~matched].sum():,.10g} units in negative lines with no matching sale.",
        f"Kept {remaining.sum():,.10g} units of demand.",
    ]
    if "customer_ref" not in frame.columns:
        notes.append("No customer references: returns were netted against sales of the same SKU to anyone.")
    if not has_price:
        notes.append("No unit prices: revenue is not computed and the price rule does not apply.")
    return tuple(notes)
