"""VN2 post-hoc check: the production configuration itself, played through the official simulator.

POST HOC, after the final test; nothing is chosen from it and it replaces nothing. The pre-registered H5
result stays the VN2-frozen policy (``interim-sales-pooled-cost``, engine 1.0.0, official score 4,056.4 EUR,
``research/results/vn2/final.json``). That policy is not what production runs: it used the interim recipe,
pooled seasonality around ``forecast()``, horizon 3 and the cost method. This script replays what the
product does when an organization runs a forecast on the VN2 data:

* forecast: ``engine.pipeline.forecast(panel, ForecastConfig())`` with every frozen engine-1.1.0 default
  (``PRODUCTION_RECIPE``; horizon 13, the product's default; 4 backtest origins 4 weeks apart; 1,000
  sample paths; seed 0; residual cap 0.99; lower-tail recalibration of the published quantiles, which the
  orders do not use). No pooled seasonality and no imputation; the panel is built as the service builds it
  (``regularize`` of weekly sales with the in-stock flags), so out-of-stock weeks are sales and only
  LightGBM drops them as training targets;
* order: ``engine.inventory.recommend`` with ``StockPosition(service_level=1/(1+0.2), lost_sales=True,
  lead_time=2, review_period=1, moq=0, pack_size=1)``: the quantile ("fractile") method at the VN2 critical
  fractile, because ``services.forecasting.build_positions`` passes a service level and never costs;
  on hand = End Inventory, on order = In Transit W+1 (week 1) and W+2 (week 2), as in ``vn2.py``.

Also reported, as comparisons only (not production): the same sample paths with the cost method (holding
0.2, shortage 1.0), and the production configuration with the service's seed (``services.runs.SEED``).
Each policy sees what ``vn2_play`` passes it (sales and flags up to the week before the order). The
development replay (orders 1..24 before the competition, ``vn2.dev_replay``) is run too and compared with
the cached development replays of ``vn2.py`` (engine 1.0.0).

The ``records`` stage writes ``research/results/vn2/record_check.json``: the timestamps of the VN2 result
files, the dev caches' modification times, whether recomputing ``dev.json`` from the caches reproduces it
(it was rewritten after the final test), and how much the pooled seasonal factors of each official round
move when estimated from data cut at the engine's internal backtest origins instead of the round's last
week (ENGINE_SPEC rule 1 inside a round).

Run from the repo root with ``PYTHONPATH=backend/src:.``::

    python research/experiments/vn2_production.py records
    python research/experiments/vn2_production.py run

Writes ``research/results/vn2/production_config_check.json`` and the production orders under
``research/results/vn2/orders_production_config/``.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal

import numpy as np
import pandas as pd

from almanac.engine import ENGINE_VERSION
from almanac.engine.calendar import regularize
from almanac.engine.pipeline import PRODUCTION_RECIPE, forecast
from almanac.engine.types import IN_STOCK, PERIOD, SERIES, TARGET, ForecastConfig
from research.common import RESULTS, _json_default, timed, write_result
from research.experiments import vn2
from research.experiments.vn2_engine110 import StoredOrders
from research.lib.seasonality import pooled_seasonal_factors, week_of_year

OUT = RESULTS / "vn2"
ORDERS = OUT / "orders_production_config"
FROZEN_CONFIG = RESULTS / "FROZEN_CONFIG.json"
SERVICE_SEED = 20261207
"""``almanac.services.runs.SEED``, the seed the product passes for every run."""
PRODUCTION = "production-fractile"
PRODUCTION_COST = "production-paths-cost"
PRODUCTION_SERVICE_SEED = "production-fractile-service-seed"
FROZEN = "interim-sales-pooled-cost"
CLOSEST_1_0_0 = "vn1-sales-none-fractile"

Method = Literal["cost", "fractile"]


def production_panel(sales: pd.DataFrame, in_stock: pd.DataFrame) -> pd.DataFrame:
    """The panel the service builds: weekly sales as demand, the in-stock flags kept, ``regularize``d."""
    weeks = pd.to_datetime(sales.columns)
    ids = vn2.series_ids(sales.index)
    rows = pd.DataFrame(
        {
            SERIES: np.repeat(ids.to_numpy(), len(weeks)),
            PERIOD: np.tile(weeks.to_numpy(), len(ids)),
            TARGET: sales.to_numpy(dtype="float64").ravel(),
            IN_STOCK: in_stock[sales.columns].to_numpy(dtype=bool).ravel(),
        }
    )
    return regularize(rows, end=weeks.max())


class ProductionPolicy:
    """A ``vn2_play`` policy running the production configuration; paths cached per last sales week."""

    def __init__(self, config: ForecastConfig, method: Method, cache: dict[str, vn2.Paths]) -> None:
        self.config = config
        self.method = method
        self.cache = cache

    def __call__(
        self, sales: pd.DataFrame, in_stock: pd.DataFrame, master: pd.DataFrame, state: pd.DataFrame
    ) -> pd.Series:
        key = str(sales.columns[-1])
        if key not in self.cache:
            output = forecast(
                production_panel(sales, in_stock), self.config, recipe=PRODUCTION_RECIPE, n_jobs=1
            )
            self.cache[key] = vn2.Paths(output.sample_paths, output.series_index)
        return vn2.orders_from(self.cache[key], state, self.method)


def check_configuration() -> dict[str, Any]:
    """The frozen engine-1.1.0 defaults, checked against FROZEN_CONFIG.json."""
    frozen = json.loads(FROZEN_CONFIG.read_text())
    config = ForecastConfig()
    as_json = {k: list(v) if isinstance(v, tuple) else v for k, v in dataclasses.asdict(config).items()}
    if frozen["engine_version"] != ENGINE_VERSION or as_json != frozen["forecast_config"]:
        raise SystemExit("the installed engine's defaults are not the frozen configuration")
    if PRODUCTION_RECIPE.to_json() != frozen["recipe"]:
        raise SystemExit("PRODUCTION_RECIPE is not the frozen recipe")
    return {
        "engine_version": ENGINE_VERSION,
        "forecast_config": as_json,
        "recipe": PRODUCTION_RECIPE.to_json(),
        "panel": "regularize(weekly sales with in_stock flags); no imputation, no pooled seasonality",
        "positions": {
            "service_level": vn2.CRITICAL_FRACTILE,
            "lost_sales": True,
            "lead_time": vn2.LEAD_TIME,
            "review_period": vn2.REVIEW_PERIOD,
            "on_order": "In Transit W+1 at week 1, In Transit W+2 at week 2",
            "moq": 0.0,
            "pack_size": 1.0,
            "method": "quantile of the cover-week shortfall at the service level (no costs passed)",
        },
        "comparisons_not_production": {
            PRODUCTION_COST: "the production sample paths, ordered with the cost method (holding 0.2, "
            "shortage 1.0)",
            PRODUCTION_SERVICE_SEED: f"the production configuration with seed {SERVICE_SEED} "
            "(services.runs.SEED)",
        },
    }


def block(run: tuple[list[pd.Series], pd.DataFrame, float, pd.DataFrame], first: int) -> dict[str, Any]:
    orders, weekly, value, frame = run
    result = vn2.outcome(vn2.scored(frame, first))
    sim = vn2.official("vn2_simulate")
    return {
        "official_score": value,
        "setup_cost": float(sim.setup(weekly)),
        "total_cost_ci": result["total_cost"],
        "fill_rate": result["fill_rate"],
        "average_end_inventory_per_week": result["average_end_inventory_per_week"],
        "weekly": {
            int(str(w)): {"holding": float(r["Holding Cost"]), "shortage": float(r["Shortage Cost"])}
            for w, r in weekly.iterrows()
        },
        "units_ordered": [int(o.sum()) for o in orders],
    }


def run_official() -> dict[str, Any]:
    sim = vn2.official("vn2_simulate")
    first = max(sim.SETUP) + 1
    shared: dict[str, vn2.Paths] = {}
    policies: dict[str, vn2.Policy] = {
        PRODUCTION: ProductionPolicy(ForecastConfig(), "fractile", shared),
        PRODUCTION_COST: ProductionPolicy(ForecastConfig(), "cost", shared),
        PRODUCTION_SERVICE_SEED: ProductionPolicy(ForecastConfig(seed=SERVICE_SEED), "fractile", {}),
        f"{FROZEN} (stored engine-1.0.0 orders)": StoredOrders(),
        vn2.BENCHMARK: vn2.official("vn2_benchmark").policy,
    }
    runs = {}
    timings = {}
    for name, policy in policies.items():
        with timed() as clock:
            runs[name] = vn2.play_official(policy, name)
        timings[name] = clock["seconds"]
        print(f"official {name}: {runs[name][2]:,.1f} EUR ({clock['seconds']} s)", flush=True)
    ORDERS.mkdir(parents=True, exist_ok=True)
    for k, order in enumerate(runs[PRODUCTION][0], start=1):
        order.reset_index().to_csv(ORDERS / f"Order {k}.csv", index=False)
    costs = {name: vn2.per_series_cost(vn2.scored(r[3], first)) for name, r in runs.items()}
    frozen_name = f"{FROZEN} (stored engine-1.0.0 orders)"
    stored = json.loads((OUT / "final.json").read_text())["official"]["official_score"]
    return {
        "policies": {name: block(r, first) for name, r in runs.items()},
        "stored_orders_reproduce_the_pre_registered_score": abs(runs[frozen_name][2] - stored) < 0.05,
        "paired_total_differences_weeks_3_8": {
            f"{PRODUCTION} minus benchmark": vn2.total_difference(costs[PRODUCTION], costs[vn2.BENCHMARK]),
            f"{PRODUCTION} minus {FROZEN}": vn2.total_difference(costs[PRODUCTION], costs[frozen_name]),
            f"{PRODUCTION_COST} minus {PRODUCTION}": vn2.total_difference(
                costs[PRODUCTION_COST], costs[PRODUCTION]
            ),
            f"{PRODUCTION_COST} minus benchmark": vn2.total_difference(
                costs[PRODUCTION_COST], costs[vn2.BENCHMARK]
            ),
            f"{PRODUCTION_SERVICE_SEED} minus {PRODUCTION}": vn2.total_difference(
                costs[PRODUCTION_SERVICE_SEED], costs[PRODUCTION]
            ),
        },
        "leaderboard": vn2.LEADERBOARD,
        "timings_seconds": timings,
    }


def run_dev() -> dict[str, Any]:
    shared: dict[str, vn2.Paths] = {}
    policies: dict[str, vn2.Policy] = {
        PRODUCTION: ProductionPolicy(ForecastConfig(), "fractile", shared),
        PRODUCTION_COST: ProductionPolicy(ForecastConfig(), "cost", shared),
    }
    with timed() as clock:
        frame = vn2.dev_replay(policies)
    cached = vn2.load_dev()
    cached = cached.loc[cached["candidate"].isin([vn2.BENCHMARK, FROZEN, CLOSEST_1_0_0])]
    scored = vn2.scored(pd.concat([frame, cached], ignore_index=True), vn2.SETUP_WEEKS + 1)
    costs = {name: vn2.per_series_cost(rows) for name, rows in scored.groupby("candidate", sort=True)}
    results = {name: vn2.outcome(rows) for name, rows in scored.groupby("candidate", sort=True)}
    pairs = [
        (PRODUCTION, vn2.BENCHMARK),
        (PRODUCTION, FROZEN),
        (PRODUCTION, CLOSEST_1_0_0),
        (PRODUCTION_COST, PRODUCTION),
        (PRODUCTION_COST, vn2.BENCHMARK),
    ]
    return {
        "description": (
            "Development replay of vn2.py (26 weeks 2023-10-16 to 2024-04-08, orders 1..24, scored weeks "
            "3..26, constructed initial state); benchmark, the frozen candidate and vn1-sales-none-fractile "
            "are the cached engine-1.0.0 replays of vn2.py."
        ),
        "candidates": {
            name: results[name]
            for name in (PRODUCTION, PRODUCTION_COST, FROZEN, CLOSEST_1_0_0, vn2.BENCHMARK)
        },
        "paired_total_differences_weeks_3_26": {
            f"{a} minus {b}": vn2.total_difference(costs[a], costs[b]) for a, b in pairs
        },
        "seconds": clock["seconds"],
    }


def run() -> None:
    configuration = check_configuration()
    official = run_official()
    dev = run_dev()
    write_result(
        "vn2/production_config_check",
        {
            "label": "POST-HOC CHECK (after the final test, nothing chosen from it): the production "
            "configuration on VN2. The pre-registered H5 result is the VN2-frozen policy in "
            "research/results/vn2/final.json and is not replaced.",
            "configuration": configuration,
            "official": official,
            "development": dev,
        },
    )


# --- records ---------------------------------------------------------------------------------------------


def sha256(path: Any) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def recomputed_dev() -> dict[str, Any]:
    """The payload ``vn2.summarize_dev`` would write from the caches, serialized as ``write_result`` does."""
    payload: dict[str, Any] = json.loads(json.dumps(vn2.dev_payload(), default=_json_default))
    return payload


def factor_shift(sales: pd.DataFrame, in_stock: pd.DataFrame) -> dict[str, dict[str, float]]:
    """Largest and mean relative change of the pooled seasonal factors of the weeks an internal backtest of a
    horizon-3 forecast uses (up to its origin plus 3 weeks) when estimated from the panel cut at that
    origin instead of the whole round's panel, which is what the frozen VN2 policy deseasonalized. The
    panel is the one the policy forecast (``vn2.to_panel`` with ``sales``: no flags passed)."""
    panel = vn2.to_panel(sales, in_stock, "sales")
    last = panel[PERIOD].max()
    full = pooled_seasonal_factors(panel)
    out = {}
    for back in (3, 7, 11, 15):
        origin = last - pd.Timedelta(weeks=back)
        cut = pooled_seasonal_factors(panel.loc[panel[PERIOD] <= origin])
        periods = panel.loc[panel[PERIOD] <= origin + pd.Timedelta(weeks=3), PERIOD].unique()
        used = np.unique(week_of_year(pd.DatetimeIndex(periods))).tolist()
        ratio = full.loc[used].to_numpy() / cut.loc[used].to_numpy()
        shift = np.abs(ratio - 1)
        out[f"origin_T-{back}"] = {"max": float(shift.max()), "mean": float(shift.mean())}
    return out


def records() -> None:
    files = ("frozen_policy.json", "final.json", "dev.json", "engine_1_1_0_recheck.json")
    stamps = {name: json.loads((OUT / name).read_text())["environment"]["timestamp"] for name in files}
    caches = {
        p.name: datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat(timespec="seconds")
        for p in sorted(vn2.CACHE.glob("dev__*.parquet"))
    }
    modified = {
        p.name: datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat(timespec="seconds")
        for p in sorted(OUT.glob("*"))
        if p.is_file() and p.name not in {"record_check.json", "production_config_check.json"}
    }
    stored = json.loads((OUT / "dev.json").read_text())
    stored.pop("environment")
    again = recomputed_dev()
    frozen = json.loads((OUT / "frozen_policy.json").read_text())
    sim = vn2.official("vn2_simulate")
    data = sim.load()
    shifts = {}
    for week in range(1, 7):
        sales = sim.read_table(sim.sales_file(week - 1, data["folder"]))
        shifts[f"round_{week}"] = factor_shift(sales, data["in_stock"][sales.columns])
    write_result(
        "vn2/record_check",
        {
            "result_timestamps": stamps,
            "result_file_modified": modified,
            "dev_cache_modified": caches,
            "latest_dev_cache_before_freeze": max(caches.values()) < stamps["frozen_policy.json"],
            "dev_json_sha256": sha256(OUT / "dev.json"),
            "dev_json_payload_equals_recomputation_from_caches": stored == again,
            "dev_json_selected": stored["selected"],
            "frozen_candidate": frozen["candidate"],
            "frozen_development_total_cost_equals_dev_json": frozen["development_total_cost"]
            == stored["candidates"][stored["selected"]]["total_cost"],
            "seasonal_factor_shift_at_internal_origins": {
                "description": (
                    "max and mean over ISO weeks of |factor(whole round panel) / factor(panel cut at the "
                    "internal backtest origin) - 1|, for the weeks that backtest uses (up to its origin plus "
                    "3 weeks), per official round; the frozen policy's horizon-3 forecast backtests at T-3, "
                    "T-7, T-11 and T-15"
                ),
                "rounds": shifts,
                "max": max(v["max"] for r in shifts.values() for v in r.values()),
                "largest_mean": max(v["mean"] for r in shifts.values() for v in r.values()),
            },
        },
    )
    print(json.dumps({"timestamps": stamps, "recomputed_equal": stored == again}, indent=1), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("stage", choices=("records", "run"))
    args = parser.parse_args()
    if args.stage == "records":
        records()
    else:
        run()


if __name__ == "__main__":
    main()
