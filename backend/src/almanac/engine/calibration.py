"""Forecast uncertainty from a model's own backtest errors: joint scaled-residual sample paths.

For every backtest origin ``o`` and series ``i`` the whole error vector over the horizon,
``e = (y[o+1..o+H] - yhat[o+1..o+H]) / s_i(o)``, is kept together so that sample paths inherit the
dependence between weeks, which lead-time sums need. Vectors are pooled by the series' demand class at the
origin; a class with fewer than ``min_pool_size`` vectors draws from all classes pooled. A production path is
``max(0, yhat + s_i * e)`` for a vector ``e`` drawn with replacement from the series' pool.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.classify import classify
from almanac.engine.metrics import ORIGIN, interval_name, interval_pairs
from almanac.engine.models.base import MEAN, STEP
from almanac.engine.types import PERIOD, SERIES, TARGET

FloatArray = npt.NDArray[np.float64]
ScaleFunction = Callable[[pd.DataFrame], pd.Series]
"""Maps a training panel (rows up to the origin) to each series' scale ``s_i(o)``, indexed by series_id."""

DEMAND_CLASS = "demand_class"
SCALE = "scale"
ERROR = "error"
ALL_CLASSES = "all"

_PATH_CHUNK_VALUES = 8_000_000


def level_scale(train: pd.DataFrame, *, window: int = 13, floor: float = 0.1) -> pd.Series:
    """Default ``s_i(o)``: mean weekly demand in the last ``window`` weeks to the origin, at least ``floor``.

    A recent level tracks the size of the errors a series makes now; the floor keeps series that have not
    sold lately from producing unbounded scaled errors. Series shorter than ``window`` use all their weeks.
    """
    if window < 1 or floor <= 0:
        raise ValueError("window must be positive and floor positive")
    frame = train[[SERIES, PERIOD, TARGET]].sort_values([SERIES, PERIOD], kind="stable")
    recent = frame.groupby(SERIES, sort=True).tail(window)
    return recent.groupby(SERIES, sort=True)[TARGET].mean().clip(lower=floor).rename(SCALE)


def scaled_errors(
    backtest: pd.DataFrame,
    panel: pd.DataFrame,
    *,
    min_history: int,
    scale: ScaleFunction = level_scale,
) -> pd.DataFrame:
    """Scaled backtest errors of one model, with the scale and demand class of each series at each origin.

    ``backtest`` holds one model's rows from :func:`almanac.engine.backtest.run_backtest`. Scale and class
    use only rows with ``period <= origin``. Returns ``origin, series_id, demand_class, step, y, mean, scale,
    error`` for the origin-series pairs whose whole error vector is finite.
    """
    frames = []
    for origin, rows in backtest.groupby(ORIGIN, sort=True):
        train = panel.loc[panel[PERIOD] <= origin]
        classes = classify(train, min_history=min_history).set_index(SERIES)[DEMAND_CLASS]
        frame = rows[[ORIGIN, SERIES, STEP, TARGET, MEAN]].join(scale(train).rename(SCALE), on=SERIES)
        frames.append(frame.join(classes, on=SERIES))
    columns = [ORIGIN, SERIES, DEMAND_CLASS, STEP, TARGET, MEAN, SCALE, ERROR]
    if not frames:
        return pd.DataFrame({column: [] for column in columns})
    errors = pd.concat(frames, ignore_index=True)
    errors[ERROR] = (errors[TARGET] - errors[MEAN]) / errors[SCALE]
    complete = np.isfinite(errors[ERROR]).groupby([errors[ORIGIN], errors[SERIES]]).transform("all")
    result: pd.DataFrame = errors.loc[complete, columns]
    return result.sort_values([ORIGIN, SERIES, STEP], ignore_index=True)


@dataclass(frozen=True, slots=True)
class ResidualPools:
    """Scaled error vectors (n_vectors, horizon) per demand class, and all of them pooled."""

    by_class: Mapping[str, FloatArray]
    pooled: FloatArray
    min_pool_size: int

    def for_class(self, demand_class: str) -> FloatArray:
        vectors = self.by_class.get(demand_class)
        return vectors if vectors is not None and len(vectors) >= self.min_pool_size else self.pooled


