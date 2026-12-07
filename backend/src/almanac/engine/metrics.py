"""Point, probabilistic and business accuracy metrics, and their evaluation over many series.

Array conventions: forecast steps are on the last axis and every metric reduces over it, so the same
function scores one series (1-D input, 0-d result) or many (2-D input, one value per row). Quantile
forecasts carry one more trailing axis with one entry per quantile level. The error is forecast minus
actual, so a positive bias means over-forecasting. Positions where the actual or the forecast is NaN are
ignored, and a metric without any valid position is NaN.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.models.base import MEAN
from almanac.engine.types import PERIOD, SERIES, TARGET, quantile_column

FloatArray = npt.NDArray[np.float64]
BoolArray = npt.NDArray[np.bool_]

ORIGIN = "origin"
SCALE_MASE = "scale_mase"
SCALE_RMSSE = "scale_rmsse"


def _as_float(values: npt.ArrayLike) -> FloatArray:
    return np.asarray(values, dtype=np.float64)


def _masked_sum(values: FloatArray, valid: BoolArray) -> FloatArray:
    total: FloatArray = np.where(valid, values, 0.0).sum(axis=-1)
    return total


def _ratio(numerator: npt.ArrayLike, denominator: npt.ArrayLike) -> FloatArray:
    """Elementwise ratio that is NaN wherever the denominator is not a positive finite number."""
    num, den = np.broadcast_arrays(_as_float(numerator), _as_float(denominator))
    ok = np.isfinite(den) & (den > 0)
    ratio: FloatArray = np.divide(num, den, out=np.full(num.shape, np.nan), where=ok)
    return ratio


def _masked_mean(values: FloatArray, valid: BoolArray) -> FloatArray:
    return _ratio(_masked_sum(values, valid), valid.sum(axis=-1))


def _point_inputs(y: npt.ArrayLike, yhat: npt.ArrayLike) -> tuple[FloatArray, FloatArray, BoolArray]:
    actual, forecast = np.broadcast_arrays(_as_float(y), _as_float(yhat))
    error = forecast - actual
    return error, actual, ~np.isnan(error)


# --- scales -------------------------------------------------------------------------------------------


def naive_scale(history: npt.ArrayLike, power: float) -> float:
    """Mean of ``|y_t - y_{t-1}|**power`` over the history from the first sale (1 for MASE, 2 for RMSSE).

    A zero or undefined scale (a constant history, a single week) falls back to the mean of ``|y|**power``
    over the same weeks, and then to 1, so dividing by the scale is always safe.
    """
    y = _as_float(history)
    y = y[~np.isnan(y)]
    sold = np.flatnonzero(y != 0)
    y = y[sold[0] :] if sold.size else y[:0]
    for candidate in (np.abs(np.diff(y)) ** power, np.abs(y) ** power):
        if candidate.size and candidate.mean() > 0:
            return float(candidate.mean())
    return 1.0


def naive_scales(panel: pd.DataFrame, *, power: float) -> pd.Series:
    """:func:`naive_scale` of every series of a panel at once; indexed by ``series_id``, sorted."""
    frame = panel[[SERIES, PERIOD, TARGET]].sort_values([SERIES, PERIOD], kind="stable")
    codes, ids = pd.factorize(frame[SERIES], sort=True)
    y = frame[TARGET].to_numpy(dtype="float64")
    started = pd.Series(y != 0).groupby(codes).cummax().to_numpy(dtype=bool)
    same_series = np.r_[False, codes[1:] == codes[:-1]]
    has_diff = same_series & np.r_[False, started[:-1]]
    diffs = np.abs(np.diff(y, prepend=0.0)) ** power

    def group_mean(values: FloatArray, valid: BoolArray) -> FloatArray:
        total = np.bincount(codes, weights=np.where(valid, values, 0.0), minlength=len(ids))
        return _ratio(total, np.bincount(codes, weights=valid.astype(float), minlength=len(ids)))

    diff_scale = group_mean(diffs, has_diff)
    level_scale = group_mean(np.abs(y) ** power, started)
    scale = np.where(diff_scale > 0, diff_scale, np.where(level_scale > 0, level_scale, 1.0))
    return pd.Series(scale, index=pd.Index(ids, name=SERIES), name=f"naive_scale_{power:g}")


# --- point metrics ------------------------------------------------------------------------------------


def mae(y: npt.ArrayLike, yhat: npt.ArrayLike) -> FloatArray:
    """Mean absolute error."""
    error, _, valid = _point_inputs(y, yhat)
    return _masked_mean(np.abs(error), valid)


def bias(y: npt.ArrayLike, yhat: npt.ArrayLike) -> FloatArray:
    """Mean error (forecast minus actual)."""
    error, _, valid = _point_inputs(y, yhat)
    return _masked_mean(error, valid)


def mase(y: npt.ArrayLike, yhat: npt.ArrayLike, scale: npt.ArrayLike) -> FloatArray:
    """Mean absolute error divided by the series' :func:`naive_scale` with power 1."""
    return _ratio(mae(y, yhat), scale)


