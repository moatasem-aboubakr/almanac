"""Rolling-origin backtests: fit at each origin on the past only, forecast, align with what happened."""

from __future__ import annotations

from collections.abc import Sequence

import pandas as pd

from almanac.engine.metrics import ORIGIN, SCALE_MASE, SCALE_RMSSE, naive_scales
from almanac.engine.models.base import MEAN, STEP, Forecaster
from almanac.engine.types import PERIOD, SERIES, TARGET

MODEL = "model"
BACKTEST_COLUMNS: tuple[str, ...] = (
    ORIGIN,
    MODEL,
    SERIES,
    STEP,
    PERIOD,
    TARGET,
    MEAN,
    SCALE_MASE,
    SCALE_RMSSE,
)

_ONE_WEEK = pd.Timedelta(weeks=1)


def rolling_origins(
    last_period: pd.Timestamp, *, horizon: int, windows: int, step: int
) -> list[pd.Timestamp]:
    """Backtest origins, oldest first: the last is ``horizon`` weeks before ``last_period`` and each earlier
    one ``step`` weeks before the next, so every origin has a full horizon of actuals."""
    if horizon < 1 or windows < 1 or step < 1:
        raise ValueError("horizon, windows and step must be positive")
    last_origin = pd.Timestamp(last_period) - horizon * _ONE_WEEK
    return [last_origin - k * step * _ONE_WEEK for k in reversed(range(windows))]


def run_backtest(
    panel: pd.DataFrame, models: Sequence[Forecaster], *, origins: Sequence[pd.Timestamp], horizon: int
) -> pd.DataFrame:
    """Fit every model once per origin on all series with ``period <= origin`` and forecast ``horizon`` weeks.

    Series that start after an origin are skipped for it. Returns one row per origin, model, series and
    step with the columns in :data:`BACKTEST_COLUMNS`: the forecast ``mean``, the actual ``y`` and the
    training scales of the series at the origin (MASE and RMSSE denominators, see
    :func:`almanac.engine.metrics.naive_scales`).
    """
    names = [model.name for model in models]
    if len(set(names)) != len(names):
        raise ValueError(f"model names must be unique, got {names}")
    last_period = panel[PERIOD].max()
    if any(pd.Timestamp(origin) + horizon * _ONE_WEEK > last_period for origin in origins):
        raise ValueError("every origin needs a full horizon of actuals inside the panel")

    actuals = panel.set_index([SERIES, PERIOD])[TARGET]
    frames = []
    for origin in sorted(pd.Timestamp(o) for o in origins):
        train = panel.loc[panel[PERIOD] <= origin]
        if train.empty:
            continue
        assert train[PERIOD].max() <= origin, "training data must end at the origin"
        scales = pd.DataFrame(
            {
                SCALE_MASE: naive_scales(train, power=1.0),
                SCALE_RMSSE: naive_scales(train, power=2.0),
            }
        )
        for model in models:
            predicted = model.fit(train).predict(horizon)
            predicted[PERIOD] = origin + predicted[STEP] * _ONE_WEEK
            predicted[TARGET] = actuals.reindex(
                pd.MultiIndex.from_frame(predicted[[SERIES, PERIOD]])
            ).to_numpy()
            predicted[ORIGIN] = origin
            predicted[MODEL] = model.name
            frames.append(predicted.join(scales, on=SERIES))
    if not frames:
        return pd.DataFrame({column: [] for column in BACKTEST_COLUMNS})
    return pd.concat(frames, ignore_index=True)[list(BACKTEST_COLUMNS)]
