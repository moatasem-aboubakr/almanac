"""VN2 post-hoc robustness check: the VN2-frozen policy re-run on engine 1.1.0 (after the final test).

The VN2 policy (``research/results/vn2/frozen_policy.json``, ``interim-sales-pooled-cost``) was frozen and
scored once on the six official rounds with engine 1.0.0 (official score 4,056.4 EUR,
``research/results/vn2/final.json``); that is the pre-registered H5 result and stays so. Engine 1.1.0 (tag
``frozen-1.1.0``) changed the residual sample paths (scaled errors capped at the 99th percentile of the
pool) and the published lower quantiles (recalibrated; the paths themselves are not). This script plays
the same frozen policy, unchanged, through the official ``vn2_play.play`` and ``vn2_simulate`` with the
installed engine 1.1.0, and compares it with the stored engine-1.0.0 orders replayed through the same
simulator and with the benchmark. Nothing is chosen from it.

Run from the repo root with ``PYTHONPATH=backend/src:.``: ``python research/experiments/vn2_engine110.py``.
Writes ``research/results/vn2/engine_1_1_0_recheck.json`` and the orders under
``research/results/vn2/orders_engine_1_1_0/``.
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

from almanac.engine import ENGINE_VERSION
from almanac.engine.pipeline import INTERIM_RECIPE
from research.common import RESULTS, timed, write_result
from research.experiments import vn2

ORDERS_100 = RESULTS / "vn2" / "orders"
ORDERS_110 = RESULTS / "vn2" / "orders_engine_1_1_0"


class StoredOrders:
    """A ``vn2_play`` policy that returns the stored engine-1.0.0 orders round by round."""

    def __init__(self) -> None:
        self.files = sorted(ORDERS_100.glob("Week * - Order.csv"))
        assert len(self.files) == 6
        self.round = 0

    def __call__(
        self, sales: pd.DataFrame, in_stock: pd.DataFrame, master: pd.DataFrame, state: pd.DataFrame
    ) -> pd.Series:
        table = pd.read_csv(self.files[self.round]).set_index(["Store", "Product"])["Orders"]
        self.round += 1
        return table.reindex(state.index).fillna(0).astype(int).rename("Orders")


def main() -> None:
    if ENGINE_VERSION != "1.1.0":
        raise SystemExit(f"engine {ENGINE_VERSION} installed; this check is for 1.1.0")
    frozen = json.loads(vn2.FROZEN.read_text())
    if INTERIM_RECIPE.to_json() != frozen["recipe"]:
        raise SystemExit("the interim recipe differs from the VN2-frozen policy's recipe")
    sim = vn2.official("vn2_simulate")
    first = max(sim.SETUP) + 1
    runs: dict[str, Any] = {}
    timings = {}
    for name, policy in (
        ("engine_1_1_0", vn2.frozen_policy()),
        ("engine_1_0_0_stored_orders", StoredOrders()),
        ("benchmark", vn2.official("vn2_benchmark").policy),
    ):
        with timed() as clock:
            runs[name] = vn2.play_official(policy, name)
        timings[name] = clock
        print(f"{name}: official score {runs[name][2]:,.1f} EUR ({clock['seconds']} s)", flush=True)
    ORDERS_110.mkdir(parents=True, exist_ok=True)
    for k, order in enumerate(runs["engine_1_1_0"][0], start=1):
        order.reset_index().to_csv(ORDERS_110 / f"Order {k}.csv", index=False)
    stored = json.loads((RESULTS / "vn2" / "final.json").read_text())["official"]["official_score"]
    costs = {n: vn2.per_series_cost(vn2.scored(r[3], first)) for n, r in runs.items()}

    def block(name: str) -> dict[str, Any]:
        orders, weekly, value, frame = runs[name]
        result = vn2.outcome(vn2.scored(frame, first))
        return {
            "official_score": value,
            "setup_cost": float(sim.setup(weekly)),
            "total_cost_ci": result["total_cost"],
            "fill_rate": result["fill_rate"],
            "average_end_inventory_per_week": result["average_end_inventory_per_week"],
            "weekly": {
                int(w): {"holding": float(r["Holding Cost"]), "shortage": float(r["Shortage Cost"])}
                for w, r in weekly.iterrows()
            },
            "units_ordered": [int(o.sum()) for o in orders],
        }

    changed = [
        int((a != b).sum())
        for a, b in zip(runs["engine_1_1_0"][0], runs["engine_1_0_0_stored_orders"][0], strict=True)
    ]
    result = {
        "label": "POST-HOC ROBUSTNESS CHECK (after the final test); the pre-registered H5 result is the "
        "engine-1.0.0 score in research/results/vn2/final.json and is not replaced",
        "frozen_candidate": frozen["candidate"],
        "engine_version": ENGINE_VERSION,
        "pre_registered_engine_1_0_0_score": stored,
        "stored_orders_replay_reproduces_it": abs(runs["engine_1_0_0_stored_orders"][2] - stored) < 0.05,
        "engine_1_1_0": block("engine_1_1_0"),
        "engine_1_0_0_stored_orders": block("engine_1_0_0_stored_orders"),
        "benchmark": block("benchmark"),
        "leaderboard": vn2.LEADERBOARD,
        "engine_1_1_0_minus_benchmark_paired": vn2.total_difference(
            costs["engine_1_1_0"], costs["benchmark"]
        ),
        "engine_1_1_0_minus_engine_1_0_0_paired": vn2.total_difference(
            costs["engine_1_1_0"], costs["engine_1_0_0_stored_orders"]
        ),
        "series_with_a_different_order_per_round": changed,
        "timings": timings,
    }
    write_result("vn2/engine_1_1_0_recheck", result)


if __name__ == "__main__":
    main()
