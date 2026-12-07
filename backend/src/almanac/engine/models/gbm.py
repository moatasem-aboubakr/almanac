"""Global LightGBM forecaster: one model over all series, direct multi-horizon.

Training examples are (series, origin, step) triples taken from past origins inside the training panel: the
features describe the series at the example's origin only, the step is a feature, and the target is the
demand ``step`` weeks later divided by the series' level at that origin. Every target week is at or before
the fit origin, so nothing after it is used. One model then forecasts every series and step from the last
week. Forecasts are multiplied back by the series' current level and clipped at zero.

The level is the mean weekly demand over the last ``level_window`` weeks, or over all weeks when that is
zero. A series that has never sold has no level and gets NaN forecasts, so the pipeline falls back for it;
so does every series when there are too few training examples to fit a model.

Like :class:`~almanac.engine.models.statistical.StatsForecastModel`, ``fit`` only prepares the history
matrices; the model is trained in ``predict``, for the steps it is asked for.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Self

import lightgbm as lgb
import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.models.base import FloatArray, check_horizon, prediction_frame
from almanac.engine.types import IN_STOCK, PERIOD, PRICE, SERIES, TARGET

BoolArray = npt.NDArray[np.bool_]
IntArray = npt.NDArray[np.intp]
Float32Array = npt.NDArray[np.float32]
Objective = Literal["tweedie", "l2"]

STATIC_PREFIX = "static_"
LAGS = 13
MEAN_WINDOWS: tuple[int, ...] = (4, 13, 26, 52)
STD_WINDOWS: tuple[int, ...] = (13, 52)
ZERO_WINDOWS: tuple[int, ...] = (13, 52)
PRICE_WINDOWS: tuple[int, ...] = (13, 52)

_ONE_WEEK = pd.Timedelta(weeks=1)


@dataclass(frozen=True, slots=True)
class _History:
    """The training panel as matrices aligned on the last week (column ``-1``), NaN before a series starts.

    ``static`` holds one integer code per series and ``static_*`` column (NaN when missing).
    """

    series_ids: pd.Index
    y: FloatArray
    observed: BoolArray
    price: FloatArray | None
    in_stock: BoolArray | None
    static: FloatArray
    static_names: tuple[str, ...]
    last_period: pd.Timestamp

    @property
    def weeks(self) -> int:
        return int(self.y.shape[1])


def _aligned(
    frame: pd.DataFrame, column: str, codes: IntArray, columns: IntArray, shape: tuple[int, int]
) -> FloatArray:
    matrix = np.full(shape, np.nan)
    matrix[codes, columns] = frame[column].to_numpy(dtype="float64")
    return matrix


def _history(train: pd.DataFrame, *, use_price: bool, use_static: bool) -> _History:
    frame = train.sort_values([SERIES, PERIOD], kind="stable")
    codes, ids = pd.factorize(frame[SERIES], sort=True)
    last_period = pd.Timestamp(frame[PERIOD].max())
    columns = ((frame[PERIOD] - last_period) // _ONE_WEEK).to_numpy(dtype=np.intp)
    width = int(-columns.min()) + 1 if len(frame) else 0
    columns = columns + width - 1
    shape = (len(ids), width)
    y = _aligned(frame, TARGET, codes, columns, shape)
    price = _aligned(frame, PRICE, codes, columns, shape) if use_price and PRICE in frame.columns else None
    in_stock = None
    if IN_STOCK in frame.columns:
        in_stock = np.ones(shape, dtype=bool)
        in_stock[codes, columns] = frame[IN_STOCK].to_numpy(dtype=bool)
    names = tuple(sorted(c for c in frame.columns if c.startswith(STATIC_PREFIX))) if use_static else ()
    static = np.full((len(ids), len(names)), np.nan)
    firsts = frame.groupby(codes, sort=True)[list(names)].first()
    for j, name in enumerate(names):
        level_codes, _ = pd.factorize(firsts[name].astype("string"), sort=True)
        static[:, j] = np.where(level_codes >= 0, level_codes, np.nan)
    return _History(
        series_ids=pd.Index(ids, name=SERIES),
        y=y,
        observed=~np.isnan(y),
        price=price,
        in_stock=in_stock,
        static=static,
        static_names=names,
        last_period=last_period,
    )


def _ratio(numerator: FloatArray, denominator: FloatArray) -> FloatArray:
    out = np.full(numerator.shape, np.nan)
    np.divide(numerator, denominator, out=out, where=denominator > 0)
    return out


def _window_mean(values: FloatArray, observed: BoolArray, window: int) -> FloatArray:
    """Mean of each row's observed entries among its last ``window`` columns (NaN if there are none)."""
    count = observed[:, -window:].sum(axis=1).astype(np.float64)
    return _ratio(np.where(observed[:, -window:], values[:, -window:], 0.0).sum(axis=1), count)


