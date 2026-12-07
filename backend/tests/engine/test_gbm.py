from typing import Any

import numpy as np
import pandas as pd
import pytest

from almanac.engine.backtest import run_backtest
from almanac.engine.models.base import prediction_matrix
from almanac.engine.models.gbm import LightGBMForecaster, _history
from almanac.engine.models.registry import build_model

END = pd.Timestamp("2024-06-03")
WEEKS = 90


def panel(n_series: int = 24, weeks: int = WEEKS, seed: int = 0) -> pd.DataFrame:
    """Seasonal Poisson demand at different levels and densities, with prices and two static columns."""
    rng = np.random.default_rng(seed)
    periods = END - pd.to_timedelta(7 * np.arange(weeks)[::-1], unit="D")
    frames = []
    for i in range(n_series):
        level = 0.5 + 3.0 * i
        season = 1.0 + 0.4 * np.sin(2 * np.pi * np.arange(weeks) / 52)
        y = rng.poisson(level * season).astype(float)
        y[0] = max(y[0], 1.0)
        price = np.where(y > 0, 10.0 + i + rng.normal(0, 0.5, weeks), np.nan)
        frames.append(
            pd.DataFrame(
                {
                    "series_id": f"s{i:02d}",
                    "period": periods,
                    "y": y,
                    "price": price,
                    "in_stock": True,
                    "static_group": f"g{i % 3}",
                    "static_region": "north" if i % 2 else "south",
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def small(**overrides: Any) -> LightGBMForecaster:
    settings: dict[str, Any] = {"n_estimators": 40, "min_data_in_leaf": 5, "num_leaves": 15, "num_threads": 1}
    return LightGBMForecaster(**(settings | overrides))


def matrix(model: LightGBMForecaster, data: pd.DataFrame, horizon: int) -> np.ndarray:
    predicted = model.fit(data).predict(horizon)
    ids = pd.Index(sorted(data["series_id"].unique()))
    return prediction_matrix(predicted, ids, horizon)


def test_registered_and_forecasts_every_series_and_step() -> None:
    model = build_model("lightgbm")
    assert isinstance(model, LightGBMForecaster)
    assert model.name == "lightgbm"
    data = panel()
    predicted = small().fit(data).predict(5)
    assert list(predicted.columns) == ["series_id", "step", "mean"]
    assert len(predicted) == 24 * 5
    assert np.isfinite(predicted["mean"]).all()


def test_learns_level_and_shared_seasonality() -> None:
    forecast = matrix(small(n_estimators=150, use_calendar=True), panel(), 4)
    weeks = WEEKS + np.arange(4)
    truth = np.outer(0.5 + 3.0 * np.arange(24), 1.0 + 0.4 * np.sin(2 * np.pi * weeks / 52))
    busy = truth.mean(axis=1) > 10
    np.testing.assert_allclose(forecast[busy].mean(axis=1), truth[busy].mean(axis=1), rtol=0.2)


@pytest.mark.parametrize("horizon", [13, 52])
def test_example_features_use_nothing_after_their_origin(horizon: int) -> None:
    data = panel()
    full = _history(data, use_price=True, use_static=True)
    model = small(use_calendar=True)
    model.fit(data)
    for origin in (60, 75):
        cut = _history(
            data.loc[data["period"] <= END - (WEEKS - 1 - origin) * pd.Timedelta(weeks=1)],
            use_price=True,
            use_static=True,
        )
        block_full, level_full = model._origin_block(full, origin)
        block_cut, level_cut = model._origin_block(cut, origin)
        np.testing.assert_array_equal(level_full, level_cut)
        np.testing.assert_array_equal(block_full, block_cut)
        rows = np.arange(len(level_full))
        for step in range(1, horizon + 1):
            np.testing.assert_array_equal(
                model._step_block(full, rows, origin, step, level_full),
                model._step_block(cut, rows, origin, step, level_cut),
            )


def test_changing_data_after_the_origin_does_not_change_the_forecast() -> None:
    data = panel(weeks=WEEKS + 13)
    origin = END - pd.Timedelta(weeks=13)
    changed = data.copy()
    after = changed["period"] > origin
    changed.loc[after, "y"] = changed.loc[after, "y"] * 10 + 7
    changed.loc[after, "price"] = 1.0
    first = run_backtest(data, [small()], origins=[origin], horizon=13)
    second = run_backtest(changed, [small()], origins=[origin], horizon=13)
    pd.testing.assert_series_equal(first["mean"], second["mean"])


def test_deterministic_for_a_fixed_seed() -> None:
    data = panel()
    first = matrix(small(seed=3, max_examples=2_000), data, 6)
    second = matrix(small(seed=3, max_examples=2_000), data, 6)
    assert first.tobytes() == second.tobytes()


def test_series_without_sales_get_nan_and_others_survive_missing_prices() -> None:
    data = panel()
    data.loc[data["series_id"] == "s03", "y"] = 0.0
    data.loc[data["series_id"] == "s05", "price"] = np.nan
    forecast = matrix(small(), data, 3)
    assert np.isnan(forecast[3]).all()
    assert np.isfinite(np.delete(forecast, 3, axis=0)).all()


def test_too_few_examples_give_nan_for_every_series() -> None:
    model = small(min_examples=10**6, max_examples=10**6)
    forecast = matrix(model, panel(), 3)
    assert np.isnan(forecast).all()
    assert model.training_examples_ == 0


def test_static_levels_unseen_in_training_are_treated_as_missing() -> None:
    data = panel()
    newcomer = pd.DataFrame(
        {
            "series_id": ["new"],
            "period": [END],
            "y": [30.0],
            "price": [12.0],
            "in_stock": [True],
            "static_group": ["never-seen"],
            "static_region": ["south"],
        }
    )
    with_new_level = pd.concat([data, newcomer], ignore_index=True)
    with_missing_level = pd.concat([data, newcomer.assign(static_group=None)], ignore_index=True)
    first = matrix(small(), with_new_level, 4)
    second = matrix(small(), with_missing_level, 4)
    assert np.isfinite(first).all()
    np.testing.assert_array_equal(first, second)


def test_static_columns_are_ignored_when_disabled() -> None:
    data = panel()
    relabelled = data.assign(static_group=data["static_group"] + "-x", static_region="everywhere")
    model = small(use_static=False)
    np.testing.assert_array_equal(matrix(model, data, 3), matrix(small(use_static=False), relabelled, 3))
    assert not any(name.startswith("static_") for name in model.feature_names())


@pytest.mark.parametrize("objective", ["tweedie", "l2"])
def test_forecasts_are_non_negative(objective: Any) -> None:
    rng = np.random.default_rng(1)
    data = panel()
    data["y"] = np.where(rng.random(len(data)) < 0.85, 0.0, data["y"])
    data.loc[data.groupby("series_id").head(1).index, "y"] = 1.0
    forecast = matrix(small(objective=objective), data, 8)
    finite = forecast[np.isfinite(forecast)]
    assert finite.size > 0
    assert (finite >= 0).all()


def test_out_of_stock_weeks_are_not_training_targets() -> None:
    data = panel()
    model = small()
    model.fit(data).predict(4)
    complete = model.training_examples_
    stocked_out = data.assign(in_stock=data["period"] < END - pd.Timedelta(weeks=10))
    model.fit(stocked_out).predict(4)
    assert complete is not None
    assert model.training_examples_ is not None
    assert model.training_examples_ < complete


def test_feature_names_follow_the_options() -> None:
    model = small(use_price=False)
    model.fit(panel())
    names = model.feature_names()
    assert "price_ratio_13" not in names
    assert "target_week_of_year" not in names
    assert names[-2:] == ["static_group", "static_region"]
    with_options = small(use_calendar=True).fit(panel()).feature_names()
    assert {"price_ratio_13", "target_week_of_year", "last_season"} <= set(with_options)


def test_rejects_bad_settings_and_predict_before_fit() -> None:
    with pytest.raises(ValueError, match="objective"):
        LightGBMForecaster(objective="poisson")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_examples"):
        LightGBMForecaster(max_examples=10, min_examples=20)
    with pytest.raises(RuntimeError, match="fit"):
        LightGBMForecaster().predict(3)