def rmsse(y: npt.ArrayLike, yhat: npt.ArrayLike, scale: npt.ArrayLike) -> FloatArray:
    """Root of the mean squared error divided by the series' :func:`naive_scale` with power 2."""
    error, _, valid = _point_inputs(y, yhat)
    return np.sqrt(_ratio(_masked_mean(error**2, valid), scale))


def vn1_score(y: npt.ArrayLike, yhat: npt.ArrayLike) -> FloatArray:
    """VN1 competition score ``(Σ|e| + |Σe|) / Σy``: absolute error plus absolute bias, per unit sold."""
    error, actual, valid = _point_inputs(y, yhat)
    numerator = _masked_sum(np.abs(error), valid) + np.abs(_masked_sum(error, valid))
    return _ratio(numerator, _masked_sum(actual, valid))


# --- probabilistic metrics ----------------------------------------------------------------------------


def _quantile_inputs(
    y: npt.ArrayLike, qpred: npt.ArrayLike, quantiles: Sequence[float]
) -> tuple[FloatArray, FloatArray, BoolArray]:
    """Pinball loss and actuals with the quantile axis moved before the step axis: shape (..., Q, h)."""
    levels = _as_float(quantiles)
    forecast = _as_float(qpred)
    if forecast.shape[-1] != levels.size:
        raise ValueError("the last axis of qpred must have one entry per quantile")
    actual = np.broadcast_to(_as_float(y)[..., None], forecast.shape)
    diff = actual - forecast
    loss = np.maximum(levels * diff, (levels - 1.0) * diff)
    valid = ~np.isnan(diff)
    return np.moveaxis(loss, -1, -2), np.moveaxis(actual, -1, -2), np.moveaxis(valid, -1, -2)


def pinball(y: npt.ArrayLike, qpred: npt.ArrayLike, quantiles: Sequence[float]) -> FloatArray:
    """Mean pinball (quantile) loss per quantile level; ``qpred`` has shape (..., h, Q), result (..., Q)."""
    loss, _, valid = _quantile_inputs(y, qpred, quantiles)
    return _masked_mean(loss, valid)


def _mean_over_last_axis(values: FloatArray) -> FloatArray:
    return _masked_mean(values, ~np.isnan(values))


def scaled_quantile_loss(
    y: npt.ArrayLike, qpred: npt.ArrayLike, quantiles: Sequence[float], scale: npt.ArrayLike
) -> FloatArray:
    """Pinball loss divided by the MASE scale, averaged over the quantile levels."""
    per_level = _ratio(pinball(y, qpred, quantiles), _as_float(scale)[..., None])
    return _mean_over_last_axis(per_level)


