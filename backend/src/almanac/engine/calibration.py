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
from almanac.engine.types import PERIOD, SERIES, TARGET, quantile_column

FloatArray = npt.NDArray[np.float64]
ScaleFunction = Callable[[pd.DataFrame], pd.Series]
"""Maps a training panel (rows up to the origin) to each series' scale ``s_i(o)``, indexed by series_id."""

DEMAND_CLASS = "demand_class"
SCALE = "scale"
ERROR = "error"
ALL_CLASSES = "all"

_PATH_CHUNK_VALUES = 8_000_000
_ONE_WEEK = pd.Timedelta(weeks=1)


def level_scale(
    train: pd.DataFrame, *, window: int = 13, floor: float = 0.1, relative_floor: float = 0.0
) -> pd.Series:
    """Default ``s_i(o)``: mean weekly demand in the last ``window`` weeks to the origin, at least ``floor``
    and at least ``relative_floor`` times the series' mean demand in the weeks it sold (all weeks to the
    origin).

    A recent level tracks the size of the errors a series makes now; the floors keep series that have not
    sold lately from producing unbounded scaled errors. The absolute floor is in units, so for a series
    that sells in lots of 50 but not in the last ``window`` weeks it still yields errors of 500 scales; the
    relative floor ties the scale to the series' own order size instead. Series shorter than ``window`` use
    all their weeks.
    """
    if window < 1 or floor <= 0 or relative_floor < 0:
        raise ValueError("window and floor must be positive and relative_floor non-negative")
    frame = train[[SERIES, PERIOD, TARGET]].sort_values([SERIES, PERIOD], kind="stable")
    recent = frame.groupby(SERIES, sort=True).tail(window).groupby(SERIES, sort=True)[TARGET].mean()
    scale = recent.clip(lower=floor)
    if relative_floor > 0:
        selling = frame[TARGET].where(frame[TARGET] > 0)
        typical = selling.groupby(frame[SERIES], sort=True).mean().fillna(0.0)
        scale = scale.clip(lower=relative_floor * typical.reindex(scale.index))
    return scale.rename(SCALE)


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


def pit_hits(cdf_below: npt.ArrayLike, cdf_at: npt.ArrayLike, level: float) -> FloatArray:
    """Probability that the randomized PIT of an actual is at most ``level``.

    ``cdf_below`` and ``cdf_at`` are the forecast distribution's ``F(y-) = P(Y < y)`` and ``F(y) = P(Y <= y)``
    at the actual ``y``. The randomized PIT ``F(y-) + U (F(y) - F(y-))``, ``U`` uniform, is uniform for a
    calibrated forecast even when the distribution has atoms (zero demand), where ``P(y <= q_level)``
    counts every tie as a hit and ``P(y < q_level)`` none. The expectation over ``U`` is returned instead
    of a draw, so the result is deterministic: ``clip((level - F(y-)) / (F(y) - F(y-)), 0, 1)``, or
    ``1[F(y) <= level]`` where the two are equal.
    """
    below = np.asarray(cdf_below, dtype=np.float64)
    at = np.asarray(cdf_at, dtype=np.float64)
    width = at - below
    tied = width > 0
    fraction = np.clip((level - below) / np.where(tied, width, 1.0), 0.0, 1.0)
    hits: FloatArray = np.where(tied, fraction, (at <= level).astype(np.float64))
    return hits


def _origin_groups(
    test_origin: pd.Timestamp, earlier: Sequence[pd.Timestamp], horizon: int
) -> list[tuple[list[pd.Timestamp], list[int]]]:
    """Targets over the first ``k`` weeks grouped by the origins whose first ``k`` actuals were all known at
    the test origin (``origin + k weeks <= test_origin``); groups without such an origin are left out."""
    groups: list[tuple[list[pd.Timestamp], list[int]]] = []
    for k in range(1, horizon + 1):
        eligible = [o for o in earlier if o + k * _ONE_WEEK <= test_origin]
        if not eligible:
            break
        if groups and groups[-1][0] == eligible:
            groups[-1][1].append(k)
        else:
            groups.append((eligible, [k]))
    return groups


