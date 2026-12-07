import dataclasses

import numpy as np
import pandas as pd
import pytest

from almanac.engine.backtest import run_backtest
from almanac.engine.calibration import (
    QuantileMap,
    build_pools,
    coverage_table,
    fit_quantile_map,
    holdout_forecasts,
    holdout_pits,
    level_scale,
    path_quantiles,
    pit_hits,
    recalibrated_quantiles,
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


# --- residual cap ---------------------------------------------------------------------------------------


def test_build_pools_caps_errors_at_a_quantile_of_the_pool() -> None:
    errors = errors_frame({"smooth": 60, "lumpy": 60}, horizon=3)
    errors.loc[errors.index[:3], "error"] = 1e4  # one vector from a series whose scale was tiny
    uncapped = build_pools(errors, horizon=3)
    assert uncapped.cap is None
    assert uncapped.pooled.max() == 1e4
    capped = build_pools(errors, horizon=3, cap_quantile=0.99)
    expected = float(np.quantile(np.abs(uncapped.pooled), 0.99))
    assert capped.cap == pytest.approx(expected)
    assert np.abs(capped.pooled).max() == pytest.approx(expected)
    np.testing.assert_array_equal(capped.pooled, np.clip(uncapped.pooled, -expected, expected))
    assert sum(len(v) for v in capped.by_class.values()) == len(capped.pooled)
    with pytest.raises(ValueError, match="cap_quantile"):
        build_pools(errors, horizon=3, cap_quantile=0.0)


def pathological_errors(horizon: int = 13, n: int = 500, seed: int = 5) -> pd.DataFrame:
    """A pool of ordinary scaled errors plus one vector of +5,000 scales at every step: the error vector
    of a series whose scale was 0.1 unit when it sold 500 units."""
    rng = np.random.default_rng(seed)
    values = rng.normal(0.0, 1.0, (n + 1, horizon))
    values[-1] = 5_000.0
    return pd.DataFrame(
        {
            "origin": START,
            "series_id": np.repeat([f"s{i}" for i in range(n + 1)], horizon),
            "demand_class": "smooth",
            "step": np.tile(np.arange(1, horizon + 1), n + 1),
            "y": 0.0,
            "mean": 0.0,
            "scale": 1.0,
            "error": values.ravel(),
        }
    )


def test_capped_pools_keep_lead_time_sums_sane_for_a_pathological_pool() -> None:
    errors = pathological_errors()
    rng = np.random.default_rng(0)
    mean = rng.uniform(0.5, 20.0, (40, 1)) * np.ones((1, 13))
    scale = mean[:, 0] * rng.uniform(0.5, 2.0, 40)
    classes = ["smooth"] * 40
    point_sum = mean.sum(axis=1)

    def sums(cap: float | None) -> np.ndarray:
        pools = build_pools(errors, horizon=13, cap_quantile=cap)
        paths = sample_paths(mean, scale, classes, pools, n_paths=1000, rng=np.random.default_rng(1))
        total: np.ndarray = paths.sum(axis=2, dtype=np.float64)
        return total

    capped = sums(0.99)
    assert (capped.mean(axis=1) <= np.quantile(capped, 0.995, axis=1)).all()
    assert (capped.mean(axis=1) <= 3.0 * point_sum).all()
    # Without the cap the same pool gives SKUs whose mean 13-week demand is many times the point forecast
    # and above nearly all of their own paths: the product bug the cap fixes.
    raw = sums(None)
    assert (raw.mean(axis=1) > 10.0 * point_sum).any()
    assert (raw.mean(axis=1) > np.quantile(raw, 0.995, axis=1)).any()


# --- quantile-level recalibration -----------------------------------------------------------------------


def pit_rows(
    below: np.ndarray, at: np.ndarray, *, origin_week: int = 0, k: int = 1, aggregation: str = "step"
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "origin": START + pd.Timedelta(weeks=origin_week),
            "series_id": [f"s{i}" for i in range(len(below))],
            "demand_class": np.where(np.arange(len(below)) % 2 == 0, "smooth", "lumpy"),
            "aggregation": aggregation,
            "k": k,
            "cdf_below": below,
            "cdf_at": at,
        }
    )


def test_quantile_map_is_identity_when_calibrated() -> None:
    p = (np.arange(4000) + 0.5) / 4000  # continuous, exactly uniform PITs
    continuous = fit_quantile_map(pit_rows(p, p), min_rows=100)
    tau = np.array([0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95])
    np.testing.assert_allclose(continuous.levels(tau), tau, atol=2e-3)
    # With an atom at zero (60% of the mass, hit 60% of the time) the randomized PIT is uniform too.
    rng = np.random.default_rng(3)
    zero = rng.random(20_000) < 0.6
    upper = rng.uniform(0.6, 1.0, 20_000)
    atoms = fit_quantile_map(pit_rows(np.where(zero, 0.0, upper), np.where(zero, 0.6, upper)), min_rows=100)
    np.testing.assert_allclose(atoms.levels(tau), tau, atol=0.015)
    assert QuantileMap.identity().levels(tau).tolist() == tau.tolist()