def _unit_matrix(errors: pd.DataFrame, value: str, horizon: int) -> pd.DataFrame:
    """One row per origin-series pair, one column per step."""
    wide = errors.pivot(index=[ORIGIN, SERIES], columns=STEP, values=value)
    return wide.reindex(columns=range(1, horizon + 1))


def build_pools(errors: pd.DataFrame, *, horizon: int, min_pool_size: int = 50) -> ResidualPools:
    """Pool the complete error vectors of :func:`scaled_errors` by demand class."""
    if min_pool_size < 1:
        raise ValueError("min_pool_size must be positive")
    vectors = _unit_matrix(errors, ERROR, horizon)
    vectors = vectors.loc[np.isfinite(vectors.to_numpy()).all(axis=1)]
    if vectors.empty:
        raise ValueError("no complete backtest error vectors to build residual pools from")
    classes = errors.groupby([ORIGIN, SERIES], sort=True)[DEMAND_CLASS].first().reindex(vectors.index)
    by_class = {
        str(name): vectors.loc[classes == name].to_numpy(dtype="float64") for name in sorted(classes.unique())
    }
    return ResidualPools(
        by_class=by_class, pooled=vectors.to_numpy(dtype="float64"), min_pool_size=min_pool_size
    )


def _chunks(rows: npt.NDArray[np.intp], size: int) -> Iterator[npt.NDArray[np.intp]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def sample_paths(
    mean: npt.ArrayLike,
    scale: npt.ArrayLike,
    demand_class: Sequence[str],
    pools: ResidualPools,
    *,
    n_paths: int,
    rng: np.random.Generator,
) -> npt.NDArray[np.float32]:
    """Sample paths ``max(0, mean + scale * e)`` of shape (n_series, n_paths, horizon), float32.

    ``mean`` is (n_series, horizon), ``scale`` (n_series,), ``demand_class`` one label per series. Draws
    are made class by class in sorted order and series order, so a seeded ``rng`` gives identical paths.
    """
    point = np.asarray(mean, dtype=np.float64)
    level = np.asarray(scale, dtype=np.float64)
    labels = np.asarray(demand_class, dtype=object)
    n_series, horizon = point.shape
    if level.shape != (n_series,) or labels.shape != (n_series,):
        raise ValueError("scale and demand_class need one entry per series")
    if pools.pooled.shape[1] != horizon:
        raise ValueError("residual vectors and forecasts must have the same horizon")
    paths = np.empty((n_series, n_paths, horizon), dtype=np.float32)
    chunk = max(1, _PATH_CHUNK_VALUES // (n_paths * horizon))
    for name in sorted(set(labels)):
        pool = pools.for_class(name)
        for rows in _chunks(np.flatnonzero(labels == name), chunk):
            draws = pool[rng.integers(0, len(pool), size=(len(rows), n_paths))]
            values = point[rows, None, :] + level[rows, None, None] * draws
            paths[rows] = np.maximum(values, 0.0)
    return paths


def path_quantiles(paths: npt.NDArray[np.floating], quantiles: Sequence[float]) -> FloatArray:
    """Quantiles over the path axis: (n_series, n_paths, horizon) -> (n_series, horizon, n_quantiles)."""
    out = np.empty((paths.shape[0], paths.shape[2], len(quantiles)))
    chunk = max(1, _PATH_CHUNK_VALUES // max(1, paths.shape[1] * paths.shape[2]))
    for rows in _chunks(np.arange(paths.shape[0]), chunk):
        out[rows] = np.moveaxis(np.quantile(paths[rows], quantiles, axis=1), 0, -1)
    return out


def _coverage_rows(
    actual: FloatArray, quantile_values: FloatArray, quantiles: Sequence[float]
) -> list[dict[str, float | str]]:
    """Hit rates ``P(y <= q)`` per quantile and coverage of the central intervals, for one target."""
    rows: list[dict[str, float | str]] = []
    for j, q in enumerate(quantiles):
        hit = actual <= quantile_values[:, j]
        rows.append({"kind": "quantile", "nominal": q, "observed": float(hit.mean())})
    for lower, upper in interval_pairs(quantiles):
        low = quantile_values[:, list(quantiles).index(lower)]
        high = quantile_values[:, list(quantiles).index(upper)]
        inside = (actual >= low) & (actual <= high)
        rows.append(
            {
                "kind": f"interval_{interval_name(lower, upper)}",
                "nominal": upper - lower,
                "observed": float(inside.mean()),
            }
        )
    return rows


def validate_coverage(
    errors: pd.DataFrame,
    *,
    quantiles: Sequence[float],
    n_paths: int = 1000,
    sum_lengths: Sequence[int] = (4, 8, 13),
    min_pool_size: int = 50,
    min_gap_weeks: int = 1,
    seed: int = 0,
) -> pd.DataFrame:
    """Out-of-sample check of the sample paths built from :func:`scaled_errors`.

    Pools come from the origins at least ``min_gap_weeks`` before the latest one; paths are drawn for the
    series of the latest origin from their backtest forecast and scale there, and compared with what
    happened, for each single step and for sums over the first ``k`` weeks (``k`` in ``sum_lengths`` up to
    the horizon). Error vectors from origins less than a horizon earlier cover some of the same calendar
    weeks as the test; ``min_gap_weeks`` equal to the horizon excludes them. Returns one row per demand
    class (and ``all``), target (``aggregation`` ``step`` or ``sum`` with its ``k``) and ``kind``:
    ``quantile`` rows give the hit rate ``P(y <= q)`` against ``nominal`` = q, ``interval_<pct>`` rows the
    coverage of a central interval. ``n`` is the number of series scored.
    """
    if errors.empty or min_gap_weeks < 1:
        raise ValueError("coverage validation needs backtest errors and min_gap_weeks >= 1")
    latest = errors[ORIGIN].max()
    earlier = errors.loc[errors[ORIGIN] <= latest - pd.Timedelta(weeks=min_gap_weeks)]
    if earlier.empty:
        raise ValueError(
            f"coverage validation needs backtest errors from an origin {min_gap_weeks}+ weeks earlier"
        )
    horizon = int(errors[STEP].max())
    pools = build_pools(earlier, horizon=horizon, min_pool_size=min_pool_size)
    test = errors.loc[errors[ORIGIN] == latest]
    actual = _unit_matrix(test, TARGET, horizon).to_numpy(dtype="float64")
    units = test.groupby([ORIGIN, SERIES], sort=True)[[SCALE, DEMAND_CLASS]].first()
    paths = sample_paths(
        _unit_matrix(test, MEAN, horizon).to_numpy(dtype="float64"),
        units[SCALE].to_numpy(),
        units[DEMAND_CLASS].tolist(),
        pools,
        n_paths=n_paths,
        rng=np.random.default_rng(seed),
    )
    targets = [("step", k, actual[:, k - 1], paths[:, :, k - 1]) for k in range(1, horizon + 1)]
    targets += [
        ("sum", k, actual[:, :k].sum(axis=1), paths[:, :, :k].sum(axis=2))
        for k in sum_lengths
        if k <= horizon
    ]
    classes = units[DEMAND_CLASS].to_numpy()
    groups = [(ALL_CLASSES, np.ones(len(classes), dtype=bool))]
    groups += [(str(name), classes == name) for name in sorted(set(classes))]
    rows: list[dict[str, Any]] = []
    for aggregation, k, target_actual, target_paths in targets:
        quantile_values = np.quantile(target_paths, quantiles, axis=1).T.astype(np.float64)
        for name, members in groups:
            labels = {DEMAND_CLASS: name, "aggregation": aggregation, "k": k, "n": int(members.sum())}
            scored = _coverage_rows(target_actual[members], quantile_values[members], quantiles)
            rows.extend({**labels, **row} for row in scored)
    return pd.DataFrame(rows)
