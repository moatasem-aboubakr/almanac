"""Local statistical models from statsforecast, each run over all series in one StatsForecast call.

statsforecast fits and forecasts every series in a loop (optionally in ``n_jobs`` worker processes). A
series whose model raises, typically because its history is too short (AutoETS needs at least seven weeks,
AutoTheta five), gets NaN forecasts from :class:`_NoForecast` instead of aborting the whole call, and the
pipeline's per-series fallback chain takes over from there.
"""

from __future__ import annotations

import warnings
from collections.abc import Callable
from typing import Any, Self

import numpy as np
import pandas as pd
from statsforecast import StatsForecast
from statsforecast.models import ADIDA, IMAPA, TSB, AutoETS, AutoTheta, CrostonSBA

from almanac.engine.models.base import FloatArray, check_horizon, prediction_frame
from almanac.engine.types import PERIOD, SERIES, TARGET

ModelMaker = Callable[[int], Any]
"""Builds a statsforecast model for a season length (1 means non-seasonal)."""

_ONE_WEEK = pd.Timedelta(weeks=1)


class _NoForecast:
    """statsforecast fallback model whose NaN forecast marks a series on which the real model raised."""

    alias = "no_forecast"

    def new(self) -> _NoForecast:
        return self

    def forecast(self, *, h: int, **_: Any) -> dict[str, FloatArray]:
        return {"mean": np.full(h, np.nan)}


class StatsForecastModel:
    """A statsforecast model as a :class:`~almanac.engine.models.base.Forecaster`.

    Series with at least two seasons of history get the model built with ``season_length``; shorter ones
    get the non-seasonal model, because one season is not enough to estimate seasonal states. ``fit`` only
    keeps the training data: statsforecast's memory-efficient ``forecast`` fits and predicts in one pass,
    so the work happens in ``predict``. Forecasts are clipped at zero; failed series are NaN.
    """

    def __init__(self, name: str, make: ModelMaker, *, season_length: int = 1, n_jobs: int = 1) -> None:
        if season_length < 1 or n_jobs < 1:
            raise ValueError("season_length and n_jobs must be positive")
        self.name = name
        self.make = make
        self.season_length = season_length
        self.n_jobs = n_jobs
        self._data: pd.DataFrame | None = None

    def fit(self, train: pd.DataFrame) -> Self:
        frame = train.sort_values([SERIES, PERIOD], kind="stable")
        self._data = pd.DataFrame(
            {
                "unique_id": frame[SERIES].to_numpy(),
                "ds": ((frame[PERIOD] - pd.Timestamp(0)) // _ONE_WEEK).to_numpy(dtype=np.int64),
                "y": frame[TARGET].to_numpy(dtype="float64"),
            }
        )
        return self

    def predict(self, horizon: int) -> pd.DataFrame:
        check_horizon(horizon)
        if self._data is None:
            raise RuntimeError(f"{self.name}: fit must be called before predict")
        lengths = self._data.groupby("unique_id", sort=True).size()
        series_ids = pd.Index(lengths.index, name=SERIES)
        seasonal = (lengths >= 2 * self.season_length).to_numpy() & (self.season_length > 1)
        values = np.full((len(series_ids), horizon), np.nan)
        for mask, season_length in ((seasonal, self.season_length), (~seasonal, 1)):
            if mask.any():
                values[mask] = self._forecast(series_ids[mask], season_length, horizon)
        return prediction_frame(series_ids, np.maximum(values, 0.0))

    def _forecast(self, series_ids: pd.Index, season_length: int, horizon: int) -> FloatArray:
        assert self._data is not None
        data = self._data.loc[self._data["unique_id"].isin(series_ids)]
        model = self.make(season_length)
        engine = StatsForecast(models=[model], freq=1, n_jobs=self.n_jobs, fallback_model=_NoForecast())
        # Degenerate series make the optimizers emit numeric RuntimeWarnings; their non-finite forecasts
        # are handled by the caller's fallback chain, so the warnings carry no extra information.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            result = engine.forecast(h=horizon, df=data)
        values = result[repr(model)].to_numpy(dtype="float64").reshape(-1, horizon)
        order = pd.Index(result["unique_id"].to_numpy()[::horizon])
        aligned: FloatArray = values[order.get_indexer(series_ids)]
        return aligned


def auto_ets(*, season_length: int, n_jobs: int = 1) -> StatsForecastModel:
    """Automatic ETS (AICc model selection), seasonal for series with two full seasons."""
    return StatsForecastModel(
        "auto_ets", lambda m: AutoETS(season_length=m), season_length=season_length, n_jobs=n_jobs
    )


def auto_theta(*, season_length: int, n_jobs: int = 1) -> StatsForecastModel:
    """Automatic Theta (best of the standard, optimized and dynamic variants)."""
    return StatsForecastModel(
        "auto_theta", lambda m: AutoTheta(season_length=m), season_length=season_length, n_jobs=n_jobs
    )


# The intermittent-demand methods take microseconds per series, far less than starting worker processes,
# so they always run in the calling process.


def croston_sba() -> StatsForecastModel:
    """Croston's method with the Syntetos-Boylan bias correction."""
    return StatsForecastModel("croston_sba", lambda _: CrostonSBA())


def tsb(*, alpha_d: float = 0.1, alpha_p: float = 0.1) -> StatsForecastModel:
    """Teunter-Syntetos-Babai: smoothed demand size times smoothed demand probability."""
    return StatsForecastModel("tsb", lambda _: TSB(alpha_d=alpha_d, alpha_p=alpha_p))


def adida() -> StatsForecastModel:
    """Aggregate-disaggregate intermittent demand approach."""
    return StatsForecastModel("adida", lambda _: ADIDA())


def imapa() -> StatsForecastModel:
    """Intermittent multiple aggregation prediction algorithm."""
    return StatsForecastModel("imapa", lambda _: IMAPA())
