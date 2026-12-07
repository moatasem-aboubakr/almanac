from typing import Any

import numpy as np
import pandas as pd
import pytest
from statsforecast.models import AutoETS

from almanac.engine.models import registry
from almanac.engine.models.base import history_matrix, prediction_frame, prediction_matrix
from almanac.engine.models.baselines import MovingAverage, Naive, SeasonalNaive, Zero
from almanac.engine.models.ensemble import Ensemble, weighted_mean
from almanac.engine.models.registry import ModelSettings, build_model, model_names, register
from almanac.engine.models.statistical import StatsForecastModel

END = pd.Timestamp("2024-06-03")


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


def forecasts(model: Any, panel: pd.DataFrame, horizon: int) -> dict[str, list[float]]:
    predicted = model.fit(panel).predict(horizon)
    assert list(predicted.columns) == ["series_id", "step", "mean"]
    assert (
        predicted.groupby("series_id")["step"]
        .apply(list)
        .map(lambda s: s == list(range(1, horizon + 1)))
        .all()
    )
    return {sid: rows["mean"].tolist() for sid, rows in predicted.groupby("series_id")}


def test_history_matrix_aligns_series_on_the_last_week() -> None:
    ids, matrix = history_matrix(panel_from({"b": [1, 2, 3], "a": [5]}).sample(frac=1, random_state=1))
    assert ids.tolist() == ["a", "b"]
    np.testing.assert_array_equal(matrix, [[np.nan, np.nan, 5.0], [1.0, 2.0, 3.0]])


def test_prediction_frame_round_trip() -> None:
    values = np.arange(6, dtype=float).reshape(2, 3)
    ids = pd.Index(["x", "y"])
    frame = prediction_frame(ids, values)
    np.testing.assert_array_equal(prediction_matrix(frame.iloc[::-1], ids, 3), values)
    assert np.isnan(prediction_matrix(frame, pd.Index(["x", "z"]), 3)[1]).all()


def test_baselines() -> None:
    panel = panel_from({"long": [float(t) for t in range(1, 9)], "short": [4.0, 2.0]})
    assert forecasts(Naive(), panel, 2) == {"long": [8.0, 8.0], "short": [2.0, 2.0]}
    assert forecasts(MovingAverage(4), panel, 1) == {"long": [6.5], "short": [3.0]}
    assert forecasts(Zero(), panel, 2) == {"long": [0.0, 0.0], "short": [0.0, 0.0]}
    # season of 3: steps 1..5 repeat the last three weeks (6, 7, 8); the short series has no full season
    seasonal = forecasts(SeasonalNaive(3), panel, 5)
    assert seasonal == {"long": [6.0, 7.0, 8.0, 6.0, 7.0], "short": [2.0] * 5}
    assert MovingAverage(13).name == "ma13"


def test_models_reject_predict_before_fit_and_bad_horizons() -> None:
    with pytest.raises(RuntimeError, match="fit"):
        Naive().predict(3)
    with pytest.raises(RuntimeError, match="fit"):
        build_model("tsb").predict(3)
    with pytest.raises(ValueError, match="horizon"):
        Naive().fit(panel_from({"a": [1.0]})).predict(0)


def sparse_panel() -> pd.DataFrame:
    rng = np.random.default_rng(5)
    zero_heavy = np.where(rng.random(80) < 0.85, 0.0, rng.negative_binomial(1, 0.2, 80))
    zero_heavy[0] = 3.0
    return panel_from(
        {
            "zero_heavy": zero_heavy.tolist(),
            "one_sale": [6.0] + [0.0] * 59,
            "constant": [4.0] * 30,
            "len1": [2.0],
            "len3": [1.0, 0.0, 2.0],
            "smooth": rng.poisson(20, 60).astype(float).tolist(),
        }
    )


