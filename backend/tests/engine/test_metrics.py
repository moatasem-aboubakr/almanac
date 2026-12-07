import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from almanac.engine.metrics import (
    bias,
    bootstrap_ci,
    coverage,
    evaluate,
    interval_score,
    mae,
    mase,
    mean_statistic,
    naive_scale,
    naive_scales,
    pinball,
    rmsse,
    scaled_quantile_loss,
    vn1_score,
    wql,
)

demand = st.floats(min_value=0.0, max_value=1e4, allow_nan=False, allow_infinity=False)


def test_naive_scale_starts_at_first_sale() -> None:
    # Leading zeros are ignored: differences of [2, 4, 1] are 2 and 3.
    assert naive_scale([0, 0, 2, 4, 1], 1) == pytest.approx(2.5)
    assert naive_scale([0, 0, 2, 4, 1], 2) == pytest.approx((4 + 9) / 2)


@pytest.mark.parametrize(
    ("history", "power", "expected"),
    [
        ([3.0, 3.0, 3.0], 1, 3.0),  # constant: falls back to mean |y|
        ([2.0, 2.0], 2, 4.0),  # constant: mean |y|^2
        ([5.0], 1, 5.0),  # single week: no differences
        ([0.0, 0.0], 1, 1.0),  # no sale at all
        ([], 2, 1.0),  # empty
        ([np.nan, 1.0, 3.0], 1, 2.0),  # NaN ignored
    ],
)
def test_naive_scale_fallbacks(history: list[float], power: int, expected: float) -> None:
    assert naive_scale(history, power) == pytest.approx(expected)


@settings(max_examples=50, deadline=None)
@given(
    st.lists(
        st.lists(st.sampled_from([0.0, 0.0, 1.0, 3.0, 7.5]), min_size=1, max_size=15), min_size=1, max_size=5
    ),
    st.sampled_from([1.0, 2.0]),
)
def test_naive_scales_matches_the_single_series_definition(series: list[list[float]], power: float) -> None:
    end = pd.Timestamp("2024-01-29")
    frames = []
    for i, values in enumerate(series):
        periods = end - pd.to_timedelta(7 * np.arange(len(values))[::-1], unit="D")
        frames.append(pd.DataFrame({"series_id": f"s{i}", "period": periods, "y": values}))
    panel = pd.concat(frames, ignore_index=True).sample(frac=1.0, random_state=0)
    scales = naive_scales(panel, power=power)
    for i, values in enumerate(series):
        assert scales[f"s{i}"] == pytest.approx(naive_scale(values, power))


def test_point_metrics_on_known_values() -> None:
    y = np.array([1.0, 2.0, 3.0, 4.0])
    yhat = np.array([2.0, 2.0, 1.0, 4.0])  # errors +1, 0, -2, 0
    assert float(mae(y, yhat)) == pytest.approx(0.75)
    assert float(bias(y, yhat)) == pytest.approx(-0.25)
    assert float(mase(y, yhat, 0.5)) == pytest.approx(1.5)
    assert float(rmsse(y, yhat, 2.0)) == pytest.approx(np.sqrt(5 / 4 / 2))
    assert float(vn1_score(y, yhat)) == pytest.approx((3 + 1) / 10)


def test_point_metrics_reduce_rows_and_ignore_nan() -> None:
    y = np.array([[1.0, np.nan, 3.0], [np.nan, np.nan, np.nan]])
    yhat = np.array([[2.0, 5.0, 3.0], [1.0, 1.0, 1.0]])
    result = mae(y, yhat)
    assert result.shape == (2,)
    assert result[0] == pytest.approx(0.5)
    assert np.isnan(result[1])
    assert np.isnan(float(mae([], [])))


def test_scaled_and_ratio_metrics_are_nan_when_undefined() -> None:
    assert np.isnan(float(vn1_score([0.0, 0.0], [1.0, 1.0])))
    assert np.isnan(float(mase([1.0], [1.0], 0.0)))
    assert np.isnan(float(wql([0.0], [[1.0]], [0.5])))


