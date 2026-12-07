import dataclasses
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from almanac.engine import ENGINE_VERSION, pipeline
from almanac.engine.backtest import rolling_origins, run_backtest
from almanac.engine.calendar import regularize
from almanac.engine.calibration import path_quantiles, scaled_errors
from almanac.engine.models import registry
from almanac.engine.models.base import Forecaster
from almanac.engine.models.baselines import Naive
from almanac.engine.models.registry import ModelSettings, build_model
from almanac.engine.pipeline import (
    BASELINES,
    INTERIM_RECIPE,
    PRODUCTION_RECIPE,
    Recipe,
    RecipeForecaster,
    data_fingerprint,
    forecast,
)
from almanac.engine.types import DemandClass, ForecastConfig, ForecastOutput, quantile_column

END = pd.Timestamp("2024-12-30")
CONFIG = ForecastConfig(horizon=4, backtest_windows=3, backtest_step=2, n_sample_paths=200, seed=11)


def mixed_panel(n_weeks: int = 60, seed: int = 3) -> pd.DataFrame:
    """Smooth Poisson, zero-inflated negative binomial and short series, regularized."""
    rng = np.random.default_rng(seed)
    periods = END - pd.to_timedelta(7 * np.arange(n_weeks)[::-1], unit="D")
    series = {}
    for i in range(8):
        series[f"smooth{i}"] = rng.poisson(rng.uniform(5, 30), n_weeks)
    for i in range(16):
        nb = rng.negative_binomial(1.0, 0.3, n_weeks)
        series[f"sparse{i}"] = np.where(rng.random(n_weeks) < rng.uniform(0.5, 0.9), 0, nb)
    for i, length in enumerate([1, 2, 3, 6, 10]):
        values = np.zeros(n_weeks, dtype=int)
        values[-length:] = rng.poisson(2, length)
        values[-length] = max(values[-length], 1)
        series[f"new{i}"] = values
    rows = pd.DataFrame(
        {
            "series_id": np.repeat(list(series), n_weeks),
            "period": np.tile(periods, len(series)),
            "y": np.concatenate(list(series.values())).astype(float),
        }
    )
    return regularize(rows.loc[rows["y"] > 0], end=END)


@pytest.fixture(scope="module")
def panel() -> pd.DataFrame:
    return mixed_panel()


@pytest.fixture(scope="module")
def output(panel: pd.DataFrame) -> ForecastOutput:
    return forecast(panel, CONFIG)


def test_forecast_output_contract(panel: pd.DataFrame, output: ForecastOutput) -> None:
    n_series = panel["series_id"].nunique()
    forecasts = output.forecasts
    q_columns = [quantile_column(q) for q in CONFIG.quantiles]
    assert list(forecasts.columns) == ["series_id", "step", "period", "mean", *q_columns]
    assert len(forecasts) == n_series * CONFIG.horizon
    assert forecasts["series_id"].iloc[:: CONFIG.horizon].tolist() == output.series_index.tolist()
    assert (forecasts["period"] == END + forecasts["step"] * pd.Timedelta(weeks=1)).all()
    values = forecasts[["mean", *q_columns]].to_numpy()
    assert np.isfinite(values).all()
    assert (values >= 0).all()
    assert (np.diff(forecasts[q_columns].to_numpy(), axis=1) >= 0).all()

    paths = output.sample_paths
    assert paths.shape == (n_series, CONFIG.n_sample_paths, CONFIG.horizon)
    assert paths.dtype == np.float32
    assert (paths >= 0).all()
    median = np.median(paths, axis=1).ravel()
    np.testing.assert_allclose(forecasts["q0.5"], median, rtol=1e-5, atol=1e-5)

    report = output.series_report
    assert report["series_id"].tolist() == output.series_index.tolist()
    for column in ("demand_class", "history_weeks", "model", "fallback", "backtest_mase", "backtest_bias"):
        assert column in report.columns
    routes = {c: PRODUCTION_RECIPE.label(c) for c in DemandClass}
    assert (report["model"] == report["demand_class"].map(routes)).all()
    assert (report["fallback"] == "").all()
    assert report.loc[report["series_id"] == "new0", "backtest_mase"].isna().all()  # too new to backtest


