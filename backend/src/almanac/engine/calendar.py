"""Weekly calendar: week alignment, daily-to-weekly aggregation and regular panels.

Weeks start on Monday. A week is labelled by its Monday at midnight.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

import numpy as np
import pandas as pd

from almanac.engine.types import IN_STOCK, PERIOD, PRICE, SERIES, TARGET

_ONE_WEEK = pd.Timedelta(weeks=1)


def week_start(values: pd.Series) -> pd.Series:
    """Monday 00:00 of the week that contains each timestamp."""
    ts = pd.to_datetime(values).dt.normalize()
    return ts - pd.to_timedelta(ts.dt.weekday, unit="D")


def daily_to_weekly(
    daily: pd.DataFrame, *, data_start: pd.Timestamp, data_end: pd.Timestamp
) -> tuple[pd.DataFrame, int]:
    """Aggregate daily demand to complete weeks.

    ``daily`` has ``series_id``, ``date`` and ``quantity`` and optionally ``revenue``. ``data_start`` and
    ``data_end`` are the first and last calendar days the source data covers (not the first and last day
    with a sale). Only weeks whose seven days all fall inside that range are kept, so a week that the data
    covers only in part is never mistaken for a week of low demand.

    Returns the weekly rows (``series_id``, ``period``, ``y`` and ``price`` when revenue is present) and the
    number of partial weeks dropped.
    """
    if daily.empty:
        raise ValueError("no daily demand to aggregate")
    first_full = week_start(pd.Series([data_start])).iloc[0]
    if first_full < pd.Timestamp(data_start).normalize():
        first_full += _ONE_WEEK
    last_full = week_start(pd.Series([data_end])).iloc[0]
    if last_full + pd.Timedelta(days=6) > pd.Timestamp(data_end).normalize():
        last_full -= _ONE_WEEK
    if last_full < first_full:
        raise ValueError("the data does not cover a single complete week")

    frame = daily.assign(**{PERIOD: week_start(daily["date"])})
    has_revenue = "revenue" in frame.columns
    aggregations: dict[str, tuple[str, str]] = {TARGET: ("quantity", "sum")}
    if has_revenue:
        aggregations["revenue"] = ("revenue", "sum")
    weekly = frame.groupby([SERIES, PERIOD], as_index=False, sort=True).agg(**aggregations)

    in_range = weekly[PERIOD].between(first_full, last_full)
    dropped_weeks = int(weekly.loc[~in_range, PERIOD].nunique())
    weekly = weekly.loc[in_range].reset_index(drop=True)
    if has_revenue:
        with np.errstate(divide="ignore", invalid="ignore"):
            weekly[PRICE] = np.where(weekly[TARGET] > 0, weekly["revenue"] / weekly[TARGET], np.nan)
        weekly = weekly.drop(columns="revenue")
    weekly[TARGET] = weekly[TARGET].astype("float64")
    return weekly, dropped_weeks


def complete_weeks(data_start: pd.Timestamp, data_end: pd.Timestamp) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Mondays of the first and last complete weeks inside the calendar days ``data_start..data_end``: the
    weeks :func:`daily_to_weekly` keeps. Raises ``ValueError`` when the range holds no complete week."""
    first_full = week_start(pd.Series([data_start])).iloc[0]
    if first_full < pd.Timestamp(data_start).normalize():
        first_full += _ONE_WEEK
    last_full = week_start(pd.Series([data_end])).iloc[0]
    if last_full + pd.Timedelta(days=6) > pd.Timestamp(data_end).normalize():
        last_full -= _ONE_WEEK
    if last_full < first_full:
        raise ValueError("the data does not cover a single complete week")
    return first_full, last_full


def coverage_gaps(ranges: Iterable[tuple[date, date]]) -> list[tuple[date, date]]:
    """Calendar days between the first and last day of ``ranges`` that no range covers, as inclusive
    ``(first_day, last_day)`` spans, oldest first. Ranges are inclusive and may overlap or touch."""
    gaps: list[tuple[date, date]] = []
    covered_to: date | None = None
    for start, end in sorted(ranges):
        if covered_to is not None and start > covered_to + timedelta(days=1):
            gaps.append((covered_to + timedelta(days=1), start - timedelta(days=1)))
        covered_to = end if covered_to is None else max(covered_to, end)
    return gaps


def regularize(rows: pd.DataFrame, *, end: pd.Timestamp) -> pd.DataFrame:
    """Turn sparse weekly rows into a regular panel ending at ``end``.

    Each series runs from its first week with positive demand to ``end``. Weeks without a row get ``y = 0``,
    ``price = NaN`` and ``in_stock = True``. Rows after ``end`` are discarded; series that never had positive
    demand by ``end`` are dropped.
    """
    end = pd.Timestamp(end)
    if end.weekday() != 0 or end != end.normalize():
        raise ValueError("end must be a Monday at midnight")
    rows = rows.loc[rows[PERIOD] <= end]
    positive = rows.loc[rows[TARGET] > 0]
    if positive.empty:
        raise ValueError("no series has positive demand")
    starts = positive.groupby(SERIES, sort=True)[PERIOD].min()

    lengths = ((end - pd.DatetimeIndex(starts.to_numpy())).days // 7).to_numpy(dtype=np.int64) + 1
    series = np.repeat(starts.index.to_numpy(), lengths)
    offsets = np.concatenate([np.arange(n) for n in lengths])
    periods = np.repeat(starts.to_numpy(), lengths) + offsets * _ONE_WEEK.to_timedelta64()
    grid = pd.DataFrame({SERIES: series, PERIOD: periods})

    keep = [c for c in (TARGET, PRICE, IN_STOCK) if c in rows.columns]
    panel = grid.merge(rows[[SERIES, PERIOD, *keep]], on=[SERIES, PERIOD], how="left", validate="one_to_one")
    panel[TARGET] = panel[TARGET].fillna(0.0).astype("float64")
    if PRICE in panel.columns:
        panel[PRICE] = panel[PRICE].astype("float64")
    panel[IN_STOCK] = (
        panel[IN_STOCK].astype("boolean").fillna(True).astype(bool) if IN_STOCK in panel.columns else True
    )
    return panel.sort_values([SERIES, PERIOD], ignore_index=True)


def validate_panel(panel: pd.DataFrame) -> None:
    """Raise ``ValueError`` unless ``panel`` follows the regular panel contract in ``engine.types``."""
    missing = {SERIES, PERIOD, TARGET} - set(panel.columns)
    if missing:
        raise ValueError(f"panel is missing columns: {sorted(missing)}")
    if panel.empty:
        raise ValueError("panel is empty")
    if not pd.api.types.is_datetime64_any_dtype(panel[PERIOD]):
        raise ValueError("period must be a datetime column")
    if (panel[PERIOD].dt.weekday != 0).any() or (panel[PERIOD] != panel[PERIOD].dt.normalize()).any():
        raise ValueError("every period must be a Monday at midnight")
    values = panel[TARGET].to_numpy(dtype="float64")
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("y must be finite and non-negative")
    if panel.duplicated([SERIES, PERIOD]).any():
        raise ValueError("duplicate (series_id, period) rows")
    end = panel[PERIOD].max()
    spans = panel.groupby(SERIES)[PERIOD].agg(["min", "max", "size"])
    expected = (spans["max"] - spans["min"]) // _ONE_WEEK + 1
    if (spans["max"] != end).any() or (spans["size"] != expected).any():
        raise ValueError("panel is not regular: every series must have one row per week up to the last week")
