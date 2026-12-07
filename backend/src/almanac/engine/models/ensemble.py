"""Weighted combination of point forecasts: :func:`weighted_mean`, which the pipeline's recipe forecaster
uses to combine the models of a demand-class route. The research-phase ``Ensemble`` forecaster class is in
``research/lib/ensemble.py``."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

from almanac.engine.models.base import FloatArray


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
