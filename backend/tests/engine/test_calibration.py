import numpy as np
import pandas as pd
import pytest

from almanac.engine.backtest import run_backtest
from almanac.engine.calibration import (
    build_pools,
    level_scale,
    path_quantiles,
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


def errors_frame(classes: dict[str, int], horizon: int = 3, origins: int = 1, seed: int = 0) -> pd.DataFrame:
    """Synthetic scaled-error frame with the given number of series per class."""
    rng = np.random.default_rng(seed)
    rows = []
    for o in range(origins):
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


def test_validate_coverage_is_close_to_nominal_for_exchangeable_errors() -> None:
    # Errors share a random level across the horizon, so sums are wider than independent weeks would give.
    rng = np.random.default_rng(4)
    frames = []
    horizon = 4
    for o in range(3):
        for i in range(500):
            error = rng.normal(size=horizon) + rng.normal()
            level = rng.uniform(1, 20)
            frames.append(
                pd.DataFrame(
                    {
                        "origin": START + pd.Timedelta(weeks=o),
                        "series_id": f"s{i}",
                        "demand_class": "smooth" if i % 2 else "lumpy",
                        "step": np.arange(1, horizon + 1),
                        "y": 100.0 + level * error,
                        "mean": 100.0,
                        "scale": level,
                        "error": error,
                    }
                )
            )
    errors = pd.concat(frames, ignore_index=True)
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


def test_validate_coverage_needs_an_earlier_origin() -> None:
    with pytest.raises(ValueError, match="earlier"):
        validate_coverage(errors_frame({"smooth": 5}), quantiles=[0.1, 0.9])
    two_origins = errors_frame({"smooth": 5}, origins=2)  # one week apart
    assert not validate_coverage(two_origins, quantiles=[0.1, 0.9], min_pool_size=1).empty
    with pytest.raises(ValueError, match="earlier"):
        validate_coverage(two_origins, quantiles=[0.1, 0.9], min_gap_weeks=3)
