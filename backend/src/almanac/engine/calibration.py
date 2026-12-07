"""Forecast uncertainty from a model's own backtest errors: joint scaled-residual sample paths.

For every backtest origin ``o`` and series ``i`` the whole error vector over the horizon,
``e = (y[o+1..o+H] - yhat[o+1..o+H]) / s_i(o)``, is kept together so that sample paths inherit the
dependence between weeks, which lead-time sums need. Vectors are pooled by the series' demand class at the
origin; a class with fewer than ``min_pool_size`` vectors draws from all classes pooled. A production path is
``max(0, yhat + s_i * e)`` for a vector ``e`` drawn with replacement from the series' pool.

Two corrections, both estimated only from backtest origins (research/results/calibration/SUMMARY.md):

* Residual cap (``cap_quantile`` of :func:`build_pools`): scaled errors are clipped at a quantile of the
  absolute errors of the pool. A series with a tiny scale (one that had not sold lately) can produce a
  scaled error of hundreds of scales; reused for a series with a normal scale, such a vector puts a path
  so far out that a SKU's mean cover demand exceeds its 95th percentile. Production caps at the 99th
  percentile, a deliberate deviation from the plain scale rule.
* Quantile-level recalibration (:class:`QuantileMap`): out-of-sample randomized-PIT hit rates of earlier
  backtest origins give, for each nominal level ``tau``, the path level ``tau'`` whose hit rate is
  ``tau``; published quantiles are the path quantiles at ``tau'``. The sample paths themselves are not
  changed, so inventory decisions (which use the paths) are unaffected.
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
AGGREGATION = "aggregation"
STEP_TARGET = "step"
SUM_TARGET = "sum"
CDF_BELOW = "cdf_below"
CDF_AT = "cdf_at"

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
    """Scaled error vectors (n_vectors, horizon) per demand class, and all of them pooled.

    ``cap`` is the bound the errors were clipped to (None when uncapped)."""

    by_class: Mapping[str, FloatArray]
    pooled: FloatArray
    min_pool_size: int
    cap: float | None = None

    def for_class(self, demand_class: str) -> FloatArray:
        vectors = self.by_class.get(demand_class)
        return vectors if vectors is not None and len(vectors) >= self.min_pool_size else self.pooled


def _unit_matrix(errors: pd.DataFrame, value: str, horizon: int) -> pd.DataFrame:
    """One row per origin-series pair, one column per step."""
    wide = errors.pivot(index=[ORIGIN, SERIES], columns=STEP, values=value)
    return wide.reindex(columns=range(1, horizon + 1))


def build_pools(
    errors: pd.DataFrame, *, horizon: int, min_pool_size: int = 50, cap_quantile: float | None = None
) -> ResidualPools:
    """Pool the complete error vectors of :func:`scaled_errors` by demand class.

    With ``cap_quantile``, every error is clipped to ``[-c, c]``, where ``c`` is that quantile of the
    absolute values of all errors in the pool (all classes and steps): rare huge scaled errors, which come
    from series whose scale was tiny at their origin, are kept as large errors but no longer dominate the
    mean of the paths they are drawn into.
    """
    if min_pool_size < 1:
        raise ValueError("min_pool_size must be positive")
    if cap_quantile is not None and not 0.0 < cap_quantile <= 1.0:
        raise ValueError("cap_quantile must be in (0, 1]")
    vectors = _unit_matrix(errors, ERROR, horizon)
    vectors = vectors.loc[np.isfinite(vectors.to_numpy()).all(axis=1)]
    if vectors.empty:
        raise ValueError("no complete backtest error vectors to build residual pools from")
    values = vectors.to_numpy(dtype="float64")
    cap = None
    if cap_quantile is not None:
        cap = float(np.quantile(np.abs(values), cap_quantile))
        values = np.clip(values, -cap, cap)
    classes = errors.groupby([ORIGIN, SERIES], sort=True)[DEMAND_CLASS].first().reindex(vectors.index)
    labels = classes.to_numpy()
    by_class = {str(name): values[labels == name] for name in sorted(classes.unique())}
    return ResidualPools(by_class=by_class, pooled=values, min_pool_size=min_pool_size, cap=cap)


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


def pit_hits(cdf_below: npt.ArrayLike, cdf_at: npt.ArrayLike, level: float | npt.ArrayLike) -> FloatArray:
    """Probability that the randomized PIT of an actual is at most ``level`` (a scalar, or one level per
    actual, broadcast against ``cdf_below``).

    ``cdf_below`` and ``cdf_at`` are the forecast distribution's ``F(y-) = P(Y < y)`` and ``F(y) = P(Y <= y)``
    at the actual ``y``. The randomized PIT ``F(y-) + U (F(y) - F(y-))``, ``U`` uniform, is uniform for a
    calibrated forecast even when the distribution has atoms (zero demand), where ``P(y <= q_level)``
    counts every tie as a hit and ``P(y < q_level)`` none. The expectation over ``U`` is returned instead
    of a draw, so the result is deterministic: ``clip((level - F(y-)) / (F(y) - F(y-)), 0, 1)``, or
    ``1[F(y) <= level]`` where the two are equal.
    """
    below = np.asarray(cdf_below, dtype=np.float64)
    at = np.asarray(cdf_at, dtype=np.float64)
    levels = np.asarray(level, dtype=np.float64)
    width = at - below
    tied = width > 0
    fraction = np.clip((levels - below) / np.where(tied, width, 1.0), 0.0, 1.0)
    hits: FloatArray = np.where(tied, fraction, (at <= levels).astype(np.float64))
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


def level_column(q: float) -> str:
    """Column of :func:`holdout_forecasts` holding the path level at which quantile ``q`` was read."""
    return f"level_{quantile_column(q)}"


def hit_rate_curve(cdf_below: npt.ArrayLike, cdf_at: npt.ArrayLike, grid: npt.ArrayLike) -> FloatArray:
    """Mean randomized-PIT hit rate (:func:`pit_hits`) of a set of actuals at each path level of ``grid``.

    Non-decreasing in the level by construction: every :func:`pit_hits` term is."""
    below = np.asarray(cdf_below, dtype=np.float64)[:, None]
    at = np.asarray(cdf_at, dtype=np.float64)[:, None]
    levels = np.asarray(grid, dtype=np.float64)
    out = np.empty(len(levels))
    chunk = max(1, 4_000_000 // max(1, below.shape[0]))
    for start in range(0, len(levels), chunk):
        part = levels[start : start + chunk][None, :]
        out[start : start + chunk] = pit_hits(below, at, part).mean(axis=0)
    return out


@dataclass(frozen=True, slots=True)
class QuantileMap:
    """Monotone maps from a nominal quantile level ``tau`` to the path level ``tau'`` to read it at.

    ``hit_rates[aggregation][demand_class]`` is the out-of-sample randomized-PIT hit rate ``H`` of the
    sample paths at each path level of ``grid`` (``aggregation`` is ``step`` for single weeks or ``sum``
    for multi-week sums; ``demand_class`` ``all`` is every class pooled). :meth:`levels` returns
    ``H^-1(tau)``: reading the paths there gives quantiles whose hit rate in those origins was ``tau``.
    A class without its own curve uses the pooled curve; an aggregation without any curve maps every level
    to itself. ``rows`` counts the actual-target pairs behind each curve. Only nominal levels below
    ``mapped_below`` are mapped, and never above it; the others are read at their nominal level (1.0 maps
    every level; production maps the lower tail only, see ENGINE_SPEC.md).
    """

    grid: FloatArray
    hit_rates: Mapping[str, Mapping[str, FloatArray]]
    rows: Mapping[str, Mapping[str, int]]
    min_rows: int
    mapped_below: float = 1.0

    @classmethod
    def identity(cls) -> QuantileMap:
        return cls(grid=np.array([0.0, 1.0]), hit_rates={}, rows={}, min_rows=0)

    def curve(self, aggregation: str, demand_class: str) -> FloatArray | None:
        """The hit-rate curve a series of ``demand_class`` uses for ``aggregation`` (None: identity)."""
        curves = self.hit_rates.get(aggregation, {})
        found = curves.get(demand_class)
        return found if found is not None else curves.get(ALL_CLASSES)

    def levels(
        self,
        nominal: Sequence[float] | npt.ArrayLike,
        *,
        aggregation: str = STEP_TARGET,
        demand_class: str = ALL_CLASSES,
    ) -> FloatArray:
        """Path levels ``H^-1(tau)`` of the nominal levels ``tau``, in [0, 1], non-decreasing in ``tau``."""
        tau = np.asarray(nominal, dtype=np.float64)
        curve = self.curve(aggregation, demand_class)
        if curve is None:
            return tau.copy()
        # A tiny ramp makes H strictly increasing, so flat stretches invert to their lowest level.
        strict = curve * (1.0 - 1e-9) + 1e-9 * self.grid
        inverse = np.clip(np.interp(tau, strict, self.grid), 0.0, 1.0)
        if self.mapped_below >= 1.0:
            return inverse
        # Mapped levels stay at or below the cut and unmapped ones at or above it: still monotone.
        levels: FloatArray = np.where(tau < self.mapped_below, np.minimum(inverse, self.mapped_below), tau)
        return levels

    def structure(self) -> dict[str, list[str]]:
        """The curves the map holds: for each aggregation with a curve, its class names (``all`` is the
        pooled curve). Two maps with the same structure resolve every class to the same kind of curve."""
        return {aggregation: sorted(curves) for aggregation, curves in sorted(self.hit_rates.items())}

    def to_json(self, quantiles: Sequence[float]) -> dict[str, Any]:
        """The mapped levels of ``quantiles`` per aggregation and class, and the rows behind each curve."""
        return {
            "min_rows": self.min_rows,
            "mapped_below": self.mapped_below,
            "levels": {
                aggregation: {
                    name: {
                        quantile_column(q): float(v)
                        for q, v in zip(
                            quantiles,
                            self.levels(quantiles, aggregation=aggregation, demand_class=name),
                            strict=True,
                        )
                    }
                    for name in curves
                }
                for aggregation, curves in self.hit_rates.items()
            },
            "rows": {aggregation: dict(counts) for aggregation, counts in self.rows.items()},
        }


def fit_quantile_map(
    pits: pd.DataFrame,
    *,
    before: pd.Timestamp | None = None,
    by_class: bool = True,
    min_rows: int = 500,
    grid_size: int = 1001,
    mapped_below: float = 1.0,
    like: QuantileMap | None = None,
) -> QuantileMap:
    """Estimate a :class:`QuantileMap` from out-of-sample PIT rows (:func:`holdout_pits`).

    With ``before``, only rows whose scored weeks all precede it are used (``origin + k weeks <=
    before``: week ``k`` alone, or weeks ``1..k`` of a sum), so a map built for a forecast or test origin
    ``before`` never sees an actual at or after it. Single weeks and sums get separate curves. A class
    gets its own curve when ``by_class`` and it has at least ``min_rows`` rows; the pooled curve needs as
    many, or the aggregation maps every level to itself. ``mapped_below`` is passed to the map.

    With ``like``, the curves estimated are exactly those of ``like`` (:meth:`QuantileMap.structure`),
    each from all its rows whatever their number, and ``by_class`` and ``min_rows`` do not choose them: a
    coverage check then validates the structure the published map has (class curves, pooled fallbacks,
    identity), estimated on fewer rows. A curve of ``like`` with no rows here is left out (the class falls
    back to the pooled curve, or the aggregation to the identity), so the structures can still differ.
    """
    if min_rows < 1 or grid_size < 2:
        raise ValueError("min_rows must be positive and grid_size at least 2")
    if not 0.0 < mapped_below <= 1.0:
        raise ValueError("mapped_below must be in (0, 1]")
    rows = pits
    if before is not None and not rows.empty:
        last_week = pd.to_datetime(rows[ORIGIN]) + pd.to_timedelta(7 * rows["k"].astype(int), unit="D")
        rows = rows.loc[(last_week <= pd.Timestamp(before)).to_numpy()]
    grid = np.linspace(0.0, 1.0, grid_size)
    hit_rates: dict[str, dict[str, FloatArray]] = {}
    counts: dict[str, dict[str, int]] = {}
    for aggregation in (STEP_TARGET, SUM_TARGET):
        subset = rows.loc[rows[AGGREGATION] == aggregation] if not rows.empty else rows
        groups: list[tuple[str, pd.DataFrame]] = [(ALL_CLASSES, subset)]
        if (by_class or like is not None) and not subset.empty:
            groups += [(str(name), group) for name, group in subset.groupby(DEMAND_CLASS, sort=True)]
        wanted = set(like.hit_rates.get(aggregation, {})) if like is not None else None
        curves: dict[str, FloatArray] = {}
        sizes: dict[str, int] = {}
        for name, group in groups:
            # With ``like``: its curves, from any number of rows; otherwise every curve with min_rows.
            keep = name in wanted and len(group) > 0 if wanted is not None else len(group) >= min_rows
            if keep:
                curves[name] = hit_rate_curve(group[CDF_BELOW], group[CDF_AT], grid)
                sizes[name] = len(group)
        if ALL_CLASSES in curves:
            hit_rates[aggregation] = curves
            counts[aggregation] = sizes
    return QuantileMap(
        grid=grid, hit_rates=hit_rates, rows=counts, min_rows=min_rows, mapped_below=mapped_below
    )


def recalibrated_quantiles(
    paths: npt.NDArray[np.floating],
    quantiles: Sequence[float],
    demand_class: Sequence[str],
    quantile_map: QuantileMap,
    *,
    aggregation: str = STEP_TARGET,
) -> tuple[FloatArray, FloatArray]:
    """Quantiles of ``paths`` (n_series, n_paths, m) read at each series' mapped levels.

    Returns the quantiles (n_series, m, n_quantiles) and the path levels used (n_series, n_quantiles).
    With :meth:`QuantileMap.identity` this is :func:`path_quantiles`."""
    labels = np.asarray(demand_class, dtype=object)
    if labels.shape != (paths.shape[0],):
        raise ValueError("demand_class needs one entry per series")
    out = np.empty((paths.shape[0], paths.shape[2], len(quantiles)))
    used = np.empty((paths.shape[0], len(quantiles)))
    chunk = max(1, _PATH_CHUNK_VALUES // max(1, paths.shape[1] * paths.shape[2]))
    for name in sorted(set(labels)):
        levels = quantile_map.levels(quantiles, aggregation=aggregation, demand_class=str(name))
        members = np.flatnonzero(labels == name)
        used[members] = levels
        for rows in _chunks(members, chunk):
            out[rows] = np.moveaxis(np.quantile(paths[rows], levels, axis=1), 0, -1)
    return out, used


def holdout_forecasts(
    errors: pd.DataFrame,
    *,
    quantiles: Sequence[float],
    n_paths: int = 1000,
    sum_lengths: Sequence[int] = (4, 8, 13),
    min_pool_size: int = 50,
    seed: int = 0,
    cap_quantile: float | None = None,
    quantile_map: QuantileMap | None = None,
) -> pd.DataFrame:
    """Sample-path forecasts for the latest origin of :func:`scaled_errors`, built strictly out of sample.

    The test origin ``t`` is the latest origin in ``errors``. A target over the first ``k`` weeks after it
    (week ``k`` alone, or the sum of weeks ``1..k`` for ``k`` in ``sum_lengths``) draws from the first
    ``k`` steps of the error vectors of origins ``o`` with ``o + k weeks <= t``: every actual inside them
    was known at ``t``. A vector from a closer origin also holds errors of weeks after ``t``, the weeks
    being scored, so using it would let the scored outcomes into their own intervals. Targets with no
    such origin (for example the last steps when backtest origins are fewer than a horizon apart) are left
    out. Paths for each group of targets with the same eligible origins are drawn once, from the series'
    backtest forecast and scale at ``t``; ``cap_quantile`` is passed to :func:`build_pools`.

    Returns one row per test series and target: ``series_id``, ``demand_class`` and ``scale`` at ``t``,
    ``aggregation`` (``step`` or ``sum``), ``k``, the actual ``y``, the point forecast ``mean``, one
    column per quantile (see :func:`almanac.engine.types.quantile_column`), ``cdf_below`` and ``cdf_at``
    (the share of paths below and at most the actual, for :func:`pit_hits`) and ``pool_origins``, the
    number of origins drawn from. With ``quantile_map`` (which must be estimated from data before ``t``)
    each quantile is read at its mapped level, recorded in a ``level_q...`` column per quantile.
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
    classes = units[DEMAND_CLASS].astype(str).tolist()
    rng = np.random.default_rng(seed)
    frames = []
    for pool_origins, lengths in groups:
        longest = max(lengths)
        pool_errors = errors.loc[errors[ORIGIN].isin(pool_origins) & (errors[STEP] <= longest)]
        pools = build_pools(
            pool_errors, horizon=longest, min_pool_size=min_pool_size, cap_quantile=cap_quantile
        )
        paths = sample_paths(
            point[:, :longest],
            units[SCALE].to_numpy(),
            classes,
            pools,
            n_paths=n_paths,
            rng=rng,
        )
        targets = [(STEP_TARGET, k, actual[:, k - 1], point[:, k - 1], paths[:, :, k - 1]) for k in lengths]
        targets += [
            (SUM_TARGET, k, actual[:, :k].sum(axis=1), point[:, :k].sum(axis=1), paths[:, :, :k].sum(axis=2))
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
                    AGGREGATION: aggregation,
                    "k": k,
                    TARGET: target_actual,
                    MEAN: target_mean,
                }
            )
            if quantiles:
                if quantile_map is None:
                    values = np.quantile(target_paths, quantiles, axis=1).astype(np.float64)
                    for q, column in zip(quantiles, values, strict=True):
                        frame[quantile_column(q)] = column
                else:
                    read, used = recalibrated_quantiles(
                        target_paths[:, :, None], quantiles, classes, quantile_map, aggregation=aggregation
                    )
                    for j, q in enumerate(quantiles):
                        frame[quantile_column(q)] = read[:, 0, j]
            frame[CDF_BELOW] = (target_paths < observed).mean(axis=1)
            frame[CDF_AT] = (target_paths <= observed).mean(axis=1)
            frame["pool_origins"] = len(pool_origins)
            if quantiles and quantile_map is not None:
                for j, q in enumerate(quantiles):
                    frame[level_column(q)] = used[:, j]
            frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def holdout_pits(
    errors: pd.DataFrame,
    *,
    n_paths: int = 1000,
    sum_lengths: Sequence[int] = (4, 8, 13),
    min_pool_size: int = 50,
    seed: int = 0,
    cap_quantile: float | None = None,
) -> pd.DataFrame:
    """Out-of-sample PIT inputs at every origin of ``errors`` that has an earlier one, for
    :func:`fit_quantile_map`.

    At each such origin ``t`` the paths are :func:`holdout_forecasts` from the origins before ``t`` (each
    pool vector's steps end by ``t``). Returns ``origin`` (= ``t``), ``series_id``, ``demand_class``,
    ``aggregation``, ``k``, ``cdf_below`` and ``cdf_at``.
    """
    origins = sorted(pd.Timestamp(o) for o in errors[ORIGIN].unique())
    columns = [ORIGIN, SERIES, DEMAND_CLASS, AGGREGATION, "k", CDF_BELOW, CDF_AT]
    frames = []
    for origin in origins[1:]:
        forecasts = holdout_forecasts(
            errors.loc[errors[ORIGIN] <= origin],
            quantiles=(),
            n_paths=n_paths,
            sum_lengths=sum_lengths,
            min_pool_size=min_pool_size,
            seed=seed,
            cap_quantile=cap_quantile,
        )
        frames.append(forecasts.assign(**{ORIGIN: origin})[columns])
    if not frames:
        return pd.DataFrame({column: [] for column in columns})
    return pd.concat(frames, ignore_index=True)


