"""Benchmark forecasters, vectorized over all series: naive, seasonal naive, moving average and zero."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Self

import numpy as np
import pandas as pd

from almanac.engine.models.base import FloatArray, check_horizon, history_matrix, prediction_frame


class _HistoryForecaster(ABC):
    """Stores the aligned history matrix at fit time and forecasts from it."""

    name: str

    def __init__(self) -> None:
        self._fitted: tuple[pd.Index, FloatArray] | None = None

    def fit(self, train: pd.DataFrame) -> Self:
        self._fitted = history_matrix(train)
        return self

    def predict(self, horizon: int) -> pd.DataFrame:
        check_horizon(horizon)
        if self._fitted is None:
            raise RuntimeError(f"{self.name}: fit must be called before predict")
        series_ids, history = self._fitted
        return prediction_frame(series_ids, self._forecast(history, horizon))

    @abstractmethod
    def _forecast(self, history: FloatArray, horizon: int) -> FloatArray:
        """(n_series, horizon) forecasts from a right-aligned, NaN-padded history matrix."""


class Naive(_HistoryForecaster):
    """Last observed week, repeated."""

    name = "naive"

    def _forecast(self, history: FloatArray, horizon: int) -> FloatArray:
        return np.repeat(history[:, -1:], horizon, axis=1)


class SeasonalNaive(_HistoryForecaster):
    """Same week one season earlier; naive for series without a full season of history."""

    name = "seasonal_naive"

    def __init__(self, season_length: int = 52) -> None:
        super().__init__()
        if season_length < 1:
            raise ValueError("season_length must be positive")
        self.season_length = season_length

    def _forecast(self, history: FloatArray, horizon: int) -> FloatArray:
        forecast = np.repeat(history[:, -1:], horizon, axis=1)
        width = history.shape[1]
        if width >= self.season_length:
            seasonal = history[:, width - self.season_length + np.arange(horizon) % self.season_length]
            full_season = (~np.isnan(history)).sum(axis=1) >= self.season_length
            forecast[full_season] = seasonal[full_season]
        return forecast


class MovingAverage(_HistoryForecaster):
    """Mean of the last ``window`` weeks (of all weeks when the series is shorter), repeated."""

    def __init__(self, window: int = 13) -> None:
        super().__init__()
        if window < 1:
            raise ValueError("window must be positive")
        self.window = window
        self.name = f"ma{window}"

    def _forecast(self, history: FloatArray, horizon: int) -> FloatArray:
        recent = history[:, -self.window :]
        observed = ~np.isnan(recent)
        level = np.where(observed, recent, 0.0).sum(axis=1) / np.maximum(observed.sum(axis=1), 1)
        return np.repeat(level[:, None], horizon, axis=1)


class Zero(_HistoryForecaster):
    """Always zero: the reference that any forecast of intermittent demand must beat."""

    name = "zero"

    def _forecast(self, history: FloatArray, horizon: int) -> FloatArray:
        return np.zeros((history.shape[0], horizon))
