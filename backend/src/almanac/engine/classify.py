"""Syntetos-Boylan-Croston demand classification and history statistics."""

from __future__ import annotations

import numpy as np
import pandas as pd

from almanac.engine.types import PERIOD, SERIES, TARGET, DemandClass

ADI_THRESHOLD = 1.32
CV2_THRESHOLD = 0.49


def classify(panel: pd.DataFrame, *, min_history: int) -> pd.DataFrame:
    """Classify every series of ``panel`` by its demand pattern up to the panel's last week.

    Returns one row per series, sorted by ``series_id``, with ``demand_class`` (a :class:`DemandClass`
    value), ``adi`` (weeks since the first sale divided by weeks with sales), ``cv2`` (squared coefficient
    of variation of the non-zero weekly quantities, sample standard deviation as in Syntetos and Boylan's
    reference implementation), ``history_weeks`` (weeks from the first sale to the series' last row) and
    ``nonzero_weeks``. A series is ``short`` when it has fewer than ``min_history`` weeks of history or
    fewer than two weeks with sales; otherwise ADI >= 1.32 marks it intermittent and CV² >= 0.49 erratic,
    both together lumpy.
    """
    frame = panel[[SERIES, PERIOD, TARGET]].sort_values([SERIES, PERIOD], kind="stable")
    y = frame[TARGET].to_numpy(dtype="float64")
    positive = y > 0
    keys = frame[SERIES].to_numpy()
    started = pd.Series(positive).groupby(keys, sort=False).cummax().to_numpy()
    stats = (
        pd.DataFrame(
            {
                SERIES: keys,
                "history_weeks": started.astype("int64"),
                "nonzero_weeks": positive.astype("int64"),
                "size": np.where(positive, y, np.nan),
            }
        )
        .groupby(SERIES, sort=True)
        .agg(
            history_weeks=("history_weeks", "sum"),
            nonzero_weeks=("nonzero_weeks", "sum"),
            size_mean=("size", "mean"),
            size_std=("size", "std"),
        )
    )
    history = stats["history_weeks"].to_numpy()
    nonzero = stats["nonzero_weeks"].to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        adi = np.where(nonzero > 0, history / nonzero, np.nan)
        cv2 = np.where(nonzero >= 2, (stats["size_std"] / stats["size_mean"]).to_numpy() ** 2, np.nan)

    is_short = (history < min_history) | (nonzero < 2)
    high_adi = adi >= ADI_THRESHOLD
    high_cv2 = cv2 >= CV2_THRESHOLD
    demand_class = np.select(
        [is_short, high_adi & high_cv2, high_adi, high_cv2],
        [DemandClass.SHORT, DemandClass.LUMPY, DemandClass.INTERMITTENT, DemandClass.ERRATIC],
        default=DemandClass.SMOOTH,
    )
    return pd.DataFrame(
        {
            SERIES: stats.index.to_numpy(),
            "demand_class": demand_class.astype(object),
            "adi": adi,
            "cv2": cv2,
            "history_weeks": history,
            "nonzero_weeks": nonzero,
        }
    )