def _coverage_rows(forecasts: pd.DataFrame, quantiles: Sequence[float]) -> list[dict[str, float | str]]:
    """Quantile hit rates and central-interval coverage of one group of :func:`holdout_forecasts` rows.

    Recalibrated rows (with ``level_q...`` columns) count PIT hits at the level each quantile was read at."""
    actual = forecasts[TARGET].to_numpy(dtype="float64")
    below = forecasts[CDF_BELOW].to_numpy(dtype="float64")
    at = forecasts[CDF_AT].to_numpy(dtype="float64")

    def value(q: float) -> FloatArray:
        return forecasts[quantile_column(q)].to_numpy(dtype="float64")

    def hits(q: float) -> FloatArray:
        column = level_column(q)
        level = forecasts[column].to_numpy(dtype="float64") if column in forecasts.columns else q
        return pit_hits(below, at, level)

    rows: list[dict[str, float | str]] = [
        {
            "kind": "quantile",
            "nominal": q,
            "observed": float(hits(q).mean()),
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
                "observed": float((hits(upper) - hits(lower)).mean()),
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
    for (aggregation, k), target in forecasts.groupby([AGGREGATION, "k"], sort=False):
        groups = [(ALL_CLASSES, target)]
        groups += [(str(name), group) for name, group in target.groupby(DEMAND_CLASS, sort=True)]
        for name, members in groups:
            labels = {DEMAND_CLASS: name, AGGREGATION: aggregation, "k": k, "n": len(members)}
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
    cap_quantile: float | None = None,
    quantile_map: QuantileMap | None = None,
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
        cap_quantile=cap_quantile,
        quantile_map=quantile_map,
    )
    return coverage_table(forecasts, quantiles=quantiles)