def test_forecast_report_is_json_and_complete(panel: pd.DataFrame, output: ForecastOutput) -> None:
    report = json.loads(json.dumps(output.report, allow_nan=False))
    assert report["engine_version"] == ENGINE_VERSION
    assert report["config"]["horizon"] == CONFIG.horizon
    assert report["config"]["quantiles"] == list(CONFIG.quantiles)
    assert report["data"]["fingerprint"] == data_fingerprint(panel)
    assert sum(report["class_counts"].values()) == panel["series_id"].nunique()
    assert report["backtest"]["models"] == ["recipe", "naive", "seasonal_naive", "ma13", "zero"]
    assert len(report["backtest"]["origins"]) == CONFIG.backtest_windows
    assert set(report["backtest"]["metrics"]) == set(report["backtest"]["models"])
    recipe = report["backtest"]["metrics"]["recipe"]
    assert {"mae", "bias", "mase", "rmsse", "vn1"} <= set(recipe)
    assert recipe["mase"]["ci_low"] <= recipe["mase"]["value"] <= recipe["mase"]["ci_high"]
    assert set(report["backtest"]["metrics_by_class"]) <= {str(c) for c in DemandClass}
    coverage = report["calibration"]["coverage"]["all"]
    assert 0.0 <= coverage["steps_mean"]["interval_90"] <= 1.0
    assert set(coverage["sums"]) == {"4"}
    origins = report["backtest"]["origins"]
    assert report["calibration"]["coverage_test_origin"] == origins[-1]
    assert report["calibration"]["coverage_pool_origins"] == origins[:-1]
    assert report["calibration"]["residual_cap_quantile"] == 0.99
    assert report["calibration"]["residual_cap"] > 0
    recalibration = report["calibration"]["recalibration"]
    assert recalibration["mapped_below"] == CONFIG.recalibrate_below
    assert recalibration["min_rows"] == CONFIG.recalibration_min_rows
    assert set(report["timings_seconds"]) == {
        "validate",
        "classify",
        "backtest",
        "fit",
        "calibrate",
        "report",
    }


def without_timings(report: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in report.items() if k != "timings_seconds"}


def test_forecast_is_deterministic(panel: pd.DataFrame, output: ForecastOutput) -> None:
    again = forecast(panel.sample(frac=1.0, random_state=5), CONFIG)
    pd.testing.assert_frame_equal(again.forecasts, output.forecasts)
    assert again.sample_paths.tobytes() == output.sample_paths.tobytes()
    pd.testing.assert_frame_equal(again.series_report, output.series_report)
    assert without_timings(again.report) == without_timings(output.report)
    other_seed = forecast(panel, dataclasses.replace(CONFIG, seed=12))
    assert other_seed.sample_paths.tobytes() != output.sample_paths.tobytes()


def test_progress_reports_each_stage_and_can_cancel(panel: pd.DataFrame) -> None:
    calls: list[tuple[str, float]] = []
    forecast(panel, CONFIG, progress=lambda stage, fraction: calls.append((stage, fraction)))
    assert [stage for stage, _ in calls] == [
        "validate",
        "classify",
        "backtest",
        "fit",
        "calibrate",
        "report",
        "done",
    ]
    fractions = [fraction for _, fraction in calls]
    assert fractions == sorted(fractions)
    assert fractions[0] == 0.0
    assert fractions[-1] == 1.0

    class Cancelled(Exception):
        pass

    def cancel_at_fit(stage: str, fraction: float) -> None:
        if stage == "fit":
            raise Cancelled

    with pytest.raises(Cancelled):
        forecast(panel, CONFIG, progress=cancel_at_fit)


class Broken(Naive):
    """Naive forecaster that fails (NaN) on every series whose id ends in an odd digit."""

    name = "broken"

    def predict(self, horizon: int) -> pd.DataFrame:
        predicted = super().predict(horizon)
        odd = predicted["series_id"].str[-1].isin(list("13579"))
        predicted.loc[odd, "mean"] = np.nan
        return predicted