def test_pinball_known_values_and_median_is_half_mae() -> None:
    y = np.array([10.0, 0.0])
    qpred = np.array([[8.0, 12.0], [1.0, 1.0]])  # quantiles 0.1 and 0.9 for two steps
    loss = pinball(y, qpred, [0.1, 0.9])
    # q=0.1: under by 2 -> 0.2, over by 1 -> 0.9; q=0.9: over by 2 -> 0.2, over by 1 -> 0.1
    np.testing.assert_allclose(loss, [(0.2 + 0.9) / 2, (0.2 + 0.1) / 2])
    rng = np.random.default_rng(1)
    actual, forecast = rng.poisson(3, 20).astype(float), rng.uniform(0, 6, 20)
    assert float(pinball(actual, forecast[:, None], [0.5])[0]) == pytest.approx(
        0.5 * float(mae(actual, forecast))
    )


def test_quantile_losses() -> None:
    y = np.array([4.0, 0.0, 2.0])
    qpred = np.stack([y - 1.0, y + 1.0], axis=-1)
    quantiles = [0.25, 0.75]
    # every step is off by one on the "cheap" side: 0.25 per step for both levels
    np.testing.assert_allclose(pinball(y, qpred, quantiles), [0.25, 0.25])
    assert float(scaled_quantile_loss(y, qpred, quantiles, 0.5)) == pytest.approx(0.5)
    assert float(wql(y, qpred, quantiles)) == pytest.approx(2 * 0.75 / 6)
    assert float(wql(y, np.stack([y, y], axis=-1), quantiles)) == 0.0
    with pytest.raises(ValueError, match="one entry per quantile"):
        pinball(y, qpred, [0.5])


def test_coverage_and_interval_score() -> None:
    y = np.array([1.0, 5.0, 10.0, 3.0])
    lower, upper = np.full(4, 2.0), np.full(4, 5.0)
    assert float(coverage(y, lower, upper)) == pytest.approx(0.5)  # 5 is inside: bounds are closed
    alpha = 0.2
    expected = 3.0 + (2 / alpha) * (1.0 + 5.0) / 4
    assert float(interval_score(y, lower, upper, alpha)) == pytest.approx(expected)
    with pytest.raises(ValueError, match="alpha"):
        interval_score(y, lower, upper, 1.0)


@settings(max_examples=80, deadline=None)
@given(
    hnp.arrays(np.float64, st.integers(1, 12), elements=demand),
    hnp.arrays(np.float64, 12, elements=demand),
    st.floats(min_value=1e-3, max_value=1e3),
)
def test_losses_are_non_negative_and_zero_for_perfect_forecasts(
    y: np.ndarray, noise: np.ndarray, scale: float
) -> None:
    yhat = y + noise[: y.size] - noise[: y.size].mean()
    for value in (mae(y, yhat), mase(y, yhat, scale), rmsse(y, yhat, scale)):
        assert float(value) >= 0.0
    assert float(mase(y, y, scale)) == 0.0
    assert float(rmsse(y, y, scale)) == 0.0
    qpred = np.stack([yhat, y], axis=-1)
    assert (pinball(y, qpred, [0.3, 0.7]) >= 0).all()
    assert float(pinball(y, qpred, [0.3, 0.7])[1]) == 0.0
    assert float(interval_score(y, np.minimum(y, yhat), np.maximum(y, yhat), 0.1)) >= 0.0


def test_bootstrap_ci_brackets_the_mean_and_is_seeded() -> None:
    values = np.random.default_rng(0).normal(10, 2, 400)
    totals = np.column_stack([values, np.ones_like(values)])
    estimate, low, high = bootstrap_ci(totals, mean_statistic, n_boot=300, seed=3)
    assert estimate == pytest.approx(values.mean())
    assert low < estimate < high
    assert high - low == pytest.approx(2 * 1.96 * 2 / np.sqrt(400), rel=0.3)
    assert bootstrap_ci(totals, mean_statistic, n_boot=300, seed=3) == (estimate, low, high)


