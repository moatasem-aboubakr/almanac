import dataclasses

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from almanac.engine.inventory import RECOMMENDATION_COLUMNS, recommend, replay, round_order
from almanac.engine.types import StockPosition

HORIZON = 6


def one(paths: np.ndarray, position: StockPosition, **kwargs: int) -> pd.Series:
    """Recommendation for a single SKU whose paths are (n_paths, horizon)."""
    result = recommend(paths[None].astype(np.float32), pd.Index([position.series_id]), [position], **kwargs)
    assert list(result.columns) == list(RECOMMENDATION_COLUMNS)
    return result.iloc[0]


def flat(weekly: float, n_paths: int = 5) -> np.ndarray:
    return np.full((n_paths, HORIZON), weekly)


def test_backorder_orders_up_to_lead_time_plus_review_demand() -> None:
    position = StockPosition(
        "a", on_hand=4.0, lead_time=2, review_period=1, on_order=((1, 2.0),), lost_sales=False
    )
    row = one(flat(3.0), position)
    assert row["order_qty"] == 3.0  # S = 9, inventory position 6
    assert row["inventory_position"] == 6.0
    assert row["cover_demand_mean"] == 3.0
    assert row["projected_on_hand_at_arrival"] == 0.0  # 4 + 2 - 6
    assert row["stockout_probability"] == 0.0
    assert row["expected_fill_rate"] == 1.0
    assert row["method"] == "quantile"
    assert one(flat(3.0), dataclasses.replace(position, pack_size=5.0))["order_qty"] == 5.0
    assert one(flat(3.0), dataclasses.replace(position, pack_size=5.0, moq=12.0))["order_qty"] == 15.0


def test_lost_sales_only_covers_the_window_after_arrival() -> None:
    # Week 1 sells 3 of 4, week 2 finds 1 unit and loses 2; the order then only has to cover week 3.
    position = StockPosition("a", on_hand=4.0, lead_time=2, review_period=1)
    row = one(flat(3.0), position)
    assert row["order_qty"] == 3.0
    assert row["projected_on_hand_at_arrival"] == 0.0
    assert row["expected_end_inventory"] == 0.0
    backorder = one(flat(3.0), dataclasses.replace(position, lost_sales=False))
    assert backorder["order_qty"] == 5.0  # also refills the 2-unit backlog


def test_lost_sales_counts_arrivals_inside_the_cover_window() -> None:
    position = StockPosition("a", on_hand=2.0, lead_time=1, review_period=3, on_order=((3, 4.0), (6, 50.0)))
    row = one(flat(2.0), position)
    # Week 1 uses the 2 on hand; weeks 2-4 need 6, the arrival in week 3 brings 4.
    assert row["order_qty"] == 2.0
    assert row["inventory_position"] == 56.0
    assert row["stockout_probability"] == 0.0


def test_lost_sales_arrival_late_in_the_window_cannot_serve_earlier_weeks() -> None:
    # Weeks 2-4 need 6 and 4 units arrive in week 4: weeks 2 and 3 must come from the order.
    position = StockPosition("a", on_hand=2.0, lead_time=1, review_period=3, on_order=((4, 4.0),))
    row = one(flat(2.0), position)
    assert row["order_qty"] == 4.0
    assert row["stockout_probability"] == 0.0


def test_exactly_sufficient_fractional_stock_is_not_a_stockout() -> None:
    # 2.3 on hand plus 0.7 arriving covers the 3 units exactly, up to float rounding in the simulation.
    position = StockPosition("a", on_hand=2.3, lead_time=0, review_period=3, on_order=((2, 0.7),))
    row = one(flat(1.0), position)
    assert row["order_qty"] == 0.0
    assert row["stockout_probability"] == 0.0


def test_outcome_columns_reflect_the_paths() -> None:
    paths = np.zeros((4, HORIZON))
    paths[:, 1] = [0.0, 2.0, 4.0, 10.0]  # cover window is week 2 only
    position = StockPosition("a", on_hand=0.0, lead_time=1, review_period=1, service_level=0.75)
    row = one(paths, position)
    assert row["order_qty"] == 4.0
    assert row["cover_demand_target"] == 4.0
    assert row["stockout_probability"] == 0.25
    assert row["expected_fill_rate"] == pytest.approx(1 - 6 / 16)
    assert row["expected_end_inventory"] == pytest.approx((4 + 2 + 0 + 0) / 4)


