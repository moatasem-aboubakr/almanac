"""Zero-shot Chronos forecasters (Chronos-Bolt, Chronos-2) behind the engine's ``Forecaster`` protocol.

Research only (hypothesis H3 in research/PROTOCOL.md): the weights come from
``research/data/download_models.py`` and are loaded from a local directory with ``chronos-forecasting``.
Nothing is trained: ``fit`` only keeps each series' history, and ``predict`` runs the pretrained model over
the histories in batches.

Chronos models output quantiles, not a mean. The pipelines' own "mean" is the median, so this wrapper
derives both point forecasts itself from the model's full set of training quantile levels:

* ``median``: the 0.5 quantile;
* ``mean``: the probability-weighted average of the quantiles, each level carrying the mass of the
  interval around it (trapezoidal rule, the weighting Chronos-2 itself uses to merge quantiles). For
  Chronos-Bolt (levels 0.1..0.9) this is the plain average of its nine quantiles. Mass beyond the outer
  levels is assigned to them, so for right-skewed demand the derived mean is, if anything, too low.

Demand cannot be negative, so quantiles are clipped at zero before either point forecast is taken.
``point`` selects which of the two goes into the protocol's ``mean`` column. After ``predict``,
:attr:`ChronosForecaster.quantiles_` holds every point forecast and quantile of the last call and
:attr:`ChronosForecaster.inference_seconds_` the wall time spent in the model (loading excluded).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Literal, Protocol, Self

import numpy as np
import pandas as pd
import torch

from almanac.engine.models.base import MEAN, STEP, FloatArray, check_horizon, history_matrix, prediction_frame
from almanac.engine.types import SERIES, quantile_column

MEDIAN = "median"
Point = Literal["mean", "median"]
QuantileOutput = torch.Tensor | Sequence[torch.Tensor]


class QuantilePipeline(Protocol):
    """The part of a ``chronos`` pipeline this wrapper uses (Chronos-Bolt and Chronos-2 both have it)."""

    @property
    def quantiles(self) -> list[float]: ...

    def predict_quantiles(
        self, inputs: list[torch.Tensor], prediction_length: int, quantile_levels: list[float]
    ) -> tuple[QuantileOutput, QuantileOutput]: ...


def quantile_weights(levels: Sequence[float]) -> FloatArray:
    """Probability mass of each quantile level: half the distance between its neighbours, with 0 and 1 as
    the outer neighbours, normalised to sum to one."""
    q = np.asarray(levels, dtype=np.float64)
    if q.ndim != 1 or q.size == 0 or np.any(np.diff(q) <= 0) or q[0] <= 0 or q[-1] >= 1:
        raise ValueError("quantile levels must be strictly increasing inside (0, 1)")
    bounds = np.concatenate([[0.0], q, [1.0]])
    mass = (bounds[2:] - bounds[:-2]) / 2
    weights: FloatArray = mass / mass.sum()
    return weights


def load_pipeline(model_dir: Path, *, device: str, threads: int) -> QuantilePipeline:
    """Load a Chronos pipeline (its class is read from the config) from a local directory."""
    from chronos import BaseChronosPipeline  # noqa: PLC0415 (heavy import, needed only to load weights)

    torch.set_num_threads(threads)
    if not (model_dir / "config.json").is_file():
        raise FileNotFoundError(f"no model in {model_dir}: run research/data/download_models.py")
    pipeline: QuantilePipeline = BaseChronosPipeline.from_pretrained(
        str(model_dir), device_map=device, dtype=torch.float32
    )
    return pipeline


def _as_array(output: QuantileOutput, horizon: int, n_levels: int) -> FloatArray:
    """(n_series, horizon, n_levels) array from a Bolt tensor or a Chronos-2 list of per-series tensors."""
    if isinstance(output, torch.Tensor):
        array: FloatArray = output.detach().cpu().numpy().astype(np.float64)
        return array.reshape(-1, horizon, n_levels)
    stacked: FloatArray = np.stack(
        [t.detach().cpu().numpy().astype(np.float64).reshape(horizon, n_levels) for t in output]
    )
    return stacked


@dataclass(eq=False)
class ChronosForecaster:
    """A pretrained Chronos model used zero-shot on every series of a panel.

    ``model_dir`` holds ``config.json`` and ``model.safetensors``; the pipeline is loaded on the first
    ``predict`` (or passed in as ``pipeline``, to share one loaded model between instances). Histories
    longer than the model's context window are cut by the pipeline itself.
    """

    model_dir: Path
    name: str = "chronos"
    point: Point = "mean"
    device: str = "cpu"
    batch_size: int = 256
    threads: int = 2
    pipeline: QuantilePipeline | None = None
    quantiles_: pd.DataFrame | None = field(default=None, init=False)
    inference_seconds_: float = field(default=0.0, init=False)
    _series: pd.Index = field(default_factory=lambda: pd.Index([]), init=False, repr=False)
    _history: FloatArray = field(default_factory=lambda: np.empty((0, 0)), init=False, repr=False)

    def __post_init__(self) -> None:
        if self.point not in {MEAN, MEDIAN}:
            raise ValueError(f"point must be 'mean' or 'median', got {self.point!r}")
        if self.batch_size < 1 or self.threads < 1:
            raise ValueError("batch_size and threads must be positive")

    def fit(self, train: pd.DataFrame) -> Self:
        self._series, self._history = history_matrix(train)
        return self

    def predict(self, horizon: int) -> pd.DataFrame:
        """Point forecasts (``mean`` as selected by ``point``) for every fitted series; see the module
        docstring for how the mean and the median are derived."""
        check_horizon(horizon)
        quantiles, levels = self.predict_quantiles(horizon)
        mean = quantiles @ quantile_weights(levels)
        median = quantiles[..., levels.index(0.5)]
        frame = prediction_frame(self._series, mean)
        frame[MEDIAN] = median.ravel()
        for k, level in enumerate(levels):
            frame[quantile_column(level)] = quantiles[..., k].ravel()
        self.quantiles_ = frame
        output = frame[[SERIES, STEP, MEAN]].copy()
        if self.point == MEDIAN:
            output[MEAN] = frame[MEDIAN]
        return output

    def predict_quantiles(self, horizon: int) -> tuple[FloatArray, list[float]]:
        """Quantiles of shape (n_series, horizon, n_levels), clipped at zero, and their levels."""
        pipeline = self._pipeline()
        levels = [float(q) for q in pipeline.quantiles]
        if 0.5 not in levels:
            raise ValueError("the model has no median among its quantile levels")
        out = np.empty((len(self._series), horizon, len(levels)))
        contexts = self._contexts()
        started = perf_counter()
        for start in range(0, len(contexts), self.batch_size):
            batch = contexts[start : start + self.batch_size]
            with torch.inference_mode():
                predicted, _ = pipeline.predict_quantiles(
                    batch, prediction_length=horizon, quantile_levels=levels
                )
            out[start : start + len(batch)] = _as_array(predicted, horizon, len(levels))
        self.inference_seconds_ = perf_counter() - started
        clipped: FloatArray = np.maximum(out, 0.0)
        return clipped, levels

    def _pipeline(self) -> QuantilePipeline:
        if self.pipeline is None:
            self.pipeline = load_pipeline(self.model_dir, device=self.device, threads=self.threads)
        return self.pipeline

    def _contexts(self) -> list[torch.Tensor]:
        """Each series' history from its first week (the left padding of ``history_matrix`` removed)."""
        return [
            torch.tensor(row[int(np.argmax(~np.isnan(row))) :], dtype=torch.float32) for row in self._history
        ]