def test_quantile_map_inverts_the_hit_rates_and_is_monotone() -> None:
    # PIT = U**2: hit rate H(t) = sqrt(t), so the level with hit rate tau is tau**2 (the lower tail is too
    # high, as in the VN1 study).
    u = (np.arange(10_000) + 0.5) / 10_000
    qmap = fit_quantile_map(pit_rows(u**2, u**2), min_rows=100)
    tau = np.array([0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95])
    np.testing.assert_allclose(qmap.levels(tau), tau**2, atol=2e-3)
    fine = np.linspace(0.0, 1.0, 2001)
    rng = np.random.default_rng(8)
    below = rng.uniform(0, 1, 3000) ** 3
    noisy = fit_quantile_map(
        pit_rows(below, np.minimum(below + rng.uniform(0, 0.3, 3000), 1.0)), min_rows=100
    )
    for demand_class in ("all", "smooth", "lumpy", "never_seen"):
        levels = noisy.levels(fine, demand_class=demand_class)
        assert (np.diff(levels) >= 0).all()
        assert levels.min() >= 0.0
        assert levels.max() <= 1.0
    lower_only = dataclasses.replace(qmap, mapped_below=0.5)
    np.testing.assert_allclose(lower_only.levels(tau[:3]), tau[:3] ** 2, atol=2e-3)
    assert lower_only.levels(tau[3:]).tolist() == tau[3:].tolist()
    assert (np.diff(lower_only.levels(fine)) >= 0).all()


def test_quantile_map_falls_back_to_pooled_then_identity() -> None:
    u = (np.arange(2000) + 0.5) / 2000
    rows = pit_rows(u**2, u**2)
    rows.loc[rows.index[:30], "demand_class"] = "short"  # too few rows for its own curve
    qmap = fit_quantile_map(rows, min_rows=500)
    assert set(qmap.hit_rates["step"]) == {"all", "smooth", "lumpy"}
    assert "sum" not in qmap.hit_rates
    np.testing.assert_array_equal(qmap.levels([0.1, 0.9], demand_class="short"), qmap.levels([0.1, 0.9]))
    assert qmap.levels([0.1, 0.9], aggregation="sum").tolist() == [0.1, 0.9]  # no sum rows: identity
    pooled_only = fit_quantile_map(rows, by_class=False, min_rows=500)
    assert set(pooled_only.hit_rates["step"]) == {"all"}
    assert fit_quantile_map(rows.iloc[:100], min_rows=500).hit_rates == {}
    with pytest.raises(ValueError, match="min_rows"):
        fit_quantile_map(rows, min_rows=0)
    with pytest.raises(ValueError, match="mapped_below"):
        fit_quantile_map(rows, mapped_below=0.0)


def test_quantile_map_like_copies_the_structure_of_another_map() -> None:
    u = (np.arange(2000) + 0.5) / 2000
    rows = pit_rows(u**2, u**2)
    rows.loc[rows.index[:30], "demand_class"] = "short"
    template = fit_quantile_map(rows, min_rows=500)  # all, smooth and lumpy; short uses the pooled curve
    assert template.structure() == {"step": ["all", "lumpy", "smooth"]}
    # 200 rows: the min_rows rule alone gives the identity.
    few = rows.iloc[np.concatenate([np.arange(0, 2000, 20), np.arange(1, 2000, 20)])]
    assert fit_quantile_map(few, min_rows=500).hit_rates == {}
    like = fit_quantile_map(few, min_rows=500, like=template)
    assert like.structure() == template.structure()
    assert like.rows["step"] == {"all": 200, "lumpy": 98, "smooth": 98}  # and 4 short rows
    assert like.levels([0.1], demand_class="short").tolist() == like.levels([0.1]).tolist()
    # A curve of the template without rows here is left out: the class falls back to the pooled curve.
    smooth_only = fit_quantile_map(few.loc[few["demand_class"] != "lumpy"], min_rows=500, like=template)
    assert smooth_only.structure() == {"step": ["all", "smooth"]}
    # No curve in the template: identity, however many rows.
    assert fit_quantile_map(rows, min_rows=1, like=QuantileMap.identity()).hit_rates == {}
    # by_class=False templates stay pooled even when classes have rows.
    pooled = fit_quantile_map(rows, by_class=False, min_rows=500)
    assert fit_quantile_map(few, min_rows=500, like=pooled).structure() == {"step": ["all"]}