def wql(y: npt.ArrayLike, qpred: npt.ArrayLike, quantiles: Sequence[float]) -> FloatArray:
    """Weighted quantile loss ``2 Σ pinball / Σ|y|``, averaged over the quantile levels."""
    loss, actual, valid = _quantile_inputs(y, qpred, quantiles)
    per_level = _ratio(2.0 * _masked_sum(loss, valid), _masked_sum(np.abs(actual), valid))
    return _mean_over_last_axis(per_level)


def _interval_inputs(
    y: npt.ArrayLike, lower: npt.ArrayLike, upper: npt.ArrayLike
) -> tuple[FloatArray, FloatArray, FloatArray, BoolArray]:
    actual, low, high = np.broadcast_arrays(_as_float(y), _as_float(lower), _as_float(upper))
    valid = ~(np.isnan(actual) | np.isnan(low) | np.isnan(high))
    return actual, low, high, valid


def coverage(y: npt.ArrayLike, lower: npt.ArrayLike, upper: npt.ArrayLike) -> FloatArray:
    """Share of actuals inside the closed interval ``[lower, upper]``."""
    actual, low, high, valid = _interval_inputs(y, lower, upper)
    inside = ((actual >= low) & (actual <= high)).astype(np.float64)
    return _masked_mean(inside, valid)


def interval_score(y: npt.ArrayLike, lower: npt.ArrayLike, upper: npt.ArrayLike, alpha: float) -> FloatArray:
    """Winkler score of the central ``1 - alpha`` interval: its width plus ``2/alpha`` per unit missed."""
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be in (0, 1)")
    actual, low, high, valid = _interval_inputs(y, lower, upper)
    penalty = np.maximum(low - actual, 0.0) + np.maximum(actual - high, 0.0)
    return _masked_mean(high - low + 2.0 / alpha * penalty, valid)


# --- evaluation ---------------------------------------------------------------------------------------


def bootstrap_ci(
    totals: npt.ArrayLike,
    statistic: Callable[[FloatArray], FloatArray],
    *,
    n_boot: int = 200,
    ci_level: float = 0.95,
    seed: int = 0,
) -> tuple[float, float, float]:
    """Estimate and percentile bootstrap interval of a statistic over series.

    ``totals`` has one row per series of additive quantities (for a mean: the value and 1; for a ratio of
    sums: the numerator and the denominator terms). ``statistic`` maps column sums of shape (..., k) to
    the statistic of shape (...). Series are resampled with replacement ``n_boot`` times. Returns
    ``(estimate, low, high)``, all NaN when there are no series.
    """
    if n_boot < 1 or not 0.0 < ci_level < 1.0:
        raise ValueError("n_boot must be positive and ci_level in (0, 1)")
    columns = _as_float(totals)
    columns = columns[:, None] if columns.ndim == 1 else columns
    n = columns.shape[0]
    if n == 0:
        return np.nan, np.nan, np.nan
    estimate = float(statistic(columns.sum(axis=0)))
    draws = np.random.default_rng(seed).integers(0, n, size=(n_boot, n))
    flat = (np.arange(n_boot)[:, None] * n + draws).ravel()
    counts = np.bincount(flat, minlength=n_boot * n).reshape(n_boot, n).astype(np.float64)
    replicates = statistic(counts @ columns)
    replicates = replicates[np.isfinite(replicates)]
    if replicates.size == 0:
        return estimate, np.nan, np.nan
    low, high = np.quantile(replicates, [(1.0 - ci_level) / 2.0, (1.0 + ci_level) / 2.0])
    return estimate, float(low), float(high)


def mean_statistic(sums: FloatArray) -> FloatArray:
    """Bootstrap statistic for a plain mean: totals are ``(value, 1)`` per series."""
    return _ratio(sums[..., 0], sums[..., 1])


def _vn1_statistic(sums: FloatArray) -> FloatArray:
    return _ratio(sums[..., 0] + np.abs(sums[..., 1]), sums[..., 2])


