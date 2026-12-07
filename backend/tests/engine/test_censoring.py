import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from almanac.engine.censoring import impute_censored


def panel(series: dict[str, tuple[list[float], list[bool]]]) -> pd.DataFrame:
    frames = [
        pd.DataFrame(
            {
                "series_id": name,
                "period": pd.date_range("2024-01-01", periods=len(y), freq="W-MON"),
                "y": np.asarray(y, dtype="float64"),
                "in_stock": in_stock,
            }
        )
        for name, (y, in_stock) in series.items()
    ]
    return pd.concat(frames, ignore_index=True)


def test_censored_week_takes_the_mean_of_nearby_in_stock_weeks() -> None:
    data = panel({"a": ([4.0, 6.0, 1.0, 8.0, 2.0], [True, True, False, True, True])})
    result = impute_censored(data, half_width=1)
    # Week 3 sold 1 while out of stock; its neighbours (6 and 8) average 7.
    assert result["y"].tolist() == [4.0, 6.0, 7.0, 8.0, 2.0]
    assert result["in_stock"].tolist() == data["in_stock"].tolist()
    wide = impute_censored(data, half_width=2)
    assert wide["y"].iloc[2] == pytest.approx((4.0 + 6.0 + 8.0 + 2.0) / 4)


def test_sales_above_the_estimate_are_kept() -> None:
    data = panel({"a": ([1.0, 9.0, 1.0], [True, False, True])})
    assert impute_censored(data, half_width=1)["y"].tolist() == [1.0, 9.0, 1.0]


def test_other_censored_weeks_and_other_series_do_not_count() -> None:
    data = panel(
        {
            "a": ([3.0, 0.0, 0.0, 5.0], [True, False, False, True]),
            "b": ([100.0, 100.0, 100.0, 100.0], [True, True, True, True]),
        }
    )
    result = impute_censored(data, half_width=1).set_index(["series_id", "period"])["y"]
    assert result.loc["a"].tolist() == [3.0, 3.0, 5.0, 5.0]
    assert result.loc["b"].tolist() == [100.0] * 4


def test_censored_week_without_in_stock_neighbours_keeps_its_sales() -> None:
    data = panel({"a": ([2.0, 0.0, 1.0, 0.0, 6.0], [True, False, False, False, True])})
    # The middle week sees only censored weeks within one week on each side.
    assert impute_censored(data, half_width=1)["y"].tolist() == [2.0, 2.0, 1.0, 6.0, 6.0]


def test_the_span_ends_at_the_last_row_so_a_cut_panel_sees_no_later_week() -> None:
    full = panel({"a": ([2.0, 2.0, 0.0, 50.0], [True, True, False, True])})
    cut = full.iloc[:3]
    assert impute_censored(cut, half_width=2)["y"].tolist() == [2.0, 2.0, 2.0]
    assert impute_censored(full, half_width=2)["y"].iloc[2] == pytest.approx(54.0 / 3)


def test_panels_without_censoring_are_returned_unchanged_and_sorted() -> None:
    data = panel({"b": ([1.0, 2.0], [True, True]), "a": ([3.0, 4.0], [True, True])})
    shuffled = data.iloc[[3, 0, 2, 1]]
    result = impute_censored(shuffled)
    expected = data.sort_values(["series_id", "period"], ignore_index=True)
    pd.testing.assert_frame_equal(result, expected)
    no_flags = impute_censored(shuffled.drop(columns="in_stock"))
    pd.testing.assert_frame_equal(no_flags, expected.drop(columns="in_stock"))


def test_unsorted_input_is_imputed_per_series_in_time_order() -> None:
    data = panel({"a": ([4.0, 0.0, 8.0], [True, False, True]), "b": ([1.0, 1.0, 1.0], [True] * 3)})
    result = impute_censored(data.iloc[::-1], half_width=1)
    assert result["series_id"].tolist() == ["a"] * 3 + ["b"] * 3
    assert result["y"].tolist() == [4.0, 6.0, 8.0, 1.0, 1.0, 1.0]


def test_half_width_must_be_positive() -> None:
    with pytest.raises(ValueError, match="half_width"):
        impute_censored(panel({"a": ([1.0], [True])}), half_width=0)


@settings(max_examples=60, deadline=None)
@given(
    st.lists(st.tuples(st.floats(0.0, 50.0, allow_nan=False), st.booleans()), min_size=1, max_size=30),
    st.integers(1, 8),
)
def test_imputation_never_lowers_sales_and_only_touches_censored_weeks(
    weeks: list[tuple[float, bool]], half_width: int
) -> None:
    y = [value for value, _ in weeks]
    in_stock = [flag for _, flag in weeks]
    data = panel({"a": (y, in_stock)})
    result = impute_censored(data, half_width=half_width)
    assert (result["y"].to_numpy() >= data["y"].to_numpy()).all()
    flags = np.asarray(in_stock)
    assert (result["y"].to_numpy()[flags] == data["y"].to_numpy()[flags]).all()
    observed = data["y"].to_numpy()[flags]
    if observed.size:
        assert result["y"].max() <= max(data["y"].max(), observed.max())
