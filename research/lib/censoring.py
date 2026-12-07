"""Censored demand: weeks that ran out of stock record sales, not demand.

A week flagged ``in_stock = False`` sold at most what was on the shelf, so its ``y`` is a lower bound of
demand. Training on it as if it were demand teaches every model that the item sells less than it does, and
the residual pools inherit the same downward bias. :func:`impute_censored` replaces the sales of such a
week with an estimate of its demand, for a research experiment to apply before it forecasts a panel.

Research only. Production (``almanac.engine.pipeline.forecast``) does not impute: only its LightGBM model
reads the flags (it drops out-of-stock target weeks); every other model, the classification and the residual
pools take out-of-stock sales as demand (docs/architecture/ENGINE_SPEC.md, "Stockout flags"). Moved here
from ``almanac.engine.censoring``, unchanged, after engine 1.1.0.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from almanac.engine.types import IN_STOCK, PERIOD, SERIES, TARGET


def impute_censored(panel: pd.DataFrame, *, half_width: int = 6) -> pd.DataFrame:
    """The regular panel with the demand of each out-of-stock week estimated from nearby in-stock weeks.

    For a week with ``in_stock = False``, ``y`` becomes the larger of its recorded sales and the mean of the
    same series' in-stock weeks among the ``half_width`` weeks before and the ``half_width`` weeks after it
    (the week itself is censored, so it never counts). A censored week with no in-stock week in that span
    keeps its sales. Recorded sales are never lowered, the ``in_stock`` flags are kept, and a panel without
    an ``in_stock`` column is returned unchanged. Rows come back sorted by series and period.

    The span only reaches rows of the panel it is given: on a training panel cut at a forecast origin it
    uses no week after the origin (ENGINE_SPEC rule 1). Applied to a whole panel before ``forecast()`` it
    also reaches weeks after the engine's internal backtest origins (research/results/vn2/SUMMARY.md).
    """
    if half_width < 1:
        raise ValueError("half_width must be positive")
    frame = panel.sort_values([SERIES, PERIOD], kind="stable")
    if IN_STOCK not in frame.columns or frame[IN_STOCK].to_numpy(dtype=bool).all():
        return frame.reset_index(drop=True)
    in_stock = frame[IN_STOCK].to_numpy(dtype=bool)
    nearby = (
        frame[TARGET]
        .where(in_stock)
        .groupby(frame[SERIES], sort=False)
        .rolling(2 * half_width + 1, center=True, min_periods=1)
        .mean()
        .reset_index(level=0, drop=True)
        .reindex(frame.index)
        .to_numpy(dtype="float64")
    )
    sales = frame[TARGET].to_numpy(dtype="float64")
    estimate = np.where(~in_stock & np.isfinite(nearby), np.maximum(sales, nearby), sales)
    return frame.assign(**{TARGET: estimate}).reset_index(drop=True)
