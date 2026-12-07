from typing import Self

import numpy as np
import pandas as pd
import pytest

from almanac.engine.backtest import BACKTEST_COLUMNS, rolling_origins, run_backtest
from almanac.engine.metrics import naive_scales
from almanac.engine.models.baselines import Naive

START = pd.Timestamp("2024-01-01")


def ramp_panel() -> pd.DataFrame:
    """Series a: y = week index over 20 weeks; series b starts at week 13 with y = 2 * index."""
    periods = START + pd.to_timedelta(7 * np.arange(20), unit="D")
    a = pd.DataFrame({"series_id": "a", "period": periods, "y": np.arange(20, dtype=float)})
    b = pd.DataFrame({"series_id": "b", "period": periods[13:], "y": 2.0 * np.arange(13, 20)})
    return pd.concat([a, b], ignore_index=True)


class Spy(Naive):
    """Naive forecaster that records the training data it sees."""

    name = "spy"

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[pd.Timestamp, set[str], int]] = []

    def fit(self, train: pd.DataFrame) -> Self:
        self.seen.append((train["period"].max(), set(train["series_id"]), len(train)))
        return super().fit(train)


def test_rolling_origins_step_back_from_the_last_full_horizon() -> None:
    last = pd.Timestamp("2024-12-30")
    origins = rolling_origins(last, horizon=13, windows=3, step=4)
    weeks = pd.Timedelta(weeks=1)
    assert origins == [last - 21 * weeks, last - 17 * weeks, last - 13 * weeks]
    with pytest.raises(ValueError, match="positive"):
        rolling_origins(last, horizon=0, windows=1, step=1)


def test_run_backtest_never_trains_past_the_origin_and_fits_once_per_origin() -> None:
    panel = ramp_panel()
    origins = rolling_origins(panel["period"].max(), horizon=3, windows=3, step=2)
    spy = Spy()
    result = run_backtest(panel, [spy, Naive()], origins=origins, horizon=3)
    assert [seen[0] for seen in spy.seen] == origins
    for origin, series, rows in spy.seen:
        expected = panel.loc[panel["period"] <= origin]
        assert rows == len(expected)
        assert series == set(expected["series_id"])
    assert list(result.columns) == list(BACKTEST_COLUMNS)
    assert len(result) == 2 * (3 + 6 + 6)  # b starts after the first origin (week 12)


def test_run_backtest_skips_series_that_start_after_an_origin() -> None:
    panel = ramp_panel()
    origin = START + pd.Timedelta(weeks=12)  # b starts at week 13
    result = run_backtest(panel, [Naive()], origins=[origin], horizon=3)
    assert set(result["series_id"]) == {"a"}


def test_run_backtest_aligns_forecasts_with_actuals_and_training_scales() -> None:
    panel = ramp_panel()
    origin = START + pd.Timedelta(weeks=15)
    result = run_backtest(panel, [Naive()], origins=[origin], horizon=3)
    a = result.loc[result["series_id"] == "a"]
    assert a["mean"].tolist() == [15.0] * 3
    assert a["y"].tolist() == [16.0, 17.0, 18.0]
    assert a["period"].tolist() == [origin + pd.Timedelta(weeks=k) for k in (1, 2, 3)]
    train = panel.loc[panel["period"] <= origin]
    b = result.loc[result["series_id"] == "b"].iloc[0]
    assert b["scale_mase"] == pytest.approx(naive_scales(train, power=1.0)["b"])
    assert b["scale_rmsse"] == pytest.approx(naive_scales(train, power=2.0)["b"])
    assert (result["origin"] == origin).all()
    assert (result["model"] == "naive").all()


def test_run_backtest_validates_its_inputs() -> None:
    panel = ramp_panel()
    late = panel["period"].max() - pd.Timedelta(weeks=2)
    with pytest.raises(ValueError, match="full horizon"):
        run_backtest(panel, [Naive()], origins=[late], horizon=3)
    with pytest.raises(ValueError, match="unique"):
        run_backtest(panel, [Naive(), Naive()], origins=[START], horizon=3)
    too_early = START - pd.Timedelta(weeks=1)
    empty = run_backtest(panel, [Naive()], origins=[too_early], horizon=3)
    assert empty.empty
    assert list(empty.columns) == list(BACKTEST_COLUMNS)