def _last_index(mask: BoolArray) -> FloatArray:
    """Column of the last True entry in each row, NaN when there is none."""
    width = mask.shape[1]
    last = width - 1 - np.argmax(mask[:, ::-1], axis=1)
    return np.where(mask.any(axis=1), last, np.nan)


class LightGBMForecaster:
    """Global, direct multi-horizon LightGBM point forecaster (see the module docstring).

    ``objective`` is ``"tweedie"`` (variance power 1.5) or ``"l2"``, both on the scaled target. ``use_price``
    adds the last price relative to its 13- and 52-week means when the panel has a ``price`` column;
    ``use_calendar`` adds the week of year of the target week and demand in the same weeks one season
    earlier (off by default: it made VN1 development RMSSE worse, see research/results/vn1/DEV_SUMMARY.md);
    ``use_static`` adds the panel's ``static_*`` columns as categorical features. Example origins run back
    ``origin_lookback`` weeks from the fit origin every ``origin_step`` weeks, and at most ``max_examples``
    examples (a seeded uniform sample) are used. Training is deterministic for a fixed
    ``seed`` and ``num_threads``. After ``predict``, ``training_examples_`` is the number of examples used
    and ``booster_`` the trained model (None when there were too few examples).
    """

    def __init__(
        self,
        *,
        name: str = "lightgbm",
        objective: Objective = "tweedie",
        use_price: bool = True,
        use_calendar: bool = False,
        use_static: bool = True,
        season_length: int = 52,
        level_window: int = 13,
        n_estimators: int = 400,
        learning_rate: float = 0.05,
        num_leaves: int = 63,
        min_data_in_leaf: int = 100,
        origin_step: int = 2,
        origin_lookback: int = 104,
        max_examples: int = 1_000_000,
        min_examples: int = 100,
        seed: int = 0,
        num_threads: int = 2,
    ) -> None:
        if objective not in ("tweedie", "l2"):
            raise ValueError(f"objective must be 'tweedie' or 'l2', got {objective!r}")
        positive = (season_length, level_window, n_estimators, num_leaves, min_data_in_leaf, origin_step)
        if min(positive) < 1 or origin_lookback < 1 or min_examples < 1 or max_examples < min_examples:
            raise ValueError("sizes must be positive and max_examples at least min_examples")
        if num_threads < 1 or learning_rate <= 0:
            raise ValueError("num_threads and learning_rate must be positive")
        self.name = name
        self.objective: Objective = objective
        self.use_price = use_price
        self.use_calendar = use_calendar
        self.use_static = use_static
        self.season_length = season_length
        self.level_window = level_window
        self.n_estimators = n_estimators
        self.learning_rate = learning_rate
        self.num_leaves = num_leaves
        self.min_data_in_leaf = min_data_in_leaf
        self.origin_step = origin_step
        self.origin_lookback = origin_lookback
        self.max_examples = max_examples
        self.min_examples = min_examples
        self.seed = seed
        self.num_threads = num_threads
        self.training_examples_: int | None = None
        self.booster_: lgb.Booster | None = None
        self._history: _History | None = None

    # --- public protocol ------------------------------------------------------------------------------

    def fit(self, train: pd.DataFrame) -> Self:
        self._history = _history(train, use_price=self.use_price, use_static=self.use_static)
        self.training_examples_ = None
        self.booster_ = None
        return self

    def predict(self, horizon: int) -> pd.DataFrame:
        check_horizon(horizon)
        if self._history is None:
            raise RuntimeError(f"{self.name}: fit must be called before predict")
        history = self._history
        n_series = len(history.series_ids)
        values = np.full((n_series, horizon), np.nan)
        training = self._training_set(history, horizon)
        self.training_examples_ = 0 if training is None else len(training[1])
        if training is None:
            return prediction_frame(history.series_ids, values)
        features, target, static_levels = training
        booster = self.booster_ = self._train(features, target)

        origin = history.weeks - 1
        block, level = self._origin_block(history, origin)
        usable = np.flatnonzero(np.isfinite(level))
        static = self._static_block(history, usable, static_levels)
        for step in range(1, horizon + 1):
            rows = np.concatenate(
                [block[usable], self._step_block(history, usable, origin, step, level), static], axis=1
            )
            values[usable, step - 1] = booster.predict(rows, num_threads=self.num_threads) * level[usable]
        return prediction_frame(history.series_ids, np.maximum(values, 0.0))

    # --- features -------------------------------------------------------------------------------------

    def feature_names(self) -> list[str]:
        """Names of the model's input columns, in order (static columns depend on the fitted panel)."""
        names = [f"lag_{k}" for k in range(LAGS)]
        names += [f"mean_{w}" for w in MEAN_WINDOWS] + [f"std_{w}" for w in STD_WINDOWS]
        names += [f"zero_share_{w}" for w in ZERO_WINDOWS]
        names += ["zero_share_all", "weeks_since_sale", "history_weeks", "adi", "cv2", "log_level"]
        if self._has_price():
            names += [f"price_ratio_{w}" for w in PRICE_WINDOWS]
        names.append("step")
        if self.use_calendar:
            names += ["target_week_of_year", "last_season", "last_season_3"]
        if self._history is not None:
            names += list(self._history.static_names)
        return names

    def _has_price(self) -> bool:
        return self._history is not None and self._history.price is not None

    def _level(self, history: _History, origin: int) -> FloatArray:
        y = history.y[:, : origin + 1]
        seen = history.observed[:, : origin + 1]
        recent = _window_mean(y, seen, self.level_window)
        level = np.where(recent > 0, recent, _window_mean(y, seen, origin + 1))
        return np.where(level > 0, level, np.nan)

    def _origin_block(self, history: _History, origin: int) -> tuple[FloatArray, FloatArray]:
        """Step-independent features of every series at ``origin`` and its level (NaN if it has none)."""
        level = self._level(history, origin)
        seen = history.observed[:, : origin + 1]
        values = np.where(seen, history.y[:, : origin + 1], 0.0)
        sold = values > 0
        columns: list[FloatArray] = [
            (history.y[:, origin - k] if origin - k >= 0 else np.full(len(level), np.nan)) / level
            for k in range(LAGS)
        ]
        columns.extend(_window_mean(values, seen, w) / level for w in MEAN_WINDOWS)
        for w in STD_WINDOWS:
            mean = _window_mean(values, seen, w)
            std = np.sqrt(np.maximum(_window_mean(values**2, seen, w) - mean**2, 0.0))
            columns.append(np.where(seen[:, -w:].sum(axis=1) >= 2, std, np.nan) / level)
        columns.extend(1.0 - _window_mean(sold.astype(np.float64), seen, w) for w in ZERO_WINDOWS)
        sales = sold.sum(axis=1).astype(np.float64)
        columns.append(1.0 - _ratio(sales, seen.sum(axis=1).astype(np.float64)))
        columns.append(origin - _last_index(sold))
        started = np.maximum.accumulate(sold, axis=1).sum(axis=1).astype(np.float64)
        columns.append(started)
        columns.append(_ratio(started, sales))
        size_mean = _ratio(values.sum(axis=1), sales)
        size_var = _ratio((values**2).sum(axis=1) - sales * size_mean**2, sales - 1.0)
        columns.append(np.where(sales >= 2, _ratio(size_var, size_mean**2), np.nan))
        columns.append(np.log(level))
        if history.price is not None:
            columns.extend(self._price_columns(history.price[:, : origin + 1]))
        return np.column_stack(columns), level

    @staticmethod
    def _price_columns(price: FloatArray) -> list[FloatArray]:
        known = np.isfinite(price) & (price > 0)
        last_column = _last_index(known)
        rows = np.flatnonzero(np.isfinite(last_column))
        last = np.full(price.shape[0], np.nan)
        last[rows] = price[rows, last_column[rows].astype(np.intp)]
        return [last / _window_mean(price, known, w) for w in PRICE_WINDOWS]

    def _step_block(
        self, history: _History, rows: IntArray, origin: int, step: int, level: FloatArray
    ) -> FloatArray:
        """Step-dependent features of ``rows`` at ``origin`` for the target week ``origin + step``."""
        columns = [np.full(len(rows), float(step))]
        if self.use_calendar:
            target_period = history.last_period + (origin + step - (history.weeks - 1)) * _ONE_WEEK
            columns.append(np.full(len(rows), float(target_period.isocalendar().week)))
            centre = origin + step - self.season_length
            near = [c for c in (centre - 1, centre, centre + 1) if 0 <= c <= origin]
            same = history.y[rows, centre] if 0 <= centre <= origin else np.full(len(rows), np.nan)
            columns.append(same / level[rows])
            if near:
                window = history.y[np.ix_(rows, np.asarray(near, dtype=np.intp))]
                seen = ~np.isnan(window)
                mean = _ratio(np.where(seen, window, 0.0).sum(axis=1), seen.sum(axis=1).astype(np.float64))
            else:
                mean = np.full(len(rows), np.nan)
            columns.append(mean / level[rows])
        return np.column_stack(columns)

    @staticmethod
    def _static_block(history: _History, rows: IntArray, levels: list[set[float]]) -> FloatArray:
        """Static codes of ``rows``; levels that no training example had become missing."""
        block = history.static[rows].copy()
        for j, seen in enumerate(levels):
            block[~np.isin(block[:, j], list(seen)), j] = np.nan
        return block

    # --- training -------------------------------------------------------------------------------------

    def _origins(self, history: _History) -> list[int]:
        last = history.weeks - 2
        first = max(history.weeks - 1 - self.origin_lookback, 0)
        return list(range(last, first - 1, -self.origin_step))[::-1]

    def _training_set(
        self, history: _History, horizon: int
    ) -> tuple[Float32Array, Float32Array, list[set[float]]] | None:
        """Features, scaled targets and the static levels present, or None with too few examples."""
        candidates: dict[int, list[tuple[int, IntArray]]] = {}
        for origin in self._origins(history):
            usable = np.isfinite(self._level(history, origin)) & history.observed[:, origin]
            steps = candidates.setdefault(origin, [])
            for step in range(1, min(horizon, history.weeks - 1 - origin) + 1):
                target = usable & history.observed[:, origin + step]
                if history.in_stock is not None:
                    target &= history.in_stock[:, origin + step]
                steps.append((step, np.flatnonzero(target)))
        total = sum(len(rows) for steps in candidates.values() for _, rows in steps)
        if total < self.min_examples:
            return None
        keep = np.ones(total, dtype=bool)
        if total > self.max_examples:
            keep[:] = False
            keep[np.random.default_rng(self.seed).choice(total, size=self.max_examples, replace=False)] = True

        blocks: list[FloatArray] = []
        targets: list[FloatArray] = []
        statics: list[FloatArray] = []
        offset = 0
        for origin, steps in candidates.items():
            chosen = []
            for step, rows in steps:
                chosen.append((step, rows[keep[offset : offset + len(rows)]]))
                offset += len(rows)
            if not any(len(rows) for _, rows in chosen):
                continue
            block, level = self._origin_block(history, origin)
            for step, rows in chosen:
                if not len(rows):
                    continue
                blocks.append(
                    np.concatenate(
                        [block[rows], self._step_block(history, rows, origin, step, level)], axis=1
                    ).astype(np.float32)
                )
                targets.append(history.y[rows, origin + step] / level[rows])
                statics.append(history.static[rows])
        static = np.concatenate(statics)
        static_levels = [set(np.unique(column[np.isfinite(column)]).tolist()) for column in static.T]
        features = np.concatenate([np.concatenate(blocks), static.astype(np.float32)], axis=1)
        return features, np.concatenate(targets).astype(np.float32), static_levels

    def _train(self, features: Float32Array, target: Float32Array) -> lgb.Booster:
        params: dict[str, object] = {
            "objective": self.objective,
            "learning_rate": self.learning_rate,
            "num_leaves": self.num_leaves,
            "min_data_in_leaf": self.min_data_in_leaf,
            "feature_fraction": 0.8,
            "bagging_fraction": 0.8,
            "bagging_freq": 1,
            "lambda_l2": 1.0,
            "seed": self.seed,
            "num_threads": self.num_threads,
            "deterministic": True,
            "force_row_wise": True,
            "verbosity": -1,
        }
        if self.objective == "tweedie":
            params["tweedie_variance_power"] = 1.5
        assert self._history is not None
        names = self.feature_names()
        dataset = lgb.Dataset(
            features,
            label=target,
            feature_name=names,
            categorical_feature=list(self._history.static_names),
            free_raw_data=True,
        )
        return lgb.train(params, dataset, num_boost_round=self.n_estimators)
