"""Order recommendations from demand sample paths, for backorder and lost-sales settings, and policy replay.

Timing follows :class:`~almanac.engine.types.StockPosition`: week 1 is the first forecast week and stock
that arrives in week ``w`` is on the shelf at the start of that week. An order placed now arrives at the
start of week ``lead_time + 1`` and has to last until the next order arrives, so it covers the weeks
``lead_time + 1 .. lead_time + review_period`` (the cover window).

Quantiles of simulated quantities use the empirical inverse CDF (the smallest value whose share of paths at
or below it reaches the target), so the service level achieved on the paths is at least the target.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

from almanac.engine.types import SERIES, StockPosition

FloatArray = npt.NDArray[np.float64]

RECOMMENDATION_COLUMNS: tuple[str, ...] = (
    SERIES,
    "order_qty",
    "unrounded_order_qty",
    "method",
    "target_quantile",
    "inventory_position",
    "projected_on_hand_at_arrival",
    "cover_demand_mean",
    "cover_demand_target",
    "stockout_probability",
    "stockout_probability_without_order",
    "stockout_probability_before_arrival",
    "expected_fill_rate",
    "expected_end_inventory",
    "on_hand",
    "on_order",
    "lead_time",
    "review_period",
    "lost_sales",
    "service_level",
    "holding_cost",
    "shortage_cost",
    "moq",
    "pack_size",
    "unit_cost",
)


def round_order(quantity: npt.ArrayLike, *, pack_size: float, moq: float) -> FloatArray:
    """Feasible order quantities: zero stays zero; a positive quantity is raised to the MOQ and then up to
    a whole number of packs. Quantities below a billionth of a pack count as zero (float noise)."""
    if pack_size <= 0 or moq < 0:
        raise ValueError("pack_size must be positive and moq non-negative")
    q = np.asarray(quantity, dtype=np.float64)
    packs = np.ceil(np.round(np.maximum(q, moq) / pack_size, 9))
    return np.where(np.round(q / pack_size, 9) > 0, packs * pack_size, 0.0)


def _quantile(values: FloatArray, tau: float) -> float:
    return float(np.quantile(values, tau, method="inverted_cdf"))


def _simulate(
    demand: FloatArray, on_hand: float, arrivals: FloatArray, *, lost_sales: bool
) -> tuple[FloatArray, FloatArray]:
    """Run stock week by week along each demand path.

    ``demand`` is (n_paths, weeks); ``arrivals`` is (..., weeks) and its leading axes (for example a grid
    of order quantities) broadcast against the paths. Returns ``unmet`` demand (not served from stock in the
    week it occurred) and the end-of-week ``stock``, both (..., n_paths, weeks). Under backorders stock goes
    negative and later arrivals clear the backlog first; under lost sales unmet demand disappears.
    """
    shape = (*arrivals.shape[:-1], *demand.shape)
    unmet = np.empty(shape)
    stock_after = np.empty(shape)
    stock = np.full(shape[:-1], on_hand)
    for week in range(demand.shape[1]):
        available = stock + arrivals[..., week, None]
        served = np.clip(np.minimum(available, demand[:, week]), 0.0, None)
        unmet[..., week] = demand[:, week] - served
        stock = available - served if lost_sales else available - demand[:, week]
        stock_after[..., week] = stock
    return unmet, stock_after


def _cost_optimal_order(
    demand: FloatArray,
    position: StockPosition,
    arrivals: FloatArray,
    shortfall: FloatArray,
    grid_size: int,
) -> float:
    """Order quantity minimising mean holding plus lost-sales cost over the cover window, on a grid of
    feasible quantities from zero to the largest shortfall of any path."""
    assert position.holding_cost is not None
    assert position.shortage_cost is not None
    start = position.lead_time
    grid = np.unique(
        round_order(
            np.linspace(0.0, float(shortfall.max()), grid_size),
            pack_size=position.pack_size,
            moq=position.moq,
        )
    )
    candidates = np.repeat(arrivals[None, :], len(grid), axis=0)
    candidates[:, start] += grid
    unmet, stock = _simulate(demand, position.on_hand, candidates, lost_sales=True)
    holding = np.maximum(stock[..., start:], 0.0).sum(axis=-1).mean(axis=-1)
    shortage = unmet[..., start:].sum(axis=-1).mean(axis=-1)
    cost = position.holding_cost * holding + position.shortage_cost * shortage
    return float(grid[np.argmin(cost)])


def _recommend_one(
    paths: npt.NDArray[np.floating], position: StockPosition, grid_size: int
) -> dict[str, Any]:
    lead, weeks = position.lead_time, position.lead_time + position.review_period
    if weeks > paths.shape[1]:
        raise ValueError(
            f"{position.series_id}: lead_time + review_period = {weeks} weeks exceeds the "
            f"{paths.shape[1]}-week forecast horizon"
        )
    demand = paths[:, :weeks].astype(np.float64)
    arrivals = np.zeros(weeks)
    for week, quantity in position.on_order:
        if week <= weeks:
            arrivals[week - 1] += quantity
    tau = position.target_quantile
    cover = demand[:, lead:].sum(axis=1)

    unmet_without, stock = _simulate(demand, position.on_hand, arrivals, lost_sales=position.lost_sales)
    before_arrival = stock[:, lead - 1] if lead > 0 else np.full(len(demand), position.on_hand)
    on_hand_at_arrival = np.maximum(before_arrival + arrivals[lead], 0.0)
    inventory_position = position.on_hand + sum(quantity for _, quantity in position.on_order)

    method = "quantile"
    if not position.lost_sales:
        unrounded = max(_quantile(demand.sum(axis=1), tau) - inventory_position, 0.0)
        order = float(round_order(unrounded, pack_size=position.pack_size, moq=position.moq))
    else:
        # Stock stays non-negative through the window only if the order covers the largest running excess
        # of demand over later arrivals, not just the window total: an arrival late in the window cannot
        # serve demand that came before it.
        later_arrivals = np.r_[0.0, arrivals[lead + 1 :]]
        excess = np.cumsum(demand[:, lead:] - later_arrivals, axis=1).max(axis=1)
        shortfall = np.maximum(excess - on_hand_at_arrival, 0.0)
        if position.holding_cost is not None:
            method = "cost"
            unrounded = order = _cost_optimal_order(demand, position, arrivals, shortfall, grid_size)
        else:
            unrounded = _quantile(shortfall, tau)
            order = float(round_order(unrounded, pack_size=position.pack_size, moq=position.moq))

    with_order = arrivals.copy()
    with_order[lead] += order
    unmet, stock = _simulate(demand, position.on_hand, with_order, lost_sales=position.lost_sales)
    window_unmet = unmet[:, lead:].sum(axis=1)
    # Fractional stock leaves rounding residue in the simulation; that much unmet demand is not a stockout.
    stockout_tolerance = 1e-9 * max(1.0, position.pack_size, float(cover.max()))
    mean_cover = float(cover.mean())
    return {
        SERIES: position.series_id,
        "order_qty": order,
        "unrounded_order_qty": unrounded,
        "method": method,
        "target_quantile": tau,
        "inventory_position": inventory_position,
        "projected_on_hand_at_arrival": float(on_hand_at_arrival.mean()),
        "cover_demand_mean": mean_cover,
        "cover_demand_target": _quantile(cover, tau),
        "stockout_probability": float((window_unmet > stockout_tolerance).mean()),
        # Urgency: the same risk if nothing is ordered now. Orders are sized to the target, so the risk
        # with the order is close to 1 - target for every SKU and cannot rank them.
        "stockout_probability_without_order": float(
            (unmet_without[:, lead:].sum(axis=1) > stockout_tolerance).mean()
        ),
        # Risk that no order placed now can remove: running out before it can arrive.
        "stockout_probability_before_arrival": float(
            (unmet_without[:, :lead].sum(axis=1) > stockout_tolerance).mean() if lead > 0 else 0.0
        ),
        "expected_fill_rate": 1.0 - float(window_unmet.mean()) / mean_cover if mean_cover > 0 else 1.0,
        "expected_end_inventory": float(np.maximum(stock[:, -1], 0.0).mean()),
        "on_hand": position.on_hand,
        "on_order": inventory_position - position.on_hand,
        "lead_time": position.lead_time,
        "review_period": position.review_period,
        "lost_sales": position.lost_sales,
        "service_level": position.service_level if position.holding_cost is None else None,
        "holding_cost": position.holding_cost,
        "shortage_cost": position.shortage_cost,
        "moq": position.moq,
        "pack_size": position.pack_size,
        "unit_cost": position.unit_cost,
    }


def recommend(
    sample_paths: npt.NDArray[np.floating],
    series_index: pd.Index,
    positions: Sequence[StockPosition],
    *,
    cost_grid_size: int = 101,
) -> pd.DataFrame:
    """One order recommendation per stock position, from that SKU's demand sample paths.

    ``sample_paths`` is (n_series, n_paths, horizon) in the order of ``series_index`` (as in
    :class:`~almanac.engine.types.ForecastOutput`); the horizon must reach ``lead_time + review_period``.

    * Backorders: order up to ``S``, the target quantile of demand over the first ``lead_time +
      review_period`` weeks, from the inventory position (on hand plus everything on order).
    * Lost sales: each path is simulated from on hand and scheduled arrivals, and demand that finds no
      stock is lost. With a service level the order is the target quantile of the cover-window shortfall
      (the order that keeps every cover week in stock, given the stock projected at arrival and the
      arrivals scheduled inside the window, so the stockout probability is at most 1 - target); with costs
      it minimises mean simulated holding plus shortage cost over ``cost_grid_size`` candidate quantities.

    Orders are rounded with :func:`round_order`. Outcome columns are means over the paths with the rounded
    order in place: the stockout probability (some cover-window demand unmet), the expected fill rate over
    the cover window and the expected on hand at its end; ``cover_demand_*`` describe demand in the cover
    window. Columns are :data:`RECOMMENDATION_COLUMNS`.
    """
    paths = np.asarray(sample_paths)
    if paths.ndim != 3 or paths.shape[0] != len(series_index):
        raise ValueError("sample_paths must be (n_series, n_paths, horizon) and match series_index")
    if cost_grid_size < 2:
        raise ValueError("cost_grid_size must be at least 2")
    locations = series_index.get_indexer(pd.Index([position.series_id for position in positions]))
    missing = [p.series_id for p, loc in zip(positions, locations, strict=True) if loc < 0]
    if missing:
        raise ValueError(f"no sample paths for series: {missing[:10]}")
    rows = [
        _recommend_one(paths[loc], position, cost_grid_size)
        for loc, position in zip(locations, positions, strict=True)
    ]
    return pd.DataFrame(rows, columns=list(RECOMMENDATION_COLUMNS))


ReplayPolicy = Callable[[int, float, tuple[tuple[int, float], ...]], float]
"""``policy(week, net_stock, on_order) -> order quantity``, called at the start of each review week before
that week's arrivals. ``net_stock`` is the stock at the end of the previous week (negative for a backlog
under backorders) and ``on_order`` lists (arrival_week, quantity) in the :class:`StockPosition` convention
(1 = arrives at the start of this week). The order arrives ``lead_time`` weeks later (this week when 0)."""


@dataclass(frozen=True, slots=True)
class ReplayResult:
    """Outcome of :func:`replay`: costs, the share of demand served on time, mean end-of-week on hand."""

    holding_cost: float
    shortage_cost: float
    total_cost: float
    fill_rate: float
    average_inventory: float
    ordered_units: float
    orders: int


def replay(
    demand: npt.ArrayLike,
    policy: ReplayPolicy,
    *,
    lead_time: int,
    holding_cost: float,
    shortage_cost: float,
    review_period: int = 1,
    initial_on_hand: float = 0.0,
    lost_sales: bool = True,
) -> ReplayResult:
    """Run an ordering policy against a demand history, week by week.

    Holding cost is charged per unit on hand at the end of each week, shortage cost once per unit of demand
    not served from stock in the week it occurs (lost, or backordered and served later).
    """
    weekly = np.asarray(demand, dtype=np.float64)
    if weekly.ndim != 1 or not np.isfinite(weekly).all() or (weekly < 0).any():
        raise ValueError("demand must be a 1-D array of finite, non-negative values")
    if lead_time < 0 or review_period < 1 or min(initial_on_hand, holding_cost, shortage_cost) < 0:
        raise ValueError("lead_time, initial_on_hand and costs must be >= 0 and review_period >= 1")
    pipeline: defaultdict[int, float] = defaultdict(float)
    stock = initial_on_hand
    held = short = served_total = ordered = 0.0
    orders = 0
    for week, quantity_demanded in enumerate(weekly):
        if week % review_period == 0:
            on_order = tuple(sorted((arrival - week + 1, q) for arrival, q in pipeline.items() if q > 0))
            quantity = float(policy(week, stock, on_order))
            if not np.isfinite(quantity) or quantity < 0:
                raise ValueError(f"policy returned an invalid order quantity {quantity} in week {week}")
            if quantity > 0:
                pipeline[week + lead_time] += quantity
                ordered += quantity
                orders += 1
        stock += pipeline.pop(week, 0.0)
        served = min(max(stock, 0.0), quantity_demanded)
        stock = stock - served if lost_sales else stock - quantity_demanded
        served_total += served
        short += quantity_demanded - served
        held += max(stock, 0.0)
    total_demand = float(weekly.sum())
    return ReplayResult(
        holding_cost=holding_cost * held,
        shortage_cost=shortage_cost * short,
        total_cost=holding_cost * held + shortage_cost * short,
        fill_rate=served_total / total_demand if total_demand > 0 else 1.0,
        average_inventory=held / len(weekly) if len(weekly) else 0.0,
        ordered_units=ordered,
        orders=orders,
    )
