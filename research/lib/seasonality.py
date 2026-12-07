"""Yearly seasonality shared by all series of a panel.

Single retail series rarely repeat their own previous year (research/notes/EDA.md: median yearly
correlation 0.04 to 0.18), but panel totals do (0.67 to 0.90). One multiplicative factor per ISO week of
the year, estimated from the whole panel, captures the shared shape without fitting each series' noise.
Forecasting a deseasonalized panel and multiplying the forecast back keeps the per-series models and the
residual pools free of the yearly peaks: an error made at a peak is not replayed in a quiet week.

Research only: used around ``forecast()`` by the VN2 and VN1 experiments, never by production (on the VN1
development folds it made the recipe worse, so the frozen configuration does not use it; ENGINE_SPEC.md).
Moved here from ``almanac.engine.seasonality``, unchanged, after engine 1.1.0.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.types import IN_STOCK, PERIOD, TARGET

FloatArray = npt.NDArray[np.float64]
WEEK_OF_YEAR = "week_of_year"
WEEKS_PER_YEAR = 53

_ONE_WEEK = pd.Timedelta(weeks=1)


def week_of_year(periods: pd.Series | pd.Index) -> npt.NDArray[np.intp]:
    """ISO week number (1..53) of each Monday."""
    weeks = pd.DatetimeIndex(periods).isocalendar().week
    return weeks.to_numpy(dtype=np.intp)


def pooled_seasonal_factors(
    panel: pd.DataFrame, *, window: int = 52, min_periods: int = 26, floor: float = 0.1
) -> pd.Series:
    """One multiplicative factor per ISO week, indexed 1..53, averaging 1 over weeks 1..52 before the floor.

    Each week's demand level is the mean ``y`` over the series active that week (out-of-stock weeks left
    out when the panel has ``in_stock``). Dividing it by its centred ``window``-week moving average (at
    least ``min_periods`` weeks) removes trend and changes in the series mix; the factor of an ISO week is
    the mean of those ratios over the years. Weeks never observed get 1, week 53 (rarer than the others)
    takes the factor of week 52 when the panel has no week 53 of its own, and no factor is below ``floor``,
    so deseasonalizing never divides by (nearly) zero. Uses only rows of the panel, so factors from a
    training panel cut at an origin see nothing after it.
    """
    if window < 2 or not 1 <= min_periods <= window or floor <= 0:
        raise ValueError("window must be at least 2, min_periods between 1 and window, floor positive")
    rows = panel
    if IN_STOCK in panel.columns:
        rows = panel.loc[panel[IN_STOCK].to_numpy(dtype=bool)]
    level = rows.groupby(PERIOD, sort=True)[TARGET].mean()
    level = level.reindex(pd.date_range(level.index.min(), level.index.max(), freq="7D"))
    trend = level.rolling(window, center=True, min_periods=min_periods).mean()
    ratio = (level / trend).where(trend > 0)
    weeks = pd.Index(range(1, WEEKS_PER_YEAR + 1), name=WEEK_OF_YEAR)
    values = ratio.groupby(week_of_year(ratio.index)).mean().reindex(weeks).to_numpy(dtype="float64")
    if np.isnan(values[-1]):
        values[-1] = values[-2]
    values = np.where(np.isnan(values), 1.0, values)
    mean = float(values[:-1].mean())
    if mean > 0:
        values = values / mean
    return pd.Series(np.maximum(values, floor), index=weeks, name="factor")


def deseasonalize(panel: pd.DataFrame, factors: pd.Series) -> pd.DataFrame:
    """The panel with ``y`` divided by the factor of its week (all factors must be positive)."""
    if (factors <= 0).any() or not np.isfinite(factors.to_numpy(dtype="float64")).all():
        raise ValueError("seasonal factors must be finite and positive")
    divisor = factors.reindex(week_of_year(panel[PERIOD])).to_numpy(dtype="float64")
    if np.isnan(divisor).any():
        raise ValueError("seasonal factors must cover ISO weeks 1 to 53")
    return panel.assign(**{TARGET: panel[TARGET].to_numpy(dtype="float64") / divisor})


def seasonal_multipliers(last_period: pd.Timestamp, horizon: int, factors: pd.Series) -> FloatArray:
    """Factors of the ``horizon`` weeks after ``last_period``: multiply step ``h`` of a forecast of the
    deseasonalized panel (point, quantiles or sample paths) by element ``h - 1``."""
    if horizon < 1:
        raise ValueError("horizon must be positive")
    future = pd.DatetimeIndex([pd.Timestamp(last_period) + h * _ONE_WEEK for h in range(1, horizon + 1)])
    values = factors.reindex(week_of_year(future)).to_numpy(dtype="float64")
    if np.isnan(values).any():
        raise ValueError("seasonal factors must cover ISO weeks 1 to 53")
    return values
