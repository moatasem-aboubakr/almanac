"""Data contracts of the forecasting engine.

The engine exchanges pandas data frames with fixed column names and small frozen dataclasses. Every public
function of the engine documents which of these it takes and returns, so the worker, the API and the
offline benchmark all speak the same format.

Panel format (weekly demand, long layout)
-----------------------------------------
One row per series and week:

* ``series_id`` (str): the SKU code, unique within one panel.
* ``period`` (datetime64[ns]): the Monday that starts the week.
* ``y`` (float64): units demanded in the week, non-negative.
* ``price`` (float64, optional): average selling price in the week; NaN when nothing sold.
* ``in_stock`` (bool, optional): False when the item was out of stock for at least part of the week,
  so ``y`` is a lower bound of demand (censored).

A panel is *regular*: each series has one row for every week from its first week to the panel's last week,
with zeros where nothing sold. :func:`almanac.engine.calendar.regularize` produces one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import numpy as np
import pandas as pd

SERIES = "series_id"
PERIOD = "period"
TARGET = "y"
PRICE = "price"
IN_STOCK = "in_stock"

DEFAULT_QUANTILES: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95)


class DemandClass(StrEnum):
    """Syntetos-Boylan-Croston demand pattern, plus a class for series too short to classify."""

    SMOOTH = "smooth"
    ERRATIC = "erratic"
    INTERMITTENT = "intermittent"
    LUMPY = "lumpy"
    SHORT = "short"


@dataclass(frozen=True, slots=True)
class ForecastConfig:
    """Settings of one forecast run. Defaults are the frozen production configuration
    (research/results/FROZEN_CONFIG.json).

    ``residual_cap_quantile``: scaled backtest errors are clipped at this quantile of the pool's absolute
    errors (None: uncapped). ``recalibrate``: published quantiles are read at path levels whose
    out-of-sample PIT hit rate in the backtest equals the nominal level, per demand class when
    ``recalibration_by_class`` and the class has at least ``recalibration_min_rows`` rows, else pooled;
    only nominal levels below ``recalibrate_below`` are mapped (0.5: the lower tail; 1.0: every level).
    """

    horizon: int = 13
    quantiles: tuple[float, ...] = DEFAULT_QUANTILES
    season_length: int = 52
    backtest_windows: int = 4
    backtest_step: int = 4
    candidate_models: tuple[str, ...] = ()
    n_sample_paths: int = 1000
    min_history: int = 8
    seed: int = 0
    residual_cap_quantile: float | None = 0.99
    recalibrate: bool = True
    recalibration_by_class: bool = True
    recalibration_min_rows: int = 500
    recalibrate_below: float = 0.5

    def __post_init__(self) -> None:
        if not 1 <= self.horizon <= 52:
            raise ValueError("horizon must be between 1 and 52 weeks")
        increasing = list(self.quantiles) == sorted(set(self.quantiles))
        if not increasing or any(not 0.0 < q < 1.0 for q in self.quantiles):
            raise ValueError("quantiles must be strictly increasing values in (0, 1)")
        if self.backtest_windows < 1 or self.backtest_step < 1:
            raise ValueError("backtest_windows and backtest_step must be positive")
        if self.n_sample_paths < 100:
            raise ValueError("n_sample_paths must be at least 100")
        if self.residual_cap_quantile is not None and not 0.5 <= self.residual_cap_quantile <= 1.0:
            raise ValueError("residual_cap_quantile must be in [0.5, 1] or None")
        if self.recalibration_min_rows < 1:
            raise ValueError("recalibration_min_rows must be positive")
        if not 0.0 < self.recalibrate_below <= 1.0:
            raise ValueError("recalibrate_below must be in (0, 1]")


@dataclass(frozen=True, slots=True)
class ForecastOutput:
    """Result of :func:`almanac.engine.pipeline.forecast`.

    * ``forecasts``: one row per series and step with columns ``series_id``, ``step`` (1..horizon),
      ``period``, ``mean`` and one column per quantile named ``q0.05``, ``q0.5`` ... (see
      :func:`quantile_column`).
    * ``sample_paths``: float32 array of shape (n_series, n_sample_paths, horizon), non-negative, rows in the
      order of ``series_index``. Lead-time demand quantiles are taken from sums over these paths.
    * ``series_index``: the series_id of each first-axis entry of ``sample_paths``.
    * ``series_report``: one row per series: ``series_id``, ``demand_class``, ``history_weeks``, ``model``
      (the model whose forecast was used), ``fallback`` (reason if the preferred model failed, else empty)
      and backtest error columns.
    * ``report``: JSON-serializable run report: configuration, data fingerprint, engine version, backtest
      metrics per model and demand class, interval coverage, selected model per class, timings.
    """

    forecasts: pd.DataFrame
    sample_paths: np.ndarray
    series_index: pd.Index
    series_report: pd.DataFrame
    report: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class StockPosition:
    """Inventory state and planning parameters of one SKU at the forecast origin.

    ``on_order`` lists (arrival_week, quantity) pairs, where arrival_week 1 means the units are on the shelf
    at the start of the first forecast week. ``lead_time`` is in whole weeks between placing an order and
    receiving it. Exactly one of ``service_level`` or the (``holding_cost``, ``shortage_cost``) pair drives
    the target; when costs are given the target quantile is the critical fractile
    shortage_cost / (shortage_cost + holding_cost).
    """

    series_id: str
    on_hand: float
    lead_time: int
    review_period: int = 1
    on_order: tuple[tuple[int, float], ...] = ()
    service_level: float | None = 0.95
    holding_cost: float | None = None
    shortage_cost: float | None = None
    lost_sales: bool = True
    moq: float = 0.0
    pack_size: float = 1.0
    unit_cost: float | None = None

    def __post_init__(self) -> None:
        if self.lead_time < 0 or self.review_period < 1:
            raise ValueError("lead_time must be >= 0 and review_period >= 1")
        if self.on_hand < 0 or any(q < 0 or w < 1 for w, q in self.on_order):
            raise ValueError("stock quantities must be non-negative and arrivals in week 1 or later")
        if self.pack_size <= 0 or self.moq < 0:
            raise ValueError("pack_size must be positive and moq non-negative")
        uses_costs = self.holding_cost is not None or self.shortage_cost is not None
        if uses_costs:
            if self.holding_cost is None or self.shortage_cost is None:
                raise ValueError("holding_cost and shortage_cost must be given together")
            if self.holding_cost <= 0 or self.shortage_cost <= 0:
                raise ValueError("costs must be positive")
        elif self.service_level is None or not 0.5 <= self.service_level < 1.0:
            raise ValueError("service_level must be in [0.5, 1) when costs are not given")

    @property
    def target_quantile(self) -> float:
        if self.holding_cost is not None and self.shortage_cost is not None:
            return self.shortage_cost / (self.shortage_cost + self.holding_cost)
        assert self.service_level is not None
        return self.service_level


@dataclass(frozen=True, slots=True)
class CleaningReport:
    """Counts of what transaction cleaning changed, for the data-quality report shown to users."""

    input_rows: int
    output_rows: int
    rules: Mapping[str, int] = field(default_factory=dict)
    notes: tuple[str, ...] = ()


def quantile_column(q: float) -> str:
    """Name of the forecast column that holds quantile ``q``: 0.5 -> 'q0.5', 0.05 -> 'q0.05'."""
    return f"q{q:g}"
