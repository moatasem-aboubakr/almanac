import numpy as np
import pandas as pd
import pytest

from almanac.engine.backtest import run_backtest
from almanac.engine.calibration import (
    build_pools,
    holdout_forecasts,
    level_scale,
    path_quantiles,
    pit_hits,
    sample_paths,
    scaled_errors,
    validate_coverage,
)
from almanac.engine.classify import classify
from almanac.engine.models.baselines import Naive

START = pd.Timestamp("2024-01-01")


def weekly(name: str, values: list[float], first_week: int = 0) -> pd.DataFrame:
    periods = START + pd.to_timedelta(7 * (first_week + np.arange(len(values))), unit="D")
    return pd.DataFrame({"series_id": name, "period": periods, "y": np.asarray(values, dtype=float)})


def test_level_scale_is_the_recent_mean_with_a_floor() -> None:
    panel = pd.concat(
        [
            weekly("long", [100.0] * 10 + [2.0] * 13),
            weekly("short", [3.0, 5.0], first_week=21),
            weekly("quiet", [9.0] + [0.0] * 22),
        ]
    )
    scale = level_scale(panel, window=13, floor=0.25)
    assert scale.to_dict() == {"long": 2.0, "quiet": 0.25, "short": 4.0}
    with pytest.raises(ValueError, match="window"):
        level_scale(panel, window=0)
    with pytest.raises(ValueError, match="relative_floor"):
        level_scale(panel, relative_floor=-1.0)


def test_level_scale_relative_floor_follows_the_series_order_size() -> None:
    # "lots" sells 40 units every tenth week and nothing in the last 13; "steady" sells 6 a week.
    lots = [40.0 if week % 10 == 0 else 0.0 for week in range(30)] + [0.0] * 13
    panel = pd.concat([weekly("lots", lots), weekly("steady", [6.0] * 43)])
    assert level_scale(panel, floor=0.1).to_dict() == {"lots": 0.1, "steady": 6.0}
    relative = level_scale(panel, floor=0.1, relative_floor=0.25)
    assert relative.to_dict() == {"lots": 10.0, "steady": 6.0}  # 0.25 * 40; 0.25 * 6 does not bind


def test_scaled_errors_use_scale_and_class_at_each_origin() -> None:
    # "grows" has three weeks at the first origin (short) and many sales by the second.
    panel = pd.concat([weekly("steady", [4.0] * 30), weekly("grows", [1.0, 2.0] * 12, first_week=6)])
    origins = [START + pd.Timedelta(weeks=8), START + pd.Timedelta(weeks=20)]
    backtest = run_backtest(panel, [Naive()], origins=origins, horizon=4)
    errors = scaled_errors(backtest, panel, min_history=8)
    assert list(errors.columns) == [
        "origin",
        "series_id",
        "demand_class",
        "step",
        "y",
        "mean",
        "scale",
        "error",
    ]
    for origin in origins:
        train = panel.loc[panel["period"] <= origin]
        rows = errors.loc[(errors["origin"] == origin) & (errors["series_id"] == "grows")]
        assert rows["scale"].iloc[0] == pytest.approx(level_scale(train)["grows"])
        expected_class = classify(train, min_history=8).set_index("series_id").loc["grows", "demand_class"]
        assert (rows["demand_class"] == expected_class).all()
        np.testing.assert_allclose(rows["error"], (rows["y"] - rows["mean"]) / rows["scale"])
    first = errors.loc[(errors["origin"] == origins[0]) & (errors["series_id"] == "grows"), "demand_class"]
    assert (first == "short").all()


def test_scaled_errors_drop_incomplete_vectors() -> None:
    panel = weekly("a", [1.0, 3.0] * 10)
    backtest = run_backtest(panel, [Naive()], origins=[START + pd.Timedelta(weeks=10)], horizon=3)
    backtest.loc[backtest.index[1], "mean"] = np.nan
    assert scaled_errors(backtest, panel, min_history=4).empty


def errors_frame(
    classes: dict[str, int], horizon: int = 3, origins: int = 1, seed: int = 0, spacing: int = 1
) -> pd.DataFrame:
    """Synthetic scaled-error frame with the given number of series per class, origins ``spacing`` weeks
    apart."""
    rng = np.random.default_rng(seed)
    rows = []
    for o in range(0, origins * spacing, spacing):
        for name, count in classes.items():
            for i in range(count):
                error = rng.normal(size=horizon)
                rows.append(
                    pd.DataFrame(
                        {
                            "origin": START + pd.Timedelta(weeks=o),
                            "series_id": f"{name}{i}",
                            "demand_class": name,
                            "step": np.arange(1, horizon + 1),
                            "y": 10.0 + error,
                            "mean": 10.0,
                            "scale": 1.0,
                            "error": error,
                        }
                    )
                )
    return pd.concat(rows, ignore_index=True)