def test_bootstrap_ci_edge_cases() -> None:
    assert all(np.isnan(v) for v in bootstrap_ci(np.empty((0, 2)), mean_statistic))
    constant = np.column_stack([np.full(10, 4.0), np.ones(10)])
    assert bootstrap_ci(constant, mean_statistic) == (4.0, 4.0, 4.0)
    with pytest.raises(ValueError, match="n_boot"):
        bootstrap_ci(constant, mean_statistic, n_boot=0)


def backtest_rows() -> pd.DataFrame:
    """Two origins for series a, one for b, horizon 2, with quantile columns."""
    return pd.DataFrame(
        {
            "origin": pd.to_datetime(["2024-01-01"] * 4 + ["2024-01-08"] * 2),
            "series_id": ["a", "a", "b", "b", "a", "a"],
            "step": [1, 2, 1, 2, 1, 2],
            "y": [2.0, 4.0, 0.0, 1.0, 3.0, 3.0],
            "mean": [3.0, 3.0, 1.0, 1.0, 3.0, 2.0],
            "scale_mase": [2.0, 2.0, 0.5, 0.5, 1.0, 1.0],
            "scale_rmsse": [4.0, 4.0, 1.0, 1.0, 1.0, 1.0],
            "q0.1": [1.0, 1.0, 0.0, 0.0, 2.0, 1.0],
            "q0.9": [5.0, 5.0, 2.0, 2.0, 4.0, 3.0],
        }
    )


def test_evaluate_averages_origins_per_series() -> None:
    rows = backtest_rows()
    result = evaluate(rows, quantiles=[0.1, 0.9], n_boot=50)
    per_series = result.per_series.set_index("series_id")
    # series a: origin 1 MAE 1 (MASE 0.5), origin 2 MAE 0.5 (MASE 0.5)
    assert per_series.loc["a", "mae"] == pytest.approx(0.75)
    assert per_series.loc["a", "mase"] == pytest.approx(0.5)
    assert per_series.loc["b", "mase"] == pytest.approx(0.5 / 0.5)
    assert per_series.loc["a", "rmsse"] == pytest.approx((np.sqrt(1 / 4) + np.sqrt(0.5)) / 2)
    assert per_series.loc["a", "coverage_80"] == pytest.approx(1.0)
    one = rows.iloc[:2]
    expected_sql = float(scaled_quantile_loss(one["y"], one[["q0.1", "q0.9"]].to_numpy(), [0.1, 0.9], 2.0))
    origin_two = rows.iloc[4:]
    expected_sql_two = float(
        scaled_quantile_loss(origin_two["y"], origin_two[["q0.1", "q0.9"]].to_numpy(), [0.1, 0.9], 1.0)
    )
    assert per_series.loc["a", "sql"] == pytest.approx((expected_sql + expected_sql_two) / 2)


def test_evaluate_summary_pools_ratio_metrics_and_averages_the_rest() -> None:
    rows = backtest_rows()
    result = evaluate(rows, quantiles=[0.1, 0.9], n_boot=50)
    summary = result.summary.set_index("metric")
    error = rows["mean"] - rows["y"]
    assert summary.loc["vn1", "value"] == pytest.approx(
        (error.abs().sum() + abs(error.sum())) / rows["y"].sum()
    )
    assert summary.loc["mase", "value"] == pytest.approx(result.per_series["mase"].mean())
    assert set(summary.index) >= {"mae", "bias", "mase", "rmsse", "vn1", "sql", "wql", "coverage_80"}
    assert (summary["ci_low"] <= summary["value"] + 1e-12).all()
    assert (summary["value"] <= summary["ci_high"] + 1e-12).all()


def test_evaluate_without_origins_and_with_missing_actuals() -> None:
    rows = backtest_rows().drop(columns=["origin"]).iloc[2:4].copy()
    rows.loc[rows.index[0], "y"] = np.nan
    result = evaluate(rows)
    assert result.per_series["mae"].tolist() == [0.0]
    assert "wql" not in result.summary["metric"].tolist()