def test_cost_method_trades_holding_against_shortage() -> None:
    paths = np.zeros((10, HORIZON))
    paths[:, 1] = np.arange(10.0)
    base = StockPosition("a", on_hand=0.0, lead_time=1, review_period=1, holding_cost=1.0, shortage_cost=1.0)
    cheap_shortage = one(paths, base)
    dear_shortage = one(paths, dataclasses.replace(base, shortage_cost=50.0))
    assert cheap_shortage["method"] == "cost"
    assert cheap_shortage["target_quantile"] == 0.5
    assert cheap_shortage["order_qty"] in {4.0, 5.0}  # the median of 0..9 minimises the newsvendor cost
    assert dear_shortage["order_qty"] == 9.0
    covered = one(paths, dataclasses.replace(base, on_hand=20.0, shortage_cost=50.0))
    assert covered["order_qty"] == 0.0


def test_recommend_validates_inputs() -> None:
    position = StockPosition("a", on_hand=0.0, lead_time=5, review_period=2)
    with pytest.raises(ValueError, match="exceeds"):
        one(flat(1.0), position)
    with pytest.raises(ValueError, match="no sample paths"):
        recommend(flat(1.0)[None], pd.Index(["b"]), [StockPosition("a", on_hand=0.0, lead_time=1)])
    with pytest.raises(ValueError, match="match series_index"):
        recommend(flat(1.0), pd.Index(["a"]), [])


@settings(max_examples=60, deadline=None)
@given(
    st.floats(min_value=0.0, max_value=1e6, allow_nan=False),
    st.sampled_from([0.5, 1.0, 6.0, 12.0]),
    st.sampled_from([0.0, 1.0, 10.0, 25.0]),
)
def test_round_order_rules(quantity: float, pack: float, moq: float) -> None:
    rounded = float(round_order(quantity, pack_size=pack, moq=moq))
    if np.round(quantity / pack, 9) <= 0:
        assert rounded == 0.0
        return
    packs = rounded / pack
    assert packs == pytest.approx(round(packs))  # whole packs
    assert rounded >= quantity - 1e-9 * pack
    assert rounded >= moq - 1e-9
    assert rounded - pack < max(quantity, moq) + 1e-9 * pack  # smallest such quantity


positions = st.builds(
    StockPosition,
    series_id=st.just("a"),
    on_hand=st.floats(min_value=0, max_value=40),
    lead_time=st.integers(min_value=0, max_value=3),
    review_period=st.integers(min_value=1, max_value=3),
    on_order=st.lists(
        st.tuples(st.integers(min_value=1, max_value=8), st.floats(min_value=0, max_value=20)), max_size=2
    ).map(tuple),
    service_level=st.floats(min_value=0.5, max_value=0.99),
    lost_sales=st.booleans(),
    moq=st.sampled_from([0.0, 8.0]),
    pack_size=st.sampled_from([1.0, 0.5, 4.0]),
)
path_arrays = hnp.arrays(
    np.float64, (30, HORIZON), elements=st.integers(min_value=0, max_value=15).map(float)
)


@settings(max_examples=80, deadline=None)
@given(path_arrays, positions, st.floats(min_value=0.5, max_value=0.99))
def test_orders_are_non_negative_and_monotone_in_the_target(
    paths: np.ndarray, position: StockPosition, other_level: float
) -> None:
    low, high = sorted(
        [position, dataclasses.replace(position, service_level=other_level)], key=lambda p: p.target_quantile
    )
    low_row, high_row = one(paths, low), one(paths, high)
    assert low_row["order_qty"] >= 0.0
    assert low_row["order_qty"] <= high_row["order_qty"]
    for row in (low_row, high_row):
        assert 0.0 <= row["stockout_probability"] <= 1.0
        assert 0.0 <= row["expected_fill_rate"] <= 1.0 + 1e-12
        assert row["expected_end_inventory"] >= 0.0


@settings(max_examples=80, deadline=None)
@given(path_arrays, positions)
def test_lost_sales_orders_meet_the_service_level_on_the_paths(
    paths: np.ndarray, position: StockPosition
) -> None:
    lost_sales = dataclasses.replace(position, lost_sales=True)
    assert one(paths, lost_sales)["stockout_probability"] <= 1.0 - lost_sales.target_quantile + 1e-12


@settings(max_examples=80, deadline=None)
@given(path_arrays, positions, st.floats(min_value=1.0, max_value=4.0))
def test_orders_grow_with_the_demand_scale(paths: np.ndarray, position: StockPosition, factor: float) -> None:
    assert one(paths, position)["order_qty"] <= one(paths * factor, position)["order_qty"]


