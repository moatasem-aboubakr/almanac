import numpy as np
import pandas as pd
import pytest

from almanac.engine.calendar import daily_to_weekly, regularize, validate_panel, week_start


def test_week_start_maps_every_weekday_to_monday() -> None:
    days = pd.Series(pd.date_range("2024-01-01 13:45", periods=14, freq="D"))
    starts = week_start(days)
    assert (starts.dt.weekday == 0).all()
    assert (starts == starts.dt.normalize()).all()
    assert starts.iloc[0] == pd.Timestamp("2024-01-01")
    assert starts.iloc[7] == pd.Timestamp("2024-01-08")


def test_daily_to_weekly_drops_partial_weeks_and_computes_price() -> None:
    # Data covers Wednesday 2024-01-03 to Wednesday 2024-01-24: weeks of 01-08 and 01-15 are complete.
    daily = pd.DataFrame(
        {
            "series_id": ["a"] * 4,
            "date": pd.to_datetime(["2024-01-03", "2024-01-09", "2024-01-10", "2024-01-24"]),
            "quantity": [5.0, 2.0, 3.0, 7.0],
            "revenue": [50.0, 20.0, 36.0, 70.0],
        }
    )
    weekly, dropped = daily_to_weekly(
        daily, data_start=pd.Timestamp("2024-01-03"), data_end=pd.Timestamp("2024-01-24")
    )
    assert dropped == 2
    assert weekly["period"].tolist() == [pd.Timestamp("2024-01-08")]
    assert weekly["y"].tolist() == [5.0]
    assert weekly["price"].iloc[0] == pytest.approx(56.0 / 5.0)


def test_daily_to_weekly_keeps_week_ending_exactly_on_data_end() -> None:
    daily = pd.DataFrame({"series_id": ["a"], "date": pd.to_datetime(["2024-01-14"]), "quantity": [1.0]})
    weekly, dropped = daily_to_weekly(
        daily, data_start=pd.Timestamp("2024-01-08"), data_end=pd.Timestamp("2024-01-14")
    )
    assert dropped == 0
    assert weekly["period"].tolist() == [pd.Timestamp("2024-01-08")]
    assert "price" not in weekly.columns


def test_daily_to_weekly_rejects_data_shorter_than_a_week() -> None:
    daily = pd.DataFrame({"series_id": ["a"], "date": pd.to_datetime(["2024-01-10"]), "quantity": [1.0]})
    with pytest.raises(ValueError, match="complete week"):
        daily_to_weekly(daily, data_start=pd.Timestamp("2024-01-09"), data_end=pd.Timestamp("2024-01-12"))


def test_regularize_fills_gaps_from_first_sale_to_end() -> None:
    rows = pd.DataFrame(
        {
            "series_id": ["a", "a", "b", "c"],
            "period": pd.to_datetime(["2024-01-08", "2024-01-29", "2024-01-22", "2024-01-15"]),
            "y": [3.0, 1.0, 2.0, 0.0],
        }
    )
    panel = regularize(rows, end=pd.Timestamp("2024-01-29"))
    validate_panel(panel)
    assert panel.groupby("series_id").size().to_dict() == {"a": 4, "b": 2}
    a = panel[panel["series_id"] == "a"]
    np.testing.assert_array_equal(a["y"].to_numpy(), [3.0, 0.0, 0.0, 1.0])
    assert panel["in_stock"].all()


def test_regularize_rejects_non_monday_end() -> None:
    rows = pd.DataFrame({"series_id": ["a"], "period": pd.to_datetime(["2024-01-08"]), "y": [1.0]})
    with pytest.raises(ValueError, match="Monday"):
        regularize(rows, end=pd.Timestamp("2024-01-10"))


def test_validate_panel_detects_irregular_series() -> None:
    panel = pd.DataFrame(
        {
            "series_id": ["a", "a", "b"],
            "period": pd.to_datetime(["2024-01-01", "2024-01-15", "2024-01-15"]),
            "y": [1.0, 2.0, 3.0],
        }
    )
    with pytest.raises(ValueError, match="not regular"):
        validate_panel(panel)


def test_validate_panel_rejects_negative_demand() -> None:
    panel = pd.DataFrame({"series_id": ["a"], "period": pd.to_datetime(["2024-01-01"]), "y": [-1.0]})
    with pytest.raises(ValueError, match="non-negative"):
        validate_panel(panel)
