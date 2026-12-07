import numpy as np
import pandas as pd
import pytest

from almanac.engine.seasonality import (
    deseasonalize,
    pooled_seasonal_factors,
    seasonal_multipliers,
    week_of_year,
)

START = pd.Timestamp("2021-01-04")  # ISO week 1 of 2021


def seasonal_panel(years: int = 3, peak_week: int = 50, peak: float = 3.0) -> pd.DataFrame:
    """Two series with a flat level and a shared peak in one ISO week of every year."""
    periods = pd.date_range(START, periods=52 * years, freq="W-MON")
    factor = np.where(week_of_year(periods) == peak_week, peak, 1.0)
    frames = [
        pd.DataFrame({"series_id": name, "period": periods, "y": level * factor, "in_stock": True})
        for name, level in (("a", 10.0), ("b", 2.0))
    ]
    return pd.concat(frames, ignore_index=True)


def test_week_of_year_is_the_iso_week() -> None:
    weeks = week_of_year(pd.DatetimeIndex(["2021-01-04", "2020-12-28", "2024-04-08"]))
    assert weeks.tolist() == [1, 53, 15]


def test_factors_recover_a_shared_peak_and_average_one() -> None:
    factors = pooled_seasonal_factors(seasonal_panel())
    assert factors.index.tolist() == list(range(1, 54))
    assert factors.loc[:52].mean() == pytest.approx(1.0)
    assert factors.loc[50] / factors.loc[10] == pytest.approx(3.0, rel=0.05)
    # A 3x week lifts the 52-week moving average around it by 2/52, so nearby quiet weeks read ~4% low.
    quiet = factors.drop([50, 53])
    assert quiet.max() / quiet.min() == pytest.approx(1.0, abs=0.05)
    assert factors.loc[53] == factors.loc[52]


def test_trend_is_not_mistaken_for_seasonality() -> None:
    panel = seasonal_panel(peak=1.0)
    panel["y"] = panel["y"] * (1.0 + 0.01 * panel.groupby("series_id").cumcount())
    factors = pooled_seasonal_factors(panel)
    assert factors.loc[:52].max() / factors.loc[:52].min() < 1.1


def test_out_of_stock_weeks_are_left_out() -> None:
    panel = seasonal_panel(peak=1.0)
    stockout = panel["period"].dt.isocalendar().week.to_numpy() == 20
    panel.loc[stockout, "y"] = 0.0
    panel.loc[stockout, "in_stock"] = False
    assert pooled_seasonal_factors(panel).loc[20] == pytest.approx(1.0, abs=0.02)
    assert pooled_seasonal_factors(panel.drop(columns="in_stock")).loc[20] == 0.1  # the floor


def test_deseasonalize_and_multipliers_round_trip() -> None:
    panel = seasonal_panel()
    factors = pooled_seasonal_factors(panel)
    flat = deseasonalize(panel, factors)
    assert flat.groupby("series_id")["y"].std().max() < 0.1 * flat["y"].mean()
    last = pd.Timestamp("2023-12-04")  # ISO week 49: the next week is the peak
    multipliers = seasonal_multipliers(last, 3, factors)
    assert multipliers.tolist() == pytest.approx(factors.loc[[50, 51, 52]].tolist())
    with pytest.raises(ValueError, match="horizon"):
        seasonal_multipliers(last, 0, factors)


def test_factors_are_validated() -> None:
    panel = seasonal_panel()
    factors = pooled_seasonal_factors(panel)
    with pytest.raises(ValueError, match="positive"):
        deseasonalize(panel, factors.where(factors.index != 3, 0.0))
    with pytest.raises(ValueError, match="cover"):
        deseasonalize(panel, factors.drop(50))
    with pytest.raises(ValueError, match="window"):
        pooled_seasonal_factors(panel, window=1)