def holdout_forecasts(
    errors: pd.DataFrame,
    *,
    quantiles: Sequence[float],
    n_paths: int = 1000,
    sum_lengths: Sequence[int] = (4, 8, 13),
    min_pool_size: int = 50,
    seed: int = 0,
) -> pd.DataFrame:
    """Sample-path forecasts for the latest origin of :func:`scaled_errors`, built strictly out of sample.

    The test origin ``t`` is the latest origin in ``errors``. A target over the first ``k`` weeks after it
    (week ``k`` alone, or the sum of weeks ``1..k`` for ``k`` in ``sum_lengths``) draws from the first
    ``k`` steps of the error vectors of origins ``o`` with ``o + k weeks <= t``: every actual inside them
    was known at ``t``. A vector from a closer origin also holds errors of weeks after ``t``, the weeks
    being scored, so using it would let the scored outcomes into their own intervals. Targets with no
    such origin (for example the last steps when backtest origins are fewer than a horizon apart) are left
    out. Paths for each group of targets with the same eligible origins are drawn once, from the series'
    backtest forecast and scale at ``t``.

    Returns one row per test series and target: ``series_id``, ``demand_class`` and ``scale`` at ``t``,
    ``aggregation`` (``step`` or ``sum``), ``k``, the actual ``y``, the point forecast ``mean``, one
    column per quantile (see :func:`almanac.engine.types.quantile_column`), ``cdf_below`` and ``cdf_at``
    (the share of paths below and at most the actual, for :func:`pit_hits`) and ``pool_origins``, the
    number of origins drawn from.
    """
    if errors.empty:
        raise ValueError("coverage validation needs backtest errors")
    origins = sorted(pd.Timestamp(o) for o in errors[ORIGIN].unique())
    test_origin, earlier = origins[-1], origins[:-1]
    horizon = int(errors[STEP].max())
    groups = _origin_groups(test_origin, earlier, horizon)
    if not groups:
        raise ValueError("coverage validation needs backtest errors from an earlier origin")
    test = errors.loc[errors[ORIGIN] == test_origin]
    actual = _unit_matrix(test, TARGET, horizon).to_numpy(dtype="float64")
    point = _unit_matrix(test, MEAN, horizon).to_numpy(dtype="float64")
    units = test.groupby([ORIGIN, SERIES], sort=True)[[SCALE, DEMAND_CLASS]].first()
    series_ids = units.index.get_level_values(SERIES).to_numpy()
    rng = np.random.default_rng(seed)
    frames = []
    for pool_origins, lengths in groups:
        longest = max(lengths)
        pool_errors = errors.loc[errors[ORIGIN].isin(pool_origins) & (errors[STEP] <= longest)]
        pools = build_pools(pool_errors, horizon=longest, min_pool_size=min_pool_size)
        paths = sample_paths(
            point[:, :longest],
            units[SCALE].to_numpy(),
            units[DEMAND_CLASS].tolist(),
            pools,
            n_paths=n_paths,
            rng=rng,
        )
        targets = [("step", k, actual[:, k - 1], point[:, k - 1], paths[:, :, k - 1]) for k in lengths]
        targets += [
            ("sum", k, actual[:, :k].sum(axis=1), point[:, :k].sum(axis=1), paths[:, :, :k].sum(axis=2))
            for k in sum_lengths
            if k in lengths
        ]
        for aggregation, k, target_actual, target_mean, target_paths in targets:
            observed = target_actual.astype(np.float32)[:, None]
            frame = pd.DataFrame(
                {
                    SERIES: series_ids,
                    DEMAND_CLASS: units[DEMAND_CLASS].to_numpy(),
                    SCALE: units[SCALE].to_numpy(),
                    "aggregation": aggregation,
                    "k": k,
                    TARGET: target_actual,
                    MEAN: target_mean,
                }
            )
            values = np.quantile(target_paths, quantiles, axis=1).astype(np.float64)
            for q, column in zip(quantiles, values, strict=True):
                frame[quantile_column(q)] = column
            frame["cdf_below"] = (target_paths < observed).mean(axis=1)
            frame["cdf_at"] = (target_paths <= observed).mean(axis=1)
            frame["pool_origins"] = len(pool_origins)
            frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def _coverage_rows(forecasts: pd.DataFrame, quantiles: Sequence[float]) -> list[dict[str, float | str]]:
    """Quantile hit rates and central-interval coverage of one group of :func:`holdout_forecasts` rows."""
    actual = forecasts[TARGET].to_numpy(dtype="float64")
    below = forecasts["cdf_below"].to_numpy(dtype="float64")
    at = forecasts["cdf_at"].to_numpy(dtype="float64")

    def value(q: float) -> FloatArray:
        return forecasts[quantile_column(q)].to_numpy(dtype="float64")

    rows: list[dict[str, float | str]] = [
        {
            "kind": "quantile",
            "nominal": q,
            "observed": float(pit_hits(below, at, q).mean()),
            "observed_closed": float((actual <= value(q)).mean()),
            "observed_open": float((actual < value(q)).mean()),
        }
        for q in quantiles
    ]
    for lower, upper in interval_pairs(quantiles):
        low, high = value(lower), value(upper)
        rows.append(
            {
                "kind": f"interval_{interval_name(lower, upper)}",
                "nominal": upper - lower,
                "observed": float((pit_hits(below, at, upper) - pit_hits(below, at, lower)).mean()),
                "observed_closed": float(((actual >= low) & (actual <= high)).mean()),
                "observed_open": float(((actual > low) & (actual < high)).mean()),
            }
        )
    return rows