def test_quantile_map_uses_only_rows_whose_weeks_precede_the_origin() -> None:
    u = (np.arange(3000) + 0.5) / 3000
    early = pit_rows(u**2, u**2, origin_week=0, k=4)
    # Week 8 is the evaluated origin: origin 4's step 4 ends at week 8 (allowed), its 5-week sum at week 9.
    edge = pit_rows(u**2, u**2, origin_week=4, k=4)
    late = pit_rows(np.ones(3000), np.ones(3000), origin_week=4, k=5)  # all actuals above every path
    late_sum = late.assign(aggregation="sum")
    before = START + pd.Timedelta(weeks=8)
    leaked = fit_quantile_map(pd.concat([early, edge, late, late_sum]), before=before, min_rows=100)
    clean = fit_quantile_map(pd.concat([early, edge]), min_rows=100)
    tau = np.linspace(0.01, 0.99, 50)
    np.testing.assert_array_equal(leaked.levels(tau), clean.levels(tau))
    assert "sum" not in leaked.hit_rates
    everything = fit_quantile_map(pd.concat([early, edge, late]), min_rows=100)
    assert not np.allclose(everything.levels(tau), clean.levels(tau))


def test_holdout_pits_are_built_from_earlier_origins_only() -> None:
    errors = exchangeable_errors(horizon=4, origins=4, spacing=4, n=120)
    pits = holdout_pits(errors, n_paths=200, sum_lengths=(2, 4), min_pool_size=10)
    origins = sorted(errors["origin"].unique())
    assert sorted(pits["origin"].unique()) == origins[1:]
    assert list(pits.columns) == [
        "origin",
        "series_id",
        "demand_class",
        "aggregation",
        "k",
        "cdf_below",
        "cdf_at",
    ]
    # Errors of the last origin are never pooled: they cannot change any PIT row.
    last = errors["origin"] == origins[-1]
    again = holdout_pits(
        errors.assign(error=errors["error"].where(~last, 1e6)),
        n_paths=200,
        sum_lengths=(2, 4),
        min_pool_size=10,
    )
    pd.testing.assert_frame_equal(again, pits)
    assert holdout_pits(errors.loc[errors["origin"] == origins[0]]).empty


def test_recalibrated_holdout_reads_quantiles_at_the_mapped_levels() -> None:
    errors = exchangeable_errors(horizon=4, origins=3, spacing=4, n=300)
    quantiles = [0.1, 0.5, 0.9]
    u = (np.arange(4000) + 0.5) / 4000
    qmap = fit_quantile_map(pit_rows(u**2, u**2), min_rows=100)
    plain = holdout_forecasts(errors, quantiles=quantiles, n_paths=400, sum_lengths=(4,), seed=3)
    mapped = holdout_forecasts(
        errors, quantiles=quantiles, n_paths=400, sum_lengths=(4,), seed=3, quantile_map=qmap
    )
    for q in quantiles:
        np.testing.assert_allclose(
            mapped[f"level_q{q:g}"].loc[mapped["aggregation"] == "step"], q**2, atol=2e-3
        )
        assert mapped[f"level_q{q:g}"].loc[mapped["aggregation"] == "sum"].tolist() == [q] * 300
    np.testing.assert_array_equal(mapped[["cdf_below", "cdf_at"]], plain[["cdf_below", "cdf_at"]])
    steps = mapped["aggregation"] == "step"
    assert (mapped.loc[steps, "q0.1"] <= plain.loc[steps, "q0.1"] + 1e-9).all()
    table = coverage_table(mapped, quantiles=quantiles)
    hit = table.loc[(table["demand_class"] == "all") & (table["aggregation"] == "step") & (table["k"] == 1)]
    # The paths are calibrated, so reading them at q**2 gives hit rates near q**2.
    observed = hit.loc[hit["kind"] == "quantile"].set_index("nominal")["observed"]
    np.testing.assert_allclose(observed.to_numpy(), np.array(quantiles) ** 2, atol=0.06)


def test_recalibrated_quantiles_match_numpy_per_class() -> None:
    paths = np.random.default_rng(2).gamma(2.0, 1.0, (4, 500, 3)).astype(np.float32)
    u = (np.arange(4000) + 0.5) / 4000
    rows = pd.concat([pit_rows(u**2, u**2), pit_rows(u, u).assign(demand_class="erratic")])
    qmap = fit_quantile_map(rows, min_rows=100)
    classes = ["smooth", "erratic", "short", "smooth"]
    values, levels = recalibrated_quantiles(paths, [0.1, 0.5, 0.9], classes, qmap)
    assert values.shape == (4, 3, 3)
    for i, demand_class in enumerate(classes):
        expected = qmap.levels([0.1, 0.5, 0.9], demand_class=demand_class)
        np.testing.assert_array_equal(levels[i], expected)
        np.testing.assert_allclose(values[i], np.quantile(paths[i], expected, axis=0).T)
    identity, _ = recalibrated_quantiles(paths, [0.1, 0.5, 0.9], classes, QuantileMap.identity())
    np.testing.assert_allclose(identity, path_quantiles(paths, [0.1, 0.5, 0.9]))
    with pytest.raises(ValueError, match="one entry per series"):
        recalibrated_quantiles(paths, [0.5], classes[:3], qmap)
