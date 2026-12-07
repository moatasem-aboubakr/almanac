"""Weighted combination of point forecasts."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Self

import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.models.base import (
    FloatArray,
    Forecaster,
    check_horizon,
    prediction_frame,
    prediction_matrix,
)
from almanac.engine.types import SERIES


def weighted_mean(members: FloatArray, weights: npt.ArrayLike) -> FloatArray:
    """Weighted mean of member forecasts.

    ``members`` has shape (n_members, n_series, horizon); ``weights`` is (n_members,) for the same weights
    everywhere or (n_series, n_members) for per-series weights. A member with zero weight for a series is
    ignored there (it may be NaN); a non-finite member with positive weight makes the series' combined
    forecast NaN, so the caller can fall back rather than silently averaging fewer models.
    """
    w = np.asarray(weights, dtype=np.float64)
    w = np.broadcast_to(w, (members.shape[1], members.shape[0])) if w.ndim == 1 else w
    if w.shape != (members.shape[1], members.shape[0]) or (w < 0).any():
        raise ValueError("weights must be non-negative with one per member (and series)")
    member_weights = w.T[:, :, None]
    used = member_weights > 0
    total = np.where(used, members * member_weights, 0.0).sum(axis=0)
    usable = np.where(used, np.isfinite(members), True).all(axis=0)
    norm = w.sum(axis=1)[:, None]
    combined = np.divide(total, norm, out=np.full(total.shape, np.nan), where=norm > 0)
    return np.where(usable, combined, np.nan)


class Ensemble:
    """Forecaster whose forecast is the weighted mean of its members' forecasts."""

    def __init__(self, members: Sequence[tuple[Forecaster, float]], *, name: str | None = None) -> None:
        if not members or any(weight <= 0 for _, weight in members):
            raise ValueError("an ensemble needs at least one member, all with positive weights")
        self.members = list(members)
        self.name = name or "+".join(f"{weight:g}*{model.name}" for model, weight in self.members)
        self._series_ids: pd.Index | None = None

    def fit(self, train: pd.DataFrame) -> Self:
        for model, _ in self.members:
            model.fit(train)
        self._series_ids = pd.Index(np.sort(train[SERIES].unique()), name=SERIES)
        return self

    def predict(self, horizon: int) -> pd.DataFrame:
        check_horizon(horizon)
        if self._series_ids is None:
            raise RuntimeError(f"{self.name}: fit must be called before predict")
        stacked = np.stack(
            [
                prediction_matrix(model.predict(horizon), self._series_ids, horizon)
                for model, _ in self.members
            ]
        )
        weights = [weight for _, weight in self.members]
        return prediction_frame(self._series_ids, weighted_mean(stacked, weights))