def _wql_statistic(sums: FloatArray) -> FloatArray:
    n_levels = sums.shape[-1] // 2
    return _mean_over_last_axis(_ratio(2.0 * sums[..., :n_levels], sums[..., n_levels:]))


@dataclass(frozen=True, slots=True)
class Evaluation:
    """``per_series``: one row per series with each metric averaged over that series' origins.

    ``summary``: one row per metric with ``value``, bootstrap ``ci_low``/``ci_high`` over series and
    ``n_series``. The value is the mean of the per-series metric, except ``vn1`` and ``wql``, which are
    defined on totals and are pooled over all series (``(Σ|e| + |Σe|) / Σy`` and ``2 Σ pinball / Σ|y|``).
    """

    per_series: pd.DataFrame
    summary: pd.DataFrame


def interval_pairs(quantiles: Sequence[float]) -> list[tuple[float, float]]:
    """Central intervals ``(q, 1 - q)`` whose both ends are among ``quantiles``."""
    levels = np.asarray(quantiles, dtype=np.float64)
    pairs = []
    for q in levels[levels < 0.5]:
        partner = levels[np.isclose(levels, 1.0 - q)]
        if partner.size:
            pairs.append((float(q), float(partner[0])))
    return pairs


def interval_name(lower: float, upper: float) -> str:
    """Label of a central interval by its nominal coverage in percent: (0.05, 0.95) -> '90'."""
    return f"{round(100.0 * (upper - lower), 6):g}"


def _row_components(
    predictions: pd.DataFrame, quantiles: Sequence[float], pairs: list[tuple[float, float]]
) -> pd.DataFrame:
    """Additive per-row terms of every metric, zero where the row is not valid for that metric."""
    actual = predictions[TARGET].to_numpy(dtype="float64")
    error, _, valid = _point_inputs(actual, predictions[MEAN].to_numpy(dtype="float64"))
    parts: dict[str, FloatArray] = {
        "n": valid.astype(float),
        "abs_e": np.where(valid, np.abs(error), 0.0),
        "e": np.where(valid, error, 0.0),
        "sq_e": np.where(valid, error**2, 0.0),
        "y": np.where(valid, actual, 0.0),
    }
    for q in quantiles:
        diff = actual - predictions[quantile_column(q)].to_numpy(dtype="float64")
        ok = ~np.isnan(diff)
        parts[f"pin_{q:g}"] = np.where(ok, np.maximum(q * diff, (q - 1.0) * diff), 0.0)
        parts[f"absy_{q:g}"] = np.where(ok, np.abs(actual), 0.0)
        parts[f"n_{q:g}"] = ok.astype(float)
    for lower, upper in pairs:
        name = interval_name(lower, upper)
        y, low, high, ok = _interval_inputs(
            actual, predictions[quantile_column(lower)], predictions[quantile_column(upper)]
        )
        penalty = np.maximum(low - y, 0.0) + np.maximum(y - high, 0.0)
        parts[f"in_{name}"] = np.where(ok, (y >= low) & (y <= high), 0.0)
        parts[f"is_{name}"] = np.where(ok, high - low + 2.0 / (1.0 - upper + lower) * penalty, 0.0)
        parts[f"n_{name}"] = ok.astype(float)
    return pd.DataFrame(parts, index=predictions.index)


