"""Tests of the Chronos research forecaster: the point forecasts it derives from quantiles, batching, the
handling of padded histories, and (when the weights are present) a run of the real Chronos-Bolt model.

Run from the repo root: ``PYTHONPATH=backend/src:. pytest research/tests``."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import torch

from almanac.engine.backtest import run_backtest
from research.forecasters.chronos import ChronosForecaster, quantile_weights

END = pd.Timestamp("2024-06-03")
BOLT_DIR = Path(__file__).resolve().parents[1] / ".cache" / "models" / "chronos-bolt-small"
OFFSETS = (-1.0, 0.0, 2.0)
"""The fake model's 0.1, 0.5 and 0.9 quantiles: the last observed value plus these offsets."""


def panel_from(series: dict[str, list[float]]) -> pd.DataFrame:
    frames = [
        pd.DataFrame(
            {
                "series_id": name,
                "period": END - pd.to_timedelta(7 * np.arange(len(values))[::-1], unit="D"),
                "y": np.asarray(values, dtype=float),
            }
        )
        for name, values in series.items()
    ]
    return pd.concat(frames, ignore_index=True)


class FakePipeline:
    """Stands in for a chronos pipeline and records what it was given."""

    def __init__(self, *, as_list: bool = False) -> None:
        self.as_list = as_list
        self.batches: list[list[int]] = []

    @property
    def quantiles(self) -> list[float]:
        return [0.1, 0.5, 0.9]

    def predict_quantiles(
        self, inputs: list[torch.Tensor], prediction_length: int, quantile_levels: list[float]
    ) -> tuple[torch.Tensor | Sequence[torch.Tensor], torch.Tensor]:
        assert quantile_levels == self.quantiles
        self.batches.append([len(x) for x in inputs])
        last = torch.stack([x[-1] for x in inputs])
        values = last[:, None, None] + torch.tensor(OFFSETS)[None, None, :]
        values = values.expand(len(inputs), prediction_length, len(OFFSETS)).clone()
        median = values[..., 1]
        if self.as_list:
            return [v[None] for v in values], median
        return values, median


def test_quantile_weights_follow_the_trapezoidal_rule() -> None:
    np.testing.assert_allclose(quantile_weights([0.1 * k for k in range(1, 10)]), np.full(9, 1 / 9))
    np.testing.assert_allclose(quantile_weights([0.1, 0.5, 0.9]), np.array([0.25, 0.4, 0.25]) / 0.9)
    levels = [0.01, 0.05, *(0.05 * k for k in range(2, 19)), 0.95, 0.99]
    weights = quantile_weights(levels)
    assert weights.sum() == pytest.approx(1.0)
    np.testing.assert_allclose(weights, weights[::-1])
    assert weights[0] == pytest.approx(0.025 / 0.99)


@pytest.mark.parametrize("levels", [[], [0.5, 0.1], [0.0, 0.5], [0.5, 1.0]])
def test_quantile_weights_reject_invalid_levels(levels: list[float]) -> None:
    with pytest.raises(ValueError, match="strictly increasing"):
        quantile_weights(levels)


@pytest.mark.parametrize("as_list", [False, True])
def test_mean_and_median_come_from_clipped_quantiles(as_list: bool) -> None:
    panel = panel_from({"a": [3.0, 5.0], "b": [1.0, 0.0, 0.0]})
    model = ChronosForecaster(Path("unused"), pipeline=FakePipeline(as_list=as_list))
    predicted = model.fit(panel).predict(3)

    assert list(predicted.columns) == ["series_id", "step", "mean"]
    assert predicted["series_id"].tolist() == ["a"] * 3 + ["b"] * 3
    assert predicted["step"].tolist() == [1, 2, 3] * 2
    weights = np.array([0.25, 0.4, 0.25]) / 0.9
    # a: quantiles 4, 5, 7; b: -1 is clipped to 0, so 0, 0, 2.
    expected = {"a": weights @ [4.0, 5.0, 7.0], "b": weights @ [0.0, 0.0, 2.0]}
    np.testing.assert_allclose(predicted["mean"], np.repeat([expected["a"], expected["b"]], 3))
    assert model.quantiles_ is not None
    np.testing.assert_allclose(model.quantiles_["median"], [5.0] * 3 + [0.0] * 3)
    np.testing.assert_allclose(model.quantiles_["q0.1"], [4.0] * 3 + [0.0] * 3)
    assert model.inference_seconds_ >= 0.0


def test_point_median_puts_the_median_in_the_mean_column() -> None:
    panel = panel_from({"a": [3.0, 5.0]})
    predicted = (
        ChronosForecaster(Path("unused"), point="median", pipeline=FakePipeline()).fit(panel).predict(2)
    )
    np.testing.assert_allclose(predicted["mean"], [5.0, 5.0])


def test_histories_lose_their_padding_and_are_batched() -> None:
    lengths = [1, 4, 2, 6, 3]
    panel = panel_from({f"s{k}": [1.0] * n for k, n in enumerate(lengths)})
    fake = FakePipeline()
    ChronosForecaster(Path("unused"), batch_size=2, pipeline=fake).fit(panel).predict(1)
    assert fake.batches == [[1, 4], [2, 6], [3]]


def test_invalid_settings_are_rejected() -> None:
    with pytest.raises(ValueError, match="point"):
        ChronosForecaster(Path("unused"), point="mode")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="positive"):
        ChronosForecaster(Path("unused"), batch_size=0)


def test_missing_weights_give_a_clear_error(tmp_path: Path) -> None:
    model = ChronosForecaster(tmp_path).fit(panel_from({"a": [1.0, 2.0]}))
    with pytest.raises(FileNotFoundError, match="download_models"):
        model.predict(1)


@pytest.mark.skipif(
    not (BOLT_DIR / "model.safetensors").is_file(), reason="Chronos-Bolt weights not downloaded"
)
def test_chronos_bolt_runs_in_a_backtest() -> None:
    rng = np.random.default_rng(0)
    panel = panel_from(
        {
            "steady": list(10 + rng.normal(0, 1, 60)),
            "sparse": list(rng.binomial(1, 0.2, 60) * 3.0),
            "new": [2.0, 0.0, 1.0, 0.0, 1.0, 3.0],
        }
    )
    origin = panel["period"].max() - pd.Timedelta(weeks=4)
    model = ChronosForecaster(BOLT_DIR, name="bolt", threads=1)
    rows = run_backtest(panel, [model], origins=[origin], horizon=4)
    assert len(rows) == 3 * 4
    assert np.isfinite(rows["mean"]).all()
    assert (rows["mean"] >= 0).all()
    steady = rows.loc[rows["series_id"] == "steady", "mean"]
    assert steady.between(7, 13).all()
    assert model.quantiles_ is not None
    quantiles = model.quantiles_[[f"q{q / 10:g}" for q in range(1, 10)]].to_numpy()
    assert (np.diff(quantiles, axis=1) >= -1e-6).all()