def test_build_pools_falls_back_to_all_classes_for_small_pools() -> None:
    pools = build_pools(errors_frame({"smooth": 6, "lumpy": 2}), horizon=3, min_pool_size=5)
    assert pools.by_class["smooth"].shape == (6, 3)
    assert pools.for_class("smooth").shape == (6, 3)
    assert pools.for_class("lumpy").shape == (8, 3)
    assert pools.for_class("never_seen").shape == (8, 3)
    with pytest.raises(ValueError, match="no complete"):
        build_pools(errors_frame({"smooth": 1}).assign(error=np.nan), horizon=3)


def test_sample_paths_shift_and_scale_the_drawn_vectors() -> None:
    errors = errors_frame({"smooth": 1}, horizon=2)
    errors["error"] = [1.0, -3.0]
    pools = build_pools(errors, horizon=2, min_pool_size=1)
    paths = sample_paths(
        np.array([[5.0, 5.0], [1.0, 2.0]]),
        np.array([2.0, 1.0]),
        ["smooth", "smooth"],
        pools,
        n_paths=100,
        rng=np.random.default_rng(0),
    )
    assert paths.shape == (2, 100, 2)
    assert paths.dtype == np.float32
    np.testing.assert_array_equal(paths[0], np.tile([7.0, 0.0], (100, 1)))  # 5 + 2*(-3) clipped to 0
    np.testing.assert_array_equal(paths[1], np.tile([2.0, 0.0], (100, 1)))


def test_sample_paths_are_seeded_non_negative_and_validated() -> None:
    pools = build_pools(errors_frame({"smooth": 60, "lumpy": 60}, horizon=4), horizon=4)
    mean = np.random.default_rng(1).uniform(0, 3, (7, 4))
    classes = ["smooth", "lumpy", "smooth", "short", "lumpy", "smooth", "smooth"]
    first = sample_paths(mean, np.ones(7), classes, pools, n_paths=200, rng=np.random.default_rng(9))
    second = sample_paths(mean, np.ones(7), classes, pools, n_paths=200, rng=np.random.default_rng(9))
    assert first.tobytes() == second.tobytes()
    assert (first >= 0).all()
    with pytest.raises(ValueError, match="same horizon"):
        sample_paths(mean[:, :3], np.ones(7), classes, pools, n_paths=200, rng=np.random.default_rng(0))
    with pytest.raises(ValueError, match="one entry per series"):
        sample_paths(mean, np.ones(6), classes, pools, n_paths=200, rng=np.random.default_rng(0))


def test_path_quantiles_match_numpy() -> None:
    paths = np.random.default_rng(2).gamma(2.0, 1.0, (3, 500, 4)).astype(np.float32)
    result = path_quantiles(paths, [0.1, 0.5, 0.9])
    assert result.shape == (3, 4, 3)
    np.testing.assert_allclose(result, np.moveaxis(np.quantile(paths, [0.1, 0.5, 0.9], axis=1), 0, -1))


def test_pit_hits_split_ties_in_proportion() -> None:
    # 70% of the forecast mass at zero and an actual of zero: F(y-) = 0, F(y) = 0.7.
    np.testing.assert_allclose(pit_hits([0.0], [0.7], 0.5), [0.5 / 0.7])
    np.testing.assert_allclose(pit_hits([0.0, 0.0], [0.7, 0.7], 0.9), [1.0, 1.0])
    # No tie: the PIT is F(y) itself.
    np.testing.assert_array_equal(pit_hits([0.3, 0.6], [0.3, 0.6], 0.5), [1.0, 0.0])
    # Actual above the atom: F(y-) = 0.7 > 0.5, never a hit.
    np.testing.assert_array_equal(pit_hits([0.7], [0.75], 0.5), [0.0])


def exchangeable_errors(
    horizon: int, origins: int, spacing: int, *, n: int = 500, seed: int = 4, shift: float = 0.0
) -> pd.DataFrame:
    """Errors with a shared random level across the horizon (sums are wider than independent weeks would
    give); ``y = max(0, mean + scale * error)`` as the sample paths are, so the paths are calibrated."""
    rng = np.random.default_rng(seed)
    frames = []
    for o in range(origins):
        for i in range(n):
            error = rng.normal(size=horizon) + rng.normal() - shift
            level = rng.uniform(1, 20)
            mean = 0.0 if shift else 100.0
            frames.append(
                pd.DataFrame(
                    {
                        "origin": START + pd.Timedelta(weeks=o * spacing),
                        "series_id": f"s{i}",
                        "demand_class": "smooth" if i % 2 else "lumpy",
                        "step": np.arange(1, horizon + 1),
                        "y": np.maximum(mean + level * error, 0.0),
                        "mean": mean,
                        "scale": level,
                        "error": error,
                    }
                )
            )
    return pd.concat(frames, ignore_index=True)


