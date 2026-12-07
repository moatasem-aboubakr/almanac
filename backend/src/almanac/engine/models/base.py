"""The point-forecaster protocol and the array conversions every model shares."""

from __future__ import annotations

from typing import Protocol

import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.types import PERIOD, SERIES, TARGET

FloatArray = npt.NDArray[np.float64]

STEP = "step"
MEAN = "mean"


class Forecaster(Protocol):
    """A point forecaster over a whole panel.

    ``fit`` takes a regular panel whose rows all have ``period <= origin``; ``predict`` returns one row per
    fitted series and step (``series_id``, ``step`` 1..horizon, ``mean``). A model that cannot forecast a
    series returns NaN for it instead of raising, so the caller can fall back per series.
    """

    name: str

    def fit(self, train: pd.DataFrame) -> Forecaster: ...

    def predict(self, horizon: int) -> pd.DataFrame: ...


def history_matrix(train: pd.DataFrame) -> tuple[pd.Index, FloatArray]:
    """Series ids (sorted) and their histories as rows of a matrix aligned on the last week.

    Shorter series are padded with NaN on the left, so column ``-1`` is every series' last week.
    """
    frame = train[[SERIES, PERIOD, TARGET]].sort_values([SERIES, PERIOD], kind="stable")
    codes, ids = pd.factorize(frame[SERIES], sort=True)
    lengths = np.bincount(codes, minlength=len(ids))
    width = int(lengths.max(initial=0))
    starts = np.r_[0, np.cumsum(lengths)[:-1]]
    position = np.arange(len(frame)) - starts[codes]
    matrix = np.full((len(ids), width), np.nan)
    matrix[codes, width - lengths[codes] + position] = frame[TARGET].to_numpy(dtype="float64")
    return pd.Index(ids, name=SERIES), matrix


def prediction_frame(series_ids: pd.Index, values: FloatArray) -> pd.DataFrame:
    """Long prediction frame from a (n_series, horizon) matrix."""
    n_series, horizon = values.shape
    return pd.DataFrame(
        {
            SERIES: np.repeat(series_ids.to_numpy(), horizon),
            STEP: np.tile(np.arange(1, horizon + 1), n_series),
            MEAN: values.ravel(),
        }
    )


def prediction_matrix(predictions: pd.DataFrame, series_ids: pd.Index, horizon: int) -> FloatArray:
    """(n_series, horizon) matrix of ``predictions`` in the order of ``series_ids``; NaN where missing."""
    wide = predictions.pivot(index=SERIES, columns=STEP, values=MEAN)
    wide = wide.reindex(index=series_ids, columns=range(1, horizon + 1))
    return wide.to_numpy(dtype="float64")


def check_horizon(horizon: int) -> None:
    if horizon < 1:
        raise ValueError("horizon must be at least 1")