def _unit_metrics(
    unit: pd.DataFrame, scales: pd.DataFrame, quantiles: Sequence[float], pairs: list[tuple[float, float]]
) -> pd.DataFrame:
    """Metrics of each forecast (origin-series pair) from its summed row terms."""
    metrics = pd.DataFrame(index=unit.index)
    metrics["mae"] = _ratio(unit["abs_e"], unit["n"])
    metrics["bias"] = _ratio(unit["e"], unit["n"])
    metrics["mase"] = _ratio(metrics["mae"], scales[SCALE_MASE])
    metrics["rmsse"] = np.sqrt(_ratio(_ratio(unit["sq_e"], unit["n"]), scales[SCALE_RMSSE]))
    metrics["vn1"] = _ratio(unit["abs_e"] + unit["e"].abs(), unit["y"])
    if len(quantiles):
        pin = np.column_stack([_ratio(unit[f"pin_{q:g}"], unit[f"n_{q:g}"]) for q in quantiles])
        metrics["sql"] = _mean_over_last_axis(_ratio(pin, scales[SCALE_MASE].to_numpy()[:, None]))
        weighted = [_ratio(2.0 * unit[f"pin_{q:g}"], unit[f"absy_{q:g}"]) for q in quantiles]
        metrics["wql"] = _mean_over_last_axis(np.column_stack(weighted))
    for lower, upper in pairs:
        name = interval_name(lower, upper)
        metrics[f"coverage_{name}"] = _ratio(unit[f"in_{name}"], unit[f"n_{name}"])
        metrics[f"interval_score_{name}"] = _ratio(unit[f"is_{name}"], unit[f"n_{name}"])
    return metrics


def _summary_inputs(
    metric: str, per_series: pd.DataFrame, series_totals: pd.DataFrame, quantiles: Sequence[float]
) -> tuple[FloatArray, Callable[[FloatArray], FloatArray]]:
    """Per-series totals and bootstrap statistic of one summary metric."""
    if metric == "vn1":
        return series_totals[["abs_e", "e", "y"]].to_numpy(dtype="float64"), _vn1_statistic
    if metric == "wql":
        names = [f"pin_{q:g}" for q in quantiles] + [f"absy_{q:g}" for q in quantiles]
        return series_totals[names].to_numpy(dtype="float64"), _wql_statistic
    values = per_series[metric].dropna().to_numpy(dtype="float64")
    return np.column_stack([values, np.ones_like(values)]), mean_statistic


def evaluate(
    predictions: pd.DataFrame,
    *,
    quantiles: Sequence[float] = (),
    n_boot: int = 200,
    ci_level: float = 0.95,
    seed: int = 0,
) -> Evaluation:
    """Score one model's forecasts against actuals.

    ``predictions`` has ``series_id``, ``y``, ``mean``, ``scale_mase`` and ``scale_rmsse`` (the training
    scales of the series, see :func:`naive_scales`), optionally ``origin`` (each origin-series pair is one
    forecast with its own scales; a series' metric is the mean over its origins) and one column per
    quantile in ``quantiles`` (named by :func:`almanac.engine.types.quantile_column`). Point metrics are
    always computed; with quantiles also ``sql`` and ``wql`` and, for each central interval found in
    ``quantiles``, ``coverage_<pct>`` and ``interval_score_<pct>``.
    """
    keys = [ORIGIN, SERIES] if ORIGIN in predictions.columns else [SERIES]
    pairs = interval_pairs(quantiles)
    components = _row_components(predictions, quantiles, pairs)
    grouping = [predictions[k] for k in keys]
    unit = components.groupby(grouping, sort=True).sum()
    scales = predictions.groupby(keys, sort=True)[[SCALE_MASE, SCALE_RMSSE]].first()
    per_series = _unit_metrics(unit, scales, quantiles, pairs).groupby(level=SERIES, sort=True).mean()
    series_totals = unit.groupby(level=SERIES, sort=True).sum()
    rows = []
    for metric in per_series.columns:
        totals, statistic = _summary_inputs(metric, per_series, series_totals, quantiles)
        estimate, low, high = bootstrap_ci(totals, statistic, n_boot=n_boot, ci_level=ci_level, seed=seed)
        rows.append(
            {"metric": metric, "value": estimate, "ci_low": low, "ci_high": high, "n_series": len(totals)}
        )
    summary = pd.DataFrame(rows, columns=["metric", "value", "ci_low", "ci_high", "n_series"])
    return Evaluation(per_series=per_series.reset_index(), summary=summary)
