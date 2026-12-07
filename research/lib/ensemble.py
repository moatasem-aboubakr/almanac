"""Research only: a forecaster whose forecast is the weighted mean of its members' forecasts.

Production combines models per demand class with ``almanac.engine.pipeline.RecipeForecaster``, which uses
the same :func:`almanac.engine.models.ensemble.weighted_mean`; this class is not used by ``forecast()`` and
is not registered (its ``w*model+...`` names are not registry names).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Self

import numpy as np
import pandas as pd

from almanac.engine.models.base import Forecaster, check_horizon, prediction_frame, prediction_matrix
from almanac.engine.models.ensemble import weighted_mean
from almanac.engine.types import SERIES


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