@settings(max_examples=60, deadline=None)
@given(path_arrays, positions, st.booleans())
def test_no_order_when_stock_covers_every_path(
    paths: np.ndarray, position: StockPosition, costs: bool
) -> None:
    weeks = position.lead_time + position.review_period
    covering = dataclasses.replace(position, on_hand=float(paths[:, :weeks].sum(axis=1).max()), on_order=())
    if costs:
        covering = dataclasses.replace(covering, holding_cost=1.0, shortage_cost=9.0)
    row = one(paths, covering)
    assert row["order_qty"] == 0.0
    assert row["stockout_probability"] == 0.0


@settings(max_examples=80, deadline=None)
@given(path_arrays, positions)
def test_ordering_never_raises_the_stockout_risk(paths: np.ndarray, position: StockPosition) -> None:
    row = one(paths, position)
    assert 0.0 <= row["stockout_probability"] <= row["stockout_probability_without_order"] <= 1.0
    assert 0.0 <= row["stockout_probability_before_arrival"] <= 1.0


def test_risk_without_an_order_ranks_urgency() -> None:
    empty = StockPosition("empty", on_hand=0.0, lead_time=1, review_period=1, service_level=0.9)
    stocked = StockPosition("stocked", on_hand=8.0, lead_time=1, review_period=1, service_level=0.9)
    empty_row, stocked_row = one(flat(3.0), empty), one(flat(3.0), stocked)
    # Both orders are sized to the target, so the risk with the order is the same (zero on flat paths);
    # without an order, the empty SKU runs out for certain and the stocked one does not.
    assert empty_row["stockout_probability"] == stocked_row["stockout_probability"] == 0.0
    assert empty_row["stockout_probability_without_order"] == 1.0
    assert stocked_row["stockout_probability_without_order"] == 0.0
    assert empty_row["stockout_probability_before_arrival"] == 1.0
    assert stocked_row["stockout_probability_before_arrival"] == 0.0


def test_no_risk_before_arrival_without_lead_time() -> None:
    row = one(flat(3.0), StockPosition("a", on_hand=0.0, lead_time=0, review_period=2))
    assert row["stockout_probability_before_arrival"] == 0.0
    assert row["stockout_probability_without_order"] == 1.0


def test_replay_lost_sales_and_backorders() -> None:
    demand = [2.0, 3.0, 6.0, 1.0]
    seen: list[tuple[int, float]] = []

    def order_up_to_five(week: int, net_stock: float, on_order: tuple[tuple[int, float], ...]) -> float:
        seen.append((week, net_stock))
        return max(5.0 - net_stock, 0.0)

    lost = replay(demand, order_up_to_five, lead_time=0, holding_cost=1.0, shortage_cost=10.0)
    assert seen == [(0, 0.0), (1, 3.0), (2, 2.0), (3, 0.0)]
    assert lost.holding_cost == 3 + 2 + 0 + 4
    assert lost.shortage_cost == 10.0
    assert lost.total_cost == 19.0
    assert lost.fill_rate == pytest.approx(11 / 12)
    assert lost.average_inventory == pytest.approx(9 / 4)
    assert (lost.ordered_units, lost.orders) == (15.0, 4)

    seen.clear()
    backorders = replay(
        demand, order_up_to_five, lead_time=0, holding_cost=1.0, shortage_cost=10.0, lost_sales=False
    )
    assert seen[-1] == (3, -1.0)  # the backlog is visible to the policy
    assert backorders.ordered_units == 16.0
    assert backorders.fill_rate == pytest.approx(11 / 12)


def test_replay_lead_time_and_review_period() -> None:
    calls: list[tuple[int, tuple[tuple[int, float], ...]]] = []

    def order_four(week: int, net_stock: float, on_order: tuple[tuple[int, float], ...]) -> float:
        calls.append((week, on_order))
        return 4.0

    result = replay(
        [1.0] * 6,
        order_four,
        lead_time=2,
        review_period=2,
        initial_on_hand=2.0,
        holding_cost=1.0,
        shortage_cost=5.0,
    )
    assert [week for week, _ in calls] == [0, 2, 4]
    assert calls[1][1] == ((1, 4.0),)  # ordered in week 0, arrives at the start of week 2
    assert result.shortage_cost == 0.0
    assert result.fill_rate == 1.0
    with pytest.raises(ValueError, match="invalid order"):
        replay([1.0], lambda week, stock, on_order: -1.0, lead_time=0, holding_cost=1.0, shortage_cost=1.0)
    with pytest.raises(ValueError, match="demand"):
        replay([-1.0], order_four, lead_time=0, holding_cost=1.0, shortage_cost=1.0)
