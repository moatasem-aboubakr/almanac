import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from almanac.engine.classify import ADI_THRESHOLD, CV2_THRESHOLD, classify


def panel_from(series: dict[str, list[float]]) -> pd.DataFrame:
    """Panel ending on the same Monday for every series, as a regular panel does."""
    end = pd.Timestamp("2024-06-03")
    frames = [
        pd.DataFrame(
            {
                "series_id": name,
                "period": end - pd.to_timedelta(7 * np.arange(len(values))[::-1], unit="D"),
                "y": np.asarray(values, dtype=float),
            }
        )
        for name, values in series.items()
    ]
    return pd.concat(frames, ignore_index=True)


def test_classify_assigns_each_syntetos_boylan_quadrant() -> None:
    panel = panel_from(
        {
            "smooth": [10, 11, 9, 10, 12, 10, 9, 11, 10, 10],
            "erratic": [1, 20, 2, 30, 1, 25, 3, 1, 40, 2],
            "intermittent": [5, 0, 5, 0, 6, 0, 5, 0, 5, 0],
            "lumpy": [1, 0, 0, 30, 0, 0, 2, 0, 0, 50],
            "short": [3, 0, 4],
            "one_sale": [7, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        }
    )
    result = classify(panel, min_history=8).set_index("series_id")
    assert result["demand_class"].to_dict() == {
        "erratic": "erratic",
        "intermittent": "intermittent",
        "lumpy": "lumpy",
        "one_sale": "short",
        "short": "short",
        "smooth": "smooth",
    }
    assert result.index.is_monotonic_increasing


def test_classify_counts_history_from_first_sale_and_uses_sample_cv2() -> None:
    panel = panel_from({"a": [0, 0, 1, 0, 3, 0]})
    row = classify(panel, min_history=1).iloc[0]
    assert row["history_weeks"] == 4
    assert row["nonzero_weeks"] == 2
    assert row["adi"] == pytest.approx(2.0)
    # sizes 1 and 3: mean 2, sample variance 2, so CV² = 2 / 4
    assert row["cv2"] == pytest.approx(0.5)


def test_classify_thresholds_are_inclusive_on_the_high_side() -> None:
    # 25 sales in 33 weeks gives ADI = 1.32 exactly; equal sizes give CV² = 0.
    values = [4.0] * 25 + [0.0] * 8
    row = classify(panel_from({"a": values}), min_history=8).iloc[0]
    assert row["adi"] == ADI_THRESHOLD
    assert row["demand_class"] == "intermittent"


def test_classify_handles_series_without_any_sale() -> None:
    row = classify(panel_from({"a": [0.0, 0.0, 0.0]}), min_history=1).iloc[0]
    assert row["demand_class"] == "short"
    assert row["history_weeks"] == 0
    assert np.isnan(row["adi"])
    assert np.isnan(row["cv2"])


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.lists(st.sampled_from([0.0, 0.0, 1.0, 2.0, 5.0, 13.0]), min_size=1, max_size=40),
        min_size=1,
        max_size=6,
    ),
    st.integers(min_value=1, max_value=20),
)
def test_classify_matches_the_definition(series: list[list[float]], min_history: int) -> None:
    panel = panel_from({f"s{i}": values for i, values in enumerate(series)})
    result = classify(panel, min_history=min_history)
    assert len(result) == len(series)
    for (_, row), values in zip(result.iterrows(), series, strict=True):
        y = np.asarray(values)
        sold = np.flatnonzero(y > 0)
        history = len(y) - sold[0] if sold.size else 0
        sizes = y[y > 0]
        assert row["history_weeks"] == history
        assert row["nonzero_weeks"] == sizes.size
        if history < min_history or sizes.size < 2:
            assert row["demand_class"] == "short"
            continue
        adi = history / sizes.size
        cv2 = (sizes.std(ddof=1) / sizes.mean()) ** 2
        assert row["adi"] == pytest.approx(adi)
        assert row["cv2"] == pytest.approx(cv2)
        expected = {
            (False, False): "smooth",
            (False, True): "erratic",
            (True, False): "intermittent",
            (True, True): "lumpy",
        }[(row["adi"] >= ADI_THRESHOLD, row["cv2"] >= CV2_THRESHOLD)]
        assert row["demand_class"] == expected