def coverage_table(forecasts: pd.DataFrame, *, quantiles: Sequence[float]) -> pd.DataFrame:
    """Coverage of :func:`holdout_forecasts` rows for all series (``demand_class`` ``all``) and per class.

    One row per class, target (``aggregation``, ``k``) and ``kind``: ``quantile`` rows give hit rates
    against ``nominal`` = q, ``interval_<pct>`` rows the coverage of a central interval. ``observed`` uses
    the randomized PIT (:func:`pit_hits`), which counts ties at a quantile (zero demand at a zero quantile)
    in proportion; ``observed_closed`` (``y <= q``, closed intervals) and ``observed_open`` (``y < q``, open
    intervals) are the two tie conventions, which bracket it. ``n`` is the number of series scored.
    """
    rows: list[dict[str, Any]] = []
    for (aggregation, k), target in forecasts.groupby(["aggregation", "k"], sort=False):
        groups = [(ALL_CLASSES, target)]
        groups += [(str(name), group) for name, group in target.groupby(DEMAND_CLASS, sort=True)]
        for name, members in groups:
            labels = {DEMAND_CLASS: name, "aggregation": aggregation, "k": k, "n": len(members)}
            rows.extend({**labels, **row} for row in _coverage_rows(members, quantiles))
    return pd.DataFrame(rows)


def validate_coverage(
    errors: pd.DataFrame,
    *,
    quantiles: Sequence[float],
    n_paths: int = 1000,
    sum_lengths: Sequence[int] = (4, 8, 13),
    min_pool_size: int = 50,
    seed: int = 0,
) -> pd.DataFrame:
    """Out-of-sample coverage of the sample paths built from :func:`scaled_errors`: the
    :func:`coverage_table` of :func:`holdout_forecasts` for the latest origin."""
    forecasts = holdout_forecasts(
        errors,
        quantiles=quantiles,
        n_paths=n_paths,
        sum_lengths=sum_lengths,
        min_pool_size=min_pool_size,
        seed=seed,
    )
    return coverage_table(forecasts, quantiles=quantiles)
