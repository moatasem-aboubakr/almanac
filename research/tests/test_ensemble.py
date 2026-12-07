"""Tests of the research-only ``Ensemble`` forecaster (research/lib/ensemble.py).

Run from the repo root: ``PYTHONPATH=backend/src:. pytest research/tests``."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from almanac.engine.models.baselines import MovingAverage, Naive
from research.lib.ensemble import Ensemble

END = pd.Timestamp("2024-06-03")


def test_ensemble_combines_members() -> None:
    values = [2.0, 4.0, 6.0, 8.0]
    panel = pd.DataFrame(
        {
            "series_id": "a",
            "period": END - pd.to_timedelta(7 * np.arange(len(values))[::-1], unit="D"),
            "y": values,
        }
    )
    ensemble = Ensemble([(Naive(), 1.0), (MovingAverage(4), 1.0)])
    assert ensemble.name == "1*naive+1*ma4"
    predicted = ensemble.fit(panel).predict(2)
    assert list(predicted.columns) == ["series_id", "step", "mean"]
    assert predicted["mean"].tolist() == [6.5, 6.5]
    with pytest.raises(ValueError, match="positive"):
        Ensemble([(Naive(), 0.0)])
    with pytest.raises(RuntimeError, match="fit must be called"):
        Ensemble([(Naive(), 1.0)]).predict(1)