def test_failing_model_falls_back_per_series(panel: pd.DataFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_FACTORIES", dict(registry._FACTORIES))
    registry.register("broken", lambda settings: Broken())
    recipe = Recipe(routes={str(c): (("broken", 1.0),) for c in DemandClass})
    result = forecast(panel, CONFIG, recipe=recipe)
    report = result.series_report.set_index("series_id")
    odd = report.index.str[-1].isin(list("13579"))
    assert (report.loc[~odd, "model"] == "broken").all()
    assert (report.loc[~odd, "fallback"] == "").all()
    assert (report.loc[odd, "fallback"].str.startswith("broken: no finite forecast")).all()
    # AutoETS handles the long series; the shortest ones fail it too and get the moving average.
    assert report.loc["smooth1", "model"] == "auto_ets"
    assert report.loc["new1", "model"] == "ma13"
    assert report.loc["new1", "fallback"] == "broken: no finite forecast; auto_ets: no finite forecast"
    assert result.report["fallbacks"] == int(odd.sum())
    assert np.isfinite(result.forecasts["mean"]).all()


def test_forecast_backtests_candidate_models(panel: pd.DataFrame) -> None:
    config = dataclasses.replace(CONFIG, candidate_models=("croston_sba", "naive"))
    report = forecast(panel, config).report
    assert report["backtest"]["models"] == [
        "recipe",
        "naive",
        "seasonal_naive",
        "ma13",
        "zero",
        "croston_sba",
    ]


def test_forecast_rejects_invalid_input(panel: pd.DataFrame) -> None:
    negative = panel.copy()
    negative.loc[0, "y"] = -1.0
    with pytest.raises(ValueError, match="non-negative"):
        forecast(negative, CONFIG)
    with pytest.raises(ValueError, match="unknown models"):
        forecast(panel, dataclasses.replace(CONFIG, candidate_models=("prophet",)))
    recent = panel.loc[panel["period"] > END - pd.Timedelta(weeks=4)]
    with pytest.raises(ValueError, match="more than 4 weeks"):
        forecast(recent, CONFIG)


def test_data_fingerprint_is_canonical(panel: pd.DataFrame) -> None:
    fingerprint = data_fingerprint(panel)
    assert data_fingerprint(panel.sample(frac=1.0, random_state=1).assign(note="x")) == fingerprint
    changed = panel.assign(y=panel["y"] + np.where(panel.index == 3, 1.0, 0.0))
    assert data_fingerprint(changed) != fingerprint
    assert len(fingerprint) == 64


def test_recipe_validation_and_labels() -> None:
    with pytest.raises(ValueError, match="no route"):
        Recipe(routes={"smooth": (("auto_ets", 1.0),)})
    with pytest.raises(ValueError, match="positive weights"):
        Recipe(routes={str(c): (("tsb", 0.0),) for c in DemandClass})
    blend = Recipe(routes={str(c): (("tsb", 0.5), ("croston_sba", 0.5)) for c in DemandClass})
    assert blend.label("lumpy") == "0.5*tsb+0.5*croston_sba"
    assert blend.model_names() == ["croston_sba", "tsb"]
    assert INTERIM_RECIPE.to_json()["short"] == [["ma13", 1.0]]


def test_recipe_forecaster_classifies_its_own_training_data(panel: pd.DataFrame) -> None:
    model = RecipeForecaster(INTERIM_RECIPE, ModelSettings(), min_history=8)
    origin = END - pd.Timedelta(weeks=8)
    model.fit(panel.loc[panel["period"] <= origin]).predict(3)
    assert model.assignments_ is not None
    assignments = model.assignments_.set_index("series_id")
    assert "new2" not in assignments.index  # starts after the origin
    assert assignments.loc["new4", "demand_class"] == "short"  # two weeks of history at the origin
    assert assignments.loc["new4", "model"] == "ma13"


def test_recalibrated_quantiles_are_path_quantiles_at_the_reported_levels(panel: pd.DataFrame) -> None:
    config = dataclasses.replace(CONFIG, recalibration_min_rows=20)
    output = forecast(panel, config)
    recalibration = output.report["calibration"]["recalibration"]
    assert set(recalibration["levels"]) >= {"step"}
    step_levels = recalibration["levels"]["step"]
    classes = output.series_report.set_index("series_id").loc[output.series_index, "demand_class"]
    q_columns = [quantile_column(q) for q in config.quantiles]
    published = output.forecasts[q_columns].to_numpy().reshape(len(classes), config.horizon, -1)
    for i, demand_class in enumerate(classes):
        entry = step_levels.get(demand_class, step_levels["all"])
        levels = [entry[c] for c in q_columns]
        assert levels == sorted(levels)
        for q, level in zip(config.quantiles, levels, strict=True):
            assert level == q if q >= config.recalibrate_below else level <= config.recalibrate_below
        expected = np.quantile(output.sample_paths[i], levels, axis=0).T
        np.testing.assert_allclose(published[i], expected, rtol=1e-5, atol=1e-5)
    # Paths are not recalibrated: the same seed gives the same paths with recalibration off.
    plain = forecast(panel, dataclasses.replace(config, recalibrate=False))
    assert plain.sample_paths.tobytes() == output.sample_paths.tobytes()
    assert plain.report["calibration"]["recalibration"] is None
    np.testing.assert_allclose(
        plain.forecasts[q_columns].to_numpy().reshape(published.shape),
        path_quantiles(plain.sample_paths, config.quantiles),
    )


def test_coverage_check_validates_the_structure_of_the_published_map(panel: pd.DataFrame) -> None:
    # Fewer PIT rows end by the last backtest origin than by the last week: with min_rows between the two
    # counts, choosing the coverage map's curves by min_rows again would validate the identity instead.
    config = dataclasses.replace(CONFIG, recalibration_min_rows=100)
    calibration = forecast(panel, config).report["calibration"]
    published, checked = calibration["recalibration"], calibration["coverage_recalibration"]
    assert set(published["levels"]["step"]) == {"all"}
    assert published["rows"]["step"]["all"] >= 100 > checked["rows"]["step"]["all"] > 0
    assert set(checked["levels"]) == set(published["levels"])
    assert set(checked["levels"]["step"]) == set(published["levels"]["step"])
    assert calibration["coverage_map_matches_production"] is True
    by_class = forecast(panel, dataclasses.replace(CONFIG, recalibration_min_rows=30)).report["calibration"]
    assert len(by_class["recalibration"]["levels"]["step"]) > 1  # class curves as well as the pooled one
    assert set(by_class["coverage_recalibration"]["levels"]["step"]) == set(
        by_class["recalibration"]["levels"]["step"]
    )
    assert by_class["coverage_map_matches_production"] is True
    plain = forecast(panel, dataclasses.replace(CONFIG, recalibrate=False)).report["calibration"]
    assert plain["coverage_recalibration"] is None
    assert plain["coverage_map_matches_production"] is None


def with_erratic_series(panel: pd.DataFrame, n: int = 6, seed: int = 4) -> pd.DataFrame:
    """``panel`` plus ``n`` erratic series (the class the production recipe sends to LightGBM), with price
    and in-stock columns on every row."""
    rng = np.random.default_rng(seed)
    periods = np.sort(panel["period"].unique())
    erratic = pd.DataFrame(
        {
            "series_id": np.repeat([f"erratic{i}" for i in range(n)], len(periods)),
            "period": np.tile(periods, n),
            "y": (rng.negative_binomial(0.6, 0.03, n * len(periods)) + 1).astype(float),
        }
    )
    rows = pd.concat([panel[["series_id", "period", "y"]], erratic], ignore_index=True)
    rows["price"] = rng.uniform(5.0, 15.0, len(rows))
    rows["in_stock"] = rng.random(len(rows)) > 0.1
    return rows.sort_values(["series_id", "period"], ignore_index=True)


class Recording:
    """Wraps a forecaster and records every training frame it is fitted on."""

    def __init__(self, model: Forecaster, fits: list[tuple[str, pd.DataFrame]]) -> None:
        self.model = model
        self.name = model.name
        self.fits = fits

    def fit(self, train: pd.DataFrame) -> "Recording":
        self.fits.append((self.name, train))
        self.model.fit(train)
        return self

    def predict(self, horizon: int) -> pd.DataFrame:
        return self.model.predict(horizon)


def test_forecast_fits_every_model_on_rows_up_to_its_origin_only(
    panel: pd.DataFrame, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENGINE_SPEC rule 1 on the frames forecast() actually passes: every model fit (recipe members,
    fallbacks and baselines) gets exactly the rows of its series up to a backtest origin or the last week."""
    data = with_erratic_series(panel)
    fits: list[tuple[str, pd.DataFrame]] = []
    recipe_cuts: list[pd.Timestamp] = []
    real_build, real_fit = registry.build_model, RecipeForecaster.fit  # the function pipeline imported

    def recording_build(name: str, settings: ModelSettings | None = None) -> Forecaster:
        return Recording(real_build(name, settings), fits)

    def recording_fit(self: RecipeForecaster, train: pd.DataFrame) -> RecipeForecaster:
        recipe_cuts.append(train["period"].max())
        return real_fit(self, train)

    monkeypatch.setattr(pipeline, "build_model", recording_build)
    monkeypatch.setattr(RecipeForecaster, "fit", recording_fit)
    output = forecast(data, CONFIG)
    assert output.report["models_used"]["1*lightgbm+1*auto_theta"] > 0

    origins = rolling_origins(
        END, horizon=CONFIG.horizon, windows=CONFIG.backtest_windows, step=CONFIG.backtest_step
    )
    assert recipe_cuts == [*origins, END]
    fitted = {name for name, _ in fits}
    assert {*PRODUCTION_RECIPE.model_names(), *BASELINES} <= fitted
    for name, train in fits:
        cut = train["period"].max()
        assert cut in {*origins, END}, name
        expected = data.loc[(data["period"] <= cut) & data["series_id"].isin(train["series_id"])]
        assert len(train) == len(expected), name  # every row of its series up to the cut, none after
    for name in BASELINES:  # backtested at every origin (naive, ma13 and zero also serve the recipe)
        assert set(origins) <= {train["period"].max() for n, train in fits if n == name}


def test_backtest_at_an_origin_ignores_every_value_after_it(panel: pd.DataFrame) -> None:
    """Changing demand, prices and stockout flags after a backtest origin leaves the production recipe's
    forecasts at that origin, and the scales and classes of its scaled errors, unchanged."""
    data = with_erratic_series(panel)
    origin = rolling_origins(
        END, horizon=CONFIG.horizon, windows=CONFIG.backtest_windows, step=CONFIG.backtest_step
    )[0]
    later = (data["period"] > origin).to_numpy()
    rng = np.random.default_rng(9)
    changed = data.copy()
    changed.loc[later, "y"] = rng.poisson(40, later.sum()).astype(float)
    changed.loc[later, "price"] = rng.uniform(50.0, 60.0, later.sum())
    changed.loc[later, "in_stock"] = ~changed.loc[later, "in_stock"]
    settings = ModelSettings(season_length=CONFIG.season_length)

    def run(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, RecipeForecaster]:
        recipe = RecipeForecaster(PRODUCTION_RECIPE, settings, min_history=CONFIG.min_history)
        models = [recipe, *(build_model(name, settings) for name in BASELINES)]
        backtest = run_backtest(frame, models, origins=[origin], horizon=CONFIG.horizon)
        errors = scaled_errors(
            backtest.loc[backtest["model"] == "recipe"], frame, min_history=CONFIG.min_history
        )
        return backtest, errors, recipe

    base, base_errors, recipe = run(data)
    other, other_errors, _ = run(changed)
    assert recipe.assignments_ is not None
    assert (recipe.assignments_["model"] == "1*lightgbm+1*auto_theta").any()
    assert not np.array_equal(base["y"].to_numpy(), other["y"].to_numpy())  # the actuals did change
    np.testing.assert_array_equal(base["mean"].to_numpy(), other["mean"].to_numpy())
    kept = ["origin", "series_id", "demand_class", "step", "mean", "scale"]
    pd.testing.assert_frame_equal(base_errors[kept], other_errors[kept])


def test_config_validates_calibration_settings() -> None:
    with pytest.raises(ValueError, match="residual_cap_quantile"):
        ForecastConfig(residual_cap_quantile=0.2)
    with pytest.raises(ValueError, match="recalibration_min_rows"):
        ForecastConfig(recalibration_min_rows=0)
    with pytest.raises(ValueError, match="recalibrate_below"):
        ForecastConfig(recalibrate_below=0.0)


FROZEN_CONFIG = Path(__file__).resolve().parents[3] / "research" / "results" / "FROZEN_CONFIG.json"


@pytest.mark.skipif(not FROZEN_CONFIG.exists(), reason="research results not present")
def test_defaults_are_the_frozen_configuration() -> None:
    frozen = json.loads(FROZEN_CONFIG.read_text())
    assert frozen["engine_version"] == ENGINE_VERSION
    assert frozen["recipe"] == PRODUCTION_RECIPE.to_json()
    defaults = dataclasses.asdict(ForecastConfig())
    assert {k: list(v) if isinstance(v, tuple) else v for k, v in defaults.items()} == frozen[
        "forecast_config"
    ]