@pytest.mark.parametrize("name", ["croston_sba", "tsb", "adida", "imapa"])
def test_intermittent_models_forecast_every_series(name: str) -> None:
    result = forecasts(build_model(name), sparse_panel(), 4)
    for sid, values in result.items():
        assert np.isfinite(values).all(), sid
        assert min(values) >= 0.0, sid
    assert result["constant"][0] == pytest.approx(3.8 if name == "croston_sba" else 4.0)


@pytest.mark.parametrize("name", ["auto_ets", "auto_theta"])
def test_smooth_models_return_nan_for_histories_too_short_to_fit(name: str) -> None:
    result = forecasts(build_model(name, ModelSettings(season_length=12)), sparse_panel(), 4)
    assert np.isnan(result["len1"]).all()
    assert np.isnan(result["len3"]).all()
    for sid in ("zero_heavy", "one_sale", "constant", "smooth"):
        assert np.isfinite(result[sid]).all(), sid
        assert min(result[sid]) >= 0.0, sid
    assert result["smooth"][0] == pytest.approx(20.0, abs=4.0)


def test_statistical_models_are_seasonal_only_with_two_full_seasons() -> None:
    calls: list[tuple[int, int]] = []

    def make(season_length: int) -> Any:
        return AutoETS(season_length=season_length)

    class Spy(StatsForecastModel):
        def _forecast(self, series_ids: pd.Index, season_length: int, horizon: int) -> np.ndarray:
            calls.append((season_length, len(series_ids)))
            return super()._forecast(series_ids, season_length, horizon)

    t = np.arange(30)
    seasonal = (10 + 5 * np.sin(2 * np.pi * t / 6)).tolist()
    panel = panel_from({"two_seasons": seasonal[:12], "long": seasonal, "one_season": seasonal[:11]})
    result = forecasts(Spy("auto_ets", make, season_length=6), panel, 6)
    assert sorted(calls) == [(1, 1), (6, 2)]
    assert np.isfinite(result["long"]).all()


def test_registry_builds_every_model_under_its_own_name() -> None:
    expected = {"naive", "seasonal_naive", "ma13", "zero", "auto_ets", "auto_theta"}
    expected |= {"croston_sba", "tsb", "adida", "imapa"}
    assert expected <= set(model_names())
    for name in expected:
        assert build_model(name, ModelSettings(season_length=4, n_jobs=1)).name == name
    with pytest.raises(ValueError, match="unknown model"):
        build_model("prophet")


def test_register_adds_models_and_refuses_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_FACTORIES", dict(registry._FACTORIES))
    register("ma4", lambda settings: MovingAverage(4))
    assert build_model("ma4").name == "ma4"
    with pytest.raises(ValueError, match="already registered"):
        register("ma4", lambda settings: MovingAverage(4))
    register("misnamed", lambda settings: MovingAverage(5))
    with pytest.raises(ValueError, match="built a model named"):
        build_model("misnamed")


def test_weighted_mean() -> None:
    members = np.array([[[1.0, 2.0], [np.nan, np.nan]], [[3.0, 6.0], [4.0, 4.0]]])
    np.testing.assert_allclose(weighted_mean(members, [1.0, 3.0])[0], [2.5, 5.0])
    assert np.isnan(weighted_mean(members, [1.0, 3.0])[1]).all()
    per_series = np.array([[1.0, 1.0], [0.0, 2.0]])  # series 2 ignores the NaN member
    np.testing.assert_allclose(weighted_mean(members, per_series), [[2.0, 4.0], [4.0, 4.0]])
    with pytest.raises(ValueError, match="non-negative"):
        weighted_mean(members, [1.0, -1.0])


def test_ensemble_combines_members() -> None:
    panel = panel_from({"a": [2.0, 4.0, 6.0, 8.0]})
    ensemble = Ensemble([(Naive(), 1.0), (MovingAverage(4), 1.0)])
    assert ensemble.name == "1*naive+1*ma4"
    assert forecasts(ensemble, panel, 2) == {"a": [6.5, 6.5]}
    with pytest.raises(ValueError, match="positive"):
        Ensemble([(Naive(), 0.0)])