def test_validate_coverage_is_close_to_nominal_for_exchangeable_errors() -> None:
    errors = exchangeable_errors(horizon=4, origins=3, spacing=4)
    quantiles = [0.1, 0.5, 0.9]
    result = validate_coverage(errors, quantiles=quantiles, n_paths=400, sum_lengths=(2, 4, 8), seed=1)
    overall = result.loc[result["demand_class"] == "all"]
    assert set(overall["aggregation"]) == {"step", "sum"}
    assert sorted(overall.loc[overall["aggregation"] == "sum", "k"].unique()) == [2, 4]
    assert set(overall["kind"]) == {"quantile", "interval_80"}
    assert (overall["n"] == 500).all()
    assert set(result["demand_class"]) == {"all", "smooth", "lumpy"}
    gap = (overall["observed"] - overall["nominal"]).abs()
    assert gap.max() < 0.06, overall.assign(gap=gap).sort_values("gap").tail(3)
    # Without ties the two conventions agree with the PIT.
    np.testing.assert_allclose(overall["observed_closed"], overall["observed"], atol=0.01)
    np.testing.assert_allclose(overall["observed_open"], overall["observed"], atol=0.01)


def test_validate_coverage_handles_ties_at_zero() -> None:
    # Mean 0 and errors centred at -1 per unit of scale: about 70% of the weeks are zero.
    errors = exchangeable_errors(horizon=2, origins=3, spacing=2, shift=1.0)
    assert 0.6 < (errors["y"] == 0).mean() < 0.8
    result = validate_coverage(errors, quantiles=[0.25, 0.5, 0.75], n_paths=400, sum_lengths=(), seed=2)
    rows = result.loc[(result["demand_class"] == "all") & (result["kind"] == "quantile")]
    median = rows.loc[rows["nominal"] == 0.5]
    # The median forecast is 0: every zero week is a tie that the closed convention counts as a hit.
    assert (median["observed_closed"] > 0.6).all()
    assert (median["observed_open"] == 0.0).all()
    assert ((rows["observed"] - rows["nominal"]).abs() < 0.06).all(), rows


def test_holdout_pools_only_use_vectors_known_at_the_test_origin() -> None:
    # Origins at weeks 0, 2 and 4, horizon 4: the test origin is week 4. Steps 1-2 may use origins 0 and 2;
    # steps 3-4 only origin 0, because origin 2's errors at steps 3-4 are weeks 5-6, after the test origin.
    errors = exchangeable_errors(horizon=4, origins=3, spacing=2, n=100)
    forecasts = holdout_forecasts(errors, quantiles=[0.1, 0.5, 0.9], n_paths=200, sum_lengths=(2, 3))
    assert list(forecasts.columns) == [
        "series_id",
        "demand_class",
        "scale",
        "aggregation",
        "k",
        "y",
        "mean",
        "q0.1",
        "q0.5",
        "q0.9",
        "cdf_below",
        "cdf_at",
        "pool_origins",
    ]
    used = forecasts.groupby(["aggregation", "k"])["pool_origins"].first().to_dict()
    assert used == {
        ("step", 1): 2,
        ("step", 2): 2,
        ("step", 3): 1,
        ("step", 4): 1,
        ("sum", 2): 2,
        ("sum", 3): 1,
    }
    test = errors.loc[errors["origin"] == errors["origin"].max()]
    sums = forecasts.loc[(forecasts["aggregation"] == "sum") & (forecasts["k"] == 3)].set_index("series_id")
    expected = test.loc[test["step"] <= 3].groupby("series_id")[["y", "mean"]].sum()
    pd.testing.assert_frame_equal(sums[["y", "mean"]], expected.loc[sums.index], check_names=False)

    # Errors after the test origin (origin 2, steps 3-4) cannot change any forecast.
    late = (errors["origin"] == START + pd.Timedelta(weeks=2)) & (errors["step"] >= 3)
    leaked = errors.assign(error=errors["error"].where(~late, 1e6))
    again = holdout_forecasts(leaked, quantiles=[0.1, 0.5, 0.9], n_paths=200, sum_lengths=(2, 3))
    pd.testing.assert_frame_equal(again, forecasts)


def test_validate_coverage_needs_an_earlier_origin() -> None:
    with pytest.raises(ValueError, match="earlier"):
        validate_coverage(errors_frame({"smooth": 5}), quantiles=[0.1, 0.9])
    with pytest.raises(ValueError, match="backtest errors"):
        validate_coverage(errors_frame({"smooth": 5}).iloc[:0], quantiles=[0.1, 0.9])
    two_origins = errors_frame({"smooth": 5}, origins=2)  # one week apart: only step 1 can be scored
    result = validate_coverage(two_origins, quantiles=[0.1, 0.9], min_pool_size=1)
    assert set(zip(result["aggregation"], result["k"], strict=True)) == {("step", 1)}
