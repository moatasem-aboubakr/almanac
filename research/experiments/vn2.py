"""Decision quality on VN2 (PROTOCOL.md H5): Almanac engine orders against the competition benchmark.

The policy is the engine: ``engine.pipeline.forecast`` (horizon 3, the recipe of
``research/results/vn1/recipe.json``, or the interim recipe) gives 1,000 demand sample paths per
Store x Product, and ``engine.inventory.recommend`` sizes each order with
``StockPosition(lost_sales=True, lead_time=2, review_period=1, holding_cost=0.2, shortage_cost=1.0)``,
on hand = End Inventory and on order = In Transit W+1 (week 1) and W+2 (week 2) from the replay state.
Policies receive exactly what ``vn2_play.py`` passes to a policy (sales and in-stock flags up to the last
week, the master file, the state) and return 599 whole numbers.

Development (all choices; the six official rounds are never read). A replay of the 26 weeks before the
competition, 2023-10-16 to 2024-04-08 (dev weeks 1..26), with the official arithmetic
(``vn2_simulate.play_week``): order k is placed before dev week k with sales known up to week k-1, arrives
at the start of week k+2; orders 1..24; weeks 1 and 2 are the setup and the score is the cost of weeks
3..26. Demand is the recorded sales, as in the official simulator. The dev initial state scales the
13-week mean sales of each series by the aggregate ratios of the official initial state (known before
round 1) to its own 13-week mean sales: end inventory, in transit W+1 and in transit W+2.

Candidates (12 engine configurations, plus the official benchmark policy as a reference):

* recipe: ``vn1`` (the VN1 development recipe) or ``interim`` (``engine.pipeline.INTERIM_RECIPE``);
* censoring: ``sales`` (out-of-stock weeks used as recorded, no in-stock flags passed to the engine) or
  ``impute`` (``research.lib.censoring.impute_censored``, half-width 6 weeks; the flags are also passed, so
  LightGBM drops censored target weeks);
* seasonality: ``none`` (the panel as it is) or ``pooled`` (``research.lib.seasonality``: one factor per ISO
  week from the training panel, the panel divided by it before forecasting and the sample paths multiplied
  by the factors of the forecast weeks). Added after the first development replay (``vn1-sales-none``,
  both methods far above the benchmark) showed the recipe missing the November-December peaks and the
  residual pools replaying peak errors in January; the interim recipe is replayed with ``pooled`` only, to
  keep the compute modest;
* method: ``cost`` (the engine minimises simulated holding plus lost-sales cost over the cover week) or
  ``fractile`` (service level = critical fractile 1 / 1.2 = 0.833: the 0.833 quantile of the cover-week
  shortfall).

Selection rule, written before the development replay was run (and kept when the seasonality factor
was added): the frozen configuration is the
candidate with the lowest total development cost (weeks 3..26, all 599 series). Factor comparisons are
reported with paired bootstrap intervals over series (``research.common.paired_difference``).

Final test, after freezing: ``freeze`` writes ``results/vn2/frozen_policy.json``; ``final`` refuses to run
without it, plays the six official rounds through ``vn2_play.play`` with the frozen policy (official
score from ``vn2_simulate``), reproduces the benchmark, and scores every other candidate in a separate,
post-freeze table (PROTOCOL.md rule 4). ``research/experiments/vn2_policy.py`` exposes the frozen policy
to the official command line: ``python research/data/raw/vn2/vn2_play.py research/experiments/vn2_policy.py``.

VN2 has 599 series, so no subsampling is involved (the VN1 subsample does not apply here).

Run from the repo root (``PYTHONPATH=backend/src:.``)::

    python research/experiments/vn2.py dev [--candidates vn1-sales-none benchmark ...]
    python research/experiments/vn2.py freeze
    python research/experiments/vn2.py final

Writes ``research/results/vn2/{dev.json, frozen_policy.json, final.json, SUMMARY.md, dev_cost.png,
final_weekly.png}``; per-forecast-variant replays are cached under ``research/.cache/vn2``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Literal

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from almanac.engine.calendar import regularize
from almanac.engine.inventory import recommend
from almanac.engine.metrics import bootstrap_ci, mean_statistic
from almanac.engine.pipeline import INTERIM_RECIPE, Recipe, forecast
from almanac.engine.types import (
    IN_STOCK,
    PERIOD,
    SERIES,
    TARGET,
    ForecastConfig,
    StockPosition,
)
from research.common import (
    BOOTSTRAP_RESAMPLES,
    RESULTS,
    ROOT,
    _json_default,
    paired_difference,
    timed,
    write_result,
)
from research.experiments import vn1_dev
from research.lib.censoring import impute_censored
from research.lib.seasonality import deseasonalize, pooled_seasonal_factors, seasonal_multipliers

RAW = ROOT / "data" / "raw" / "vn2"
CACHE = ROOT / ".cache" / "vn2"
OUT = RESULTS / "vn2"
FROZEN = OUT / "frozen_policy.json"

LEAD_TIME = 2
REVIEW_PERIOD = 1
HOLDING_COST = 0.2
SHORTAGE_COST = 1.0
CRITICAL_FRACTILE = SHORTAGE_COST / (SHORTAGE_COST + HOLDING_COST)
IMPUTE_HALF_WIDTH = 6
CONFIG = ForecastConfig(horizon=LEAD_TIME + REVIEW_PERIOD, seed=0)
WEEK_0 = pd.Timestamp("2024-04-08")
DEV_WEEKS = 26
DEV_START = WEEK_0 - pd.Timedelta(weeks=DEV_WEEKS)  # dev week 0
DEV_ORDERS = DEV_WEEKS - LEAD_TIME
SETUP_WEEKS = 2
STATE_COLUMNS = ("End Inventory", "In Transit W+1", "In Transit W+2")
BENCHMARK = "benchmark"
LEADERBOARD = {"1st": 3763.2, "5th": 3824.4, "benchmark (26th)": 4334.0}

Censoring = Literal["sales", "impute"]
Seasonality = Literal["none", "pooled"]
Method = Literal["cost", "fractile"]
METHODS: tuple[Method, ...] = ("cost", "fractile")
Policy = Callable[[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame], pd.Series]


@dataclass(frozen=True, slots=True)
class Variant:
    """How the demand sample paths are made: the recipe, the treatment of out-of-stock weeks and of the
    yearly seasonality."""

    recipe: Literal["vn1", "interim"]
    censoring: Censoring
    seasonality: Seasonality

    @property
    def name(self) -> str:
        return f"{self.recipe}-{self.censoring}-{self.seasonality}"


VARIANTS: tuple[Variant, ...] = (
    *(
        Variant("vn1", censoring, seasonality)
        for censoring in ("sales", "impute")
        for seasonality in ("none", "pooled")
    ),
    Variant("interim", "sales", "pooled"),
    Variant("interim", "impute", "pooled"),
)
CANDIDATES: tuple[str, ...] = tuple(f"{v.name}-{m}" for v in VARIANTS for m in METHODS)


@dataclass(frozen=True, slots=True)
class Paths:
    """Demand sample paths (n_series, n_paths, horizon) and the series_id of each first-axis row."""

    sample_paths: np.ndarray
    series_index: pd.Index


def split_candidate(name: str) -> tuple[Variant, Method]:
    variant_name, _, method = name.rpartition("-")
    variant = next(v for v in VARIANTS if v.name == variant_name)
    return variant, next(m for m in METHODS if m == method)


# --- the official scripts ------------------------------------------------------------------------------


def official(name: str) -> ModuleType:
    """``vn2_simulate``, ``vn2_play`` or ``vn2_benchmark`` from the official repository, unmodified."""
    if str(RAW) not in sys.path:
        sys.path.insert(0, str(RAW))
    return importlib.import_module(name)


# --- the engine policy ---------------------------------------------------------------------------------


def recipe_for(variant: Variant) -> Recipe:
    if variant.recipe == "interim":
        return INTERIM_RECIPE
    recipe, lightgbm = vn1_dev.load_recipe()
    vn1_dev.check_registry_matches(lightgbm)
    return recipe


def series_ids(index: pd.Index) -> pd.Index:
    """``Store-Product`` codes, the ``series_id`` of research/data/prepare.py."""
    return pd.Index([f"{store}-{product}" for store, product in index], name=SERIES)


def to_panel(sales: pd.DataFrame, in_stock: pd.DataFrame, censoring: Censoring) -> pd.DataFrame:
    """The regular engine panel of a wide VN2 sales table; out-of-stock weeks treated per ``censoring``."""
    weeks = pd.to_datetime(sales.columns)
    ids = series_ids(sales.index)
    rows = pd.DataFrame(
        {
            SERIES: np.repeat(ids.to_numpy(), len(weeks)),
            PERIOD: np.tile(weeks.to_numpy(), len(ids)),
            TARGET: sales.to_numpy(dtype="float64").ravel(),
            IN_STOCK: in_stock[sales.columns].to_numpy(dtype=bool).ravel(),
        }
    )
    panel = regularize(rows, end=weeks.max())
    if censoring == "sales":
        return panel.drop(columns=IN_STOCK)
    return impute_censored(panel, half_width=IMPUTE_HALF_WIDTH)


def demand_paths(sales: pd.DataFrame, in_stock: pd.DataFrame, variant: Variant) -> Paths:
    """Engine sample paths for the weeks after the last sales week."""
    panel = to_panel(sales, in_stock, variant.censoring)
    recipe = recipe_for(variant)
    if variant.seasonality == "none":
        output = forecast(panel, CONFIG, recipe=recipe, n_jobs=1)
        return Paths(output.sample_paths, output.series_index)
    factors = pooled_seasonal_factors(panel)
    output = forecast(deseasonalize(panel, factors), CONFIG, recipe=recipe, n_jobs=1)
    multipliers = seasonal_multipliers(panel[PERIOD].max(), CONFIG.horizon, factors)
    return Paths(output.sample_paths * multipliers.astype(np.float32), output.series_index)


def positions(state: pd.DataFrame, method: Method) -> list[StockPosition]:
    costs: dict[str, Any] = (
        {"holding_cost": HOLDING_COST, "shortage_cost": SHORTAGE_COST}
        if method == "cost"
        else {"service_level": CRITICAL_FRACTILE}
    )
    return [
        StockPosition(
            series_id=series_id,
            on_hand=float(row["End Inventory"]),
            lead_time=LEAD_TIME,
            review_period=REVIEW_PERIOD,
            on_order=((1, float(row["In Transit W+1"])), (2, float(row["In Transit W+2"]))),
            lost_sales=True,
            **costs,
        )
        for series_id, row in zip(series_ids(state.index), state.to_dict("records"), strict=True)
    ]


def orders_from(output: Paths, state: pd.DataFrame, method: Method) -> pd.Series:
    """Whole-number orders in the row order of ``state``; a series the engine could not forecast (no
    positive sales yet) orders nothing."""
    ids = series_ids(state.index)
    known = ids.isin(output.series_index)
    quantity = np.zeros(len(ids))
    if known.any():
        table = recommend(output.sample_paths, output.series_index, positions(state.loc[known], method))
        quantity[known] = table["order_qty"].to_numpy(dtype="float64")
    return pd.Series(np.rint(quantity).astype(int), index=state.index, name="Orders")


class EnginePolicy:
    """A ``vn2_play`` policy: ``policy(sales, in_stock, master, state) -> orders``. Sample paths are cached
    per last sales week, so several methods can share one forecast of the same information."""

    def __init__(self, variant: Variant, method: Method, cache: dict[tuple[str, str], Paths]) -> None:
        self.variant = variant
        self.method = method
        self.cache = cache

    def __call__(
        self, sales: pd.DataFrame, in_stock: pd.DataFrame, master: pd.DataFrame, state: pd.DataFrame
    ) -> pd.Series:
        key = (self.variant.name, str(sales.columns[-1]))
        if key not in self.cache:
            self.cache[key] = demand_paths(sales, in_stock, self.variant)
        return orders_from(self.cache[key], state, self.method)


def frozen_policy() -> Policy:
    """The policy written by ``freeze``, for ``vn2_policy.py`` and the final stage."""
    if not FROZEN.exists():
        raise SystemExit(f"{FROZEN} is missing: run the dev and freeze stages first")
    variant, method = split_candidate(json.loads(FROZEN.read_text())["candidate"])
    return EnginePolicy(variant, method, {})


# --- replays -------------------------------------------------------------------------------------------


def costs_frame(states: Sequence[pd.DataFrame], candidate: str) -> pd.DataFrame:
    """Per series and week (1..n): the costs and flows of an official replay's state tables."""
    frames = []
    for week, state in enumerate(states[1:], start=1):
        frames.append(
            pd.DataFrame(
                {
                    "candidate": candidate,
                    "week": week,
                    SERIES: series_ids(state.index),
                    "holding": state["Holding Cost"].to_numpy(dtype="float64"),
                    "shortage": state["Shortage Cost"].to_numpy(dtype="float64"),
                    "sales": state["Sales"].to_numpy(dtype="float64"),
                    "missed": state["Missed Sales"].to_numpy(dtype="float64"),
                    "end_inventory": state["End Inventory"].to_numpy(dtype="float64"),
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def dev_inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Week-0 sales (2021-04-12 to 2024-04-08), their in-stock flags, the master and the dev initial state."""
    sim = official("vn2_simulate")
    sales = sim.read_table(sim.sales_file(0))
    in_stock = sim.read_table(RAW / "Data" / "Week 0 - In Stock.csv")[sales.columns]
    master = sim.read_table(RAW / "Data" / "Week 0 - Master.csv")
    initial = sim.read_table(RAW / "Data" / "Week 0 - 2024-04-08 - Initial State.csv")

    def mean13(end: pd.Timestamp) -> pd.Series:
        weeks = [c for c in sales.columns if end - pd.Timedelta(weeks=12) <= pd.Timestamp(c) <= end]
        level: pd.Series = sales[weeks].mean(axis=1)
        return level

    official_level = float(mean13(WEEK_0).sum())
    level = mean13(DEV_START)
    state = initial.copy()
    for column in state.columns:
        state[column] = 0
    for column in STATE_COLUMNS:
        state[column] = np.rint(level * float(initial[column].sum()) / official_level).astype(int)
    return sales, in_stock, master, state


def dev_week(week: int) -> str:
    return (DEV_START + pd.Timedelta(weeks=week)).strftime("%Y-%m-%d")


def dev_replay(policies: Mapping[str, Policy]) -> pd.DataFrame:
    """Play the dev weeks with each policy in lockstep (official ``play_week`` arithmetic)."""
    sim = official("vn2_simulate")
    sales, in_stock, master, initial = dev_inputs()
    states = {name: [initial] for name in policies}
    for week in range(1, DEV_WEEKS + 1):
        known = [c for c in sales.columns if pd.Timestamp(c) <= pd.Timestamp(dev_week(week - 1))]
        for name, policy in policies.items():
            if week <= DEV_ORDERS:
                raw = policy(
                    sales[known].copy(), in_stock[known].copy(), master.copy(), states[name][-1].copy()
                )
                order = sim.check_order(raw, sales.index, f"{name} order {week}")
            else:
                order = pd.Series(0, index=sales.index, name="Orders")
            states[name].append(sim.play_week(states[name][-1], sales[dev_week(week)], order))
        print(f"  dev week {week} ({dev_week(week)}) done", flush=True)
    return pd.concat([costs_frame(s, name) for name, s in states.items()], ignore_index=True)


def run_dev(names: Sequence[str]) -> None:
    """Replay each forecast variant (both methods share its forecasts) and the benchmark; cached."""
    CACHE.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = CACHE / f"dev__{name}.parquet"
        if path.exists():
            print(f"{name}: cached", flush=True)
            continue
        if name == BENCHMARK:
            policies: dict[str, Policy] = {BENCHMARK: official("vn2_benchmark").policy}
        else:
            variant = next(v for v in VARIANTS if v.name == name)
            shared: dict[tuple[str, str], Paths] = {}
            policies = {f"{name}-{m}": EnginePolicy(variant, m, shared) for m in METHODS}
        print(f"{name}: replaying {DEV_WEEKS} dev weeks", flush=True)
        with timed() as clock:
            frame = dev_replay(policies)
        frame.to_parquet(path, index=False)
        path.with_suffix(".json").write_text(json.dumps(clock) + "\n")
        print(f"{name}: {clock['seconds']} s", flush=True)
    missing = [
        n for n in (*(v.name for v in VARIANTS), BENCHMARK) if not (CACHE / f"dev__{n}.parquet").exists()
    ]
    if missing:
        print(f"not summarized yet; still to replay: {missing}", flush=True)
    else:
        summarize_dev()


# --- summaries -----------------------------------------------------------------------------------------


def scored(frame: pd.DataFrame, first_week: int) -> pd.DataFrame:
    return frame.loc[frame["week"] >= first_week]


def per_series_cost(frame: pd.DataFrame) -> pd.Series:
    rows = frame.assign(cost=frame["holding"] + frame["shortage"])
    return rows.groupby(SERIES, sort=True)["cost"].sum()


def total_with_ci(cost: pd.Series, *, seed: int = 0) -> dict[str, float]:
    """Total cost over series with a 95% bootstrap interval (series resampled, the mean times n)."""
    n = len(cost)
    value, low, high = bootstrap_ci(
        np.column_stack([cost.to_numpy(), np.ones(n)]), mean_statistic, n_boot=BOOTSTRAP_RESAMPLES, seed=seed
    )
    return {"value": value * n, "ci_low": low * n, "ci_high": high * n, "n_series": n}


def total_difference(a: pd.Series, b: pd.Series) -> dict[str, float]:
    """``paired_difference`` of per-series costs, scaled from a mean per series to a total."""
    d = paired_difference(a, b)
    n = d["n_series"]
    return {
        "total_difference": d["mean_difference"] * n,
        "ci_low": d["ci_low"] * n,
        "ci_high": d["ci_high"] * n,
        "n_series": n,
    }


def outcome(frame: pd.DataFrame) -> dict[str, Any]:
    cost = per_series_cost(frame)
    weekly = frame.groupby("week", sort=True)[["holding", "shortage"]].sum()
    sales, missed = float(frame["sales"].sum()), float(frame["missed"].sum())
    return {
        "total_cost": total_with_ci(cost),
        "holding_cost": float(frame["holding"].sum()),
        "shortage_cost": float(frame["shortage"].sum()),
        "fill_rate": sales / (sales + missed) if sales + missed > 0 else 1.0,
        "average_end_inventory_per_week": float(frame.groupby("week")["end_inventory"].sum().mean()),
        "weekly": {
            int(str(w)): {"holding": float(r["holding"]), "shortage": float(r["shortage"])}
            for w, r in weekly.iterrows()
        },
    }


def load_dev() -> pd.DataFrame:
    frames = []
    for name in (*(v.name for v in VARIANTS), BENCHMARK):
        path = CACHE / f"dev__{name}.parquet"
        if not path.exists():
            raise SystemExit(f"{path} is missing: run the dev stage for {name}")
        frames.append(pd.read_parquet(path))
    return pd.concat(frames, ignore_index=True)


def factor_comparisons(costs: Mapping[str, pd.Series]) -> dict[str, dict[str, float]]:
    """Paired differences that change one factor and hold the others fixed (where both were replayed),
    and every candidate against the benchmark."""
    out: dict[str, dict[str, float]] = {}

    def compare(name: str, other: str) -> None:
        if other in costs:
            out[f"{name} minus {other}"] = total_difference(costs[name], costs[other])

    for name in CANDIDATES:
        variant, method = split_candidate(name)
        r, c, s = variant.recipe, variant.censoring, variant.seasonality
        if method == "cost":
            compare(name, f"{variant.name}-fractile")
        if c == "impute":
            compare(name, f"{r}-sales-{s}-{method}")
        if s == "pooled":
            compare(name, f"{r}-{c}-none-{method}")
        if r == "vn1":
            compare(name, f"interim-{c}-{s}-{method}")
        compare(name, BENCHMARK)
    return out


def dev_payload() -> dict[str, Any]:
    """The development record (``dev.json`` without its environment), computed from the replay caches."""
    frame = scored(load_dev(), SETUP_WEEKS + 1)
    costs = {str(name): per_series_cost(rows) for name, rows in frame.groupby("candidate", sort=True)}
    results = {str(name): outcome(rows) for name, rows in frame.groupby("candidate", sort=True)}
    timings = {
        name: json.loads((CACHE / f"dev__{name}.json").read_text())
        for name in (*(v.name for v in VARIANTS), BENCHMARK)
    }
    ranking = sorted(CANDIDATES, key=lambda c: results[c]["total_cost"]["value"])
    sales, in_stock, _, initial = dev_inputs()
    flags = to_panel(sales, in_stock, "impute")
    in_dev = flags[PERIOD] > DEV_START
    payload = {
        "description": (
            f"Development replay of {DEV_WEEKS} weeks ({dev_week(1)} to {dev_week(DEV_WEEKS)}), "
            f"orders 1..{DEV_ORDERS}, scored weeks {SETUP_WEEKS + 1}..{DEV_WEEKS}, all 599 series, "
            "official play_week arithmetic, demand = recorded sales."
        ),
        "config": {
            "forecast": {"horizon": CONFIG.horizon, "n_sample_paths": CONFIG.n_sample_paths, "seed": 0},
            "lead_time": LEAD_TIME,
            "review_period": REVIEW_PERIOD,
            "holding_cost": HOLDING_COST,
            "shortage_cost": SHORTAGE_COST,
            "critical_fractile": CRITICAL_FRACTILE,
            "impute_half_width": IMPUTE_HALF_WIDTH,
        },
        "initial_state_units": {c: int(initial[c].sum()) for c in STATE_COLUMNS},
        "out_of_stock_share": {
            "all_history": float((~flags[IN_STOCK]).mean()),
            "dev_weeks": float((~flags.loc[in_dev, IN_STOCK]).mean()),
        },
        "selection_rule": f"lowest total development cost among the {len(CANDIDATES)} engine candidates",
        "ranking": ranking,
        "selected": ranking[0],
        "candidates": results,
        "comparisons": factor_comparisons(costs),
        "timings_seconds": timings,
    }
    return payload


def summarize_dev() -> None:
    payload = dev_payload()
    ranking, results = payload["ranking"], payload["candidates"]
    if FROZEN.exists() and (OUT / "dev.json").exists():
        # The freeze read dev.json: after it the record is write-once. The selection was rewritten once
        # after the final test, with an identical payload (research/results/vn2/record_check.json).
        stored = json.loads((OUT / "dev.json").read_text())
        stored.pop("environment", None)
        if json.loads(json.dumps(payload, default=_json_default)) != stored:
            raise SystemExit("dev.json was frozen with a different payload: not overwriting it")
        print("dev.json unchanged since the freeze: not rewritten", flush=True)
    else:
        write_result("vn2/dev", payload)
    print(
        "dev ranking:", ", ".join(f"{c} {results[c]['total_cost']['value']:.1f}" for c in ranking), flush=True
    )
    print(f"benchmark {results[BENCHMARK]['total_cost']['value']:.1f}", flush=True)


def freeze() -> None:
    dev = json.loads((OUT / "dev.json").read_text())
    selected = dev["selected"]
    variant, method = split_candidate(selected)
    write_result(
        "vn2/frozen_policy",
        {
            "candidate": selected,
            "recipe": recipe_for(variant).to_json(),
            "censoring": variant.censoring,
            "seasonality": variant.seasonality,
            "method": method,
            "forecast_horizon": CONFIG.horizon,
            "rule": dev["selection_rule"],
            "development_total_cost": dev["candidates"][selected]["total_cost"],
            "note": "Frozen from development results only, before any official round was played.",
        },
    )
    print(f"frozen: {selected}", flush=True)


def play_official(policy: Policy, name: str) -> tuple[list[pd.Series], pd.DataFrame, float, pd.DataFrame]:
    """Six official rounds through ``vn2_play.play``; weekly table and score from ``vn2_simulate``."""
    play, sim = official("vn2_play"), official("vn2_simulate")
    orders, states = play.play(policy, sim.load())
    weekly = sim.summarize(states)
    return orders, weekly, float(sim.score(weekly)), costs_frame(states, name)


def run_final() -> None:
    frozen = json.loads(FROZEN.read_text()) if FROZEN.exists() else None
    if frozen is None:
        raise SystemExit(f"{FROZEN} is missing: run the dev and freeze stages first")
    sim = official("vn2_simulate")
    chosen = frozen["candidate"]
    cache: dict[tuple[str, str], Paths] = {}
    played: dict[str, tuple[list[pd.Series], pd.DataFrame, float, pd.DataFrame]] = {}
    timings: dict[str, float] = {}
    for name in (chosen, BENCHMARK, *(c for c in CANDIDATES if c != chosen)):
        if name == BENCHMARK:
            policy: Policy = official("vn2_benchmark").policy
        else:
            variant, method = split_candidate(name)
            policy = EnginePolicy(variant, method, cache)
        with timed() as clock:
            played[name] = play_official(policy, name)
        timings[name] = clock["seconds"]
        print(f"{name}: official score {played[name][2]:,.1f} EUR ({clock['seconds']} s)", flush=True)

    first_scored = max(sim.SETUP) + 1

    def block(name: str) -> dict[str, Any]:
        orders, weekly, value, frame = played[name]
        result = outcome(scored(frame, first_scored))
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

    costs = {name: per_series_cost(scored(p[3], first_scored)) for name, p in played.items()}
    write_result(
        "vn2/final",
        {
            "frozen_candidate": chosen,
            "frozen_policy_written": json.loads(FROZEN.read_text())["environment"]["timestamp"],
            "official": block(chosen),
            "benchmark_reproduced": block(BENCHMARK),
            "leaderboard": LEADERBOARD,
            "h5_holds": played[chosen][2] < LEADERBOARD["benchmark (26th)"],
            "frozen_minus_benchmark_paired": total_difference(costs[chosen], costs[BENCHMARK]),
            "post_freeze_all_candidates": {
                name: block(name)
                | {"minus_benchmark_paired": total_difference(costs[name], costs[BENCHMARK])}
                for name in CANDIDATES
            },
            "timings_seconds": timings,
        },
    )
    write_summary()


# --- report ----------------------------------------------------------------------------------------------


def money(value: float) -> str:
    return f"{value:,.1f}"


def with_ci(d: Mapping[str, float], key: str = "value") -> str:
    return f"{money(d[key])} [{money(d['ci_low'])}, {money(d['ci_high'])}]"


def figures(dev: Mapping[str, Any], final: Mapping[str, Any] | None) -> None:
    blue, orange, grey = "#257de0", "#f47230", "#999999"
    names = [*dev["ranking"], BENCHMARK][::-1]
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    for i, name in enumerate(names):
        d = dev["candidates"][name]["total_cost"]
        color = grey if name == BENCHMARK else blue
        ax.plot([d["ci_low"], d["ci_high"]], [i, i], color=color, linewidth=2)
        ax.plot(d["value"], i, "o", color=color, markersize=7, markeredgecolor="white")
    ax.set_yticks(range(len(names)), names)
    ax.set_xlabel("Development cost, weeks 3-26 (EUR, 95% bootstrap interval over series)")
    ax.set_title("VN2 development replay: total cost per candidate", loc="left", fontsize=11)
    ax.grid(axis="x", color="#e5e5e5", linewidth=0.8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "dev_cost.png", dpi=150)
    plt.close(fig)

    if final is None:
        return
    weeks = list(range(1, 9))
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), sharey=True)
    for ax, kind in zip(axes, ("holding", "shortage"), strict=True):
        for label, block, color in (
            (f"Almanac ({final['frozen_candidate']})", final["official"], blue),
            ("Benchmark", final["benchmark_reproduced"], orange),
        ):
            values = [block["weekly"][str(w)][kind] for w in weeks]
            ax.plot(
                weeks,
                values,
                "-o",
                color=color,
                linewidth=2,
                markersize=6,
                markeredgecolor="white",
                label=label,
            )
        ax.axvspan(0.6, 2.5, color="#f2f2f2", zorder=0)
        ax.text(1.55, ax.get_ylim()[1] * 0.97, "setup", ha="center", va="top", fontsize=8, color="#666666")
        ax.set_title(f"{kind.capitalize()} cost per week (EUR)", loc="left", fontsize=10)
        ax.set_xticks(weeks)
        ax.set_xlabel("Week")
        ax.grid(axis="y", color="#e5e5e5", linewidth=0.8)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "final_weekly.png", dpi=150)
    plt.close(fig)


def reading(dev: Mapping[str, Any], final: Mapping[str, Any] | None) -> list[str]:
    """What the tables say, with the numbers they rest on."""
    comparisons = dev["comparisons"]

    def diff(a: str, b: str) -> str:
        return with_ci(comparisons[f"{a} minus {b}"], "total_difference") + " EUR"

    selected = dev["selected"]
    twin = f"{selected.rpartition('-')[0]}-fractile"
    censored = dev["out_of_stock_share"]
    lines = [
        "## Reading the results",
        "",
        "- Pooled seasonality is the factor that matters on development: vn1-sales-pooled-cost minus "
        f"vn1-sales-none-cost = {diff('vn1-sales-pooled-cost', 'vn1-sales-none-cost')}. Without it the "
        "recipe misses the November-December peaks and the 3-step residual pools replay peak errors in "
        "January, so stock piles up (average end stock "
        f"{dev['candidates']['vn1-sales-none-cost']['average_end_inventory_per_week']:,.0f} units against "
        f"{dev['candidates']['vn1-sales-pooled-cost']['average_end_inventory_per_week']:,.0f}).",
        f"- The cost method beats the critical-fractile quantile in every pairing, e.g. {selected} minus "
        f"{twin} = {diff(selected, twin)}.",
        "- With pooled seasonality neither the censoring treatment nor the recipe changes development cost "
        "reliably: impute minus sales (vn1, cost) = "
        f"{diff('vn1-impute-pooled-cost', 'vn1-sales-pooled-cost')}; VN1 minus interim recipe (sales, cost) "
        "= "
        f"{diff('vn1-sales-pooled-cost', 'interim-sales-pooled-cost')}."
        " The choice among the four pooled cost candidates is close to a tie; the rule took the lowest point "
        "estimate. Imputation helps only without seasonality: vn1-impute-none-cost minus vn1-sales-none-cost "
        f"= {diff('vn1-impute-none-cost', 'vn1-sales-none-cost')}. Only {censored['dev_weeks']:.1%} of the "
        f"development series-weeks are flagged out of stock ({censored['all_history']:.1%} of all history to "
        "2024-04-08), which limits what a censoring treatment can change.",
        f"- On development the frozen policy is not reliably better than the benchmark: {selected} minus "
        f"benchmark = {diff(selected, BENCHMARK)} over 24 weeks.",
    ]
    if final is not None:
        score = final["official"]["official_score"]
        paired = with_ci(final["frozen_minus_benchmark_paired"], "total_difference")
        lines += [
            f"- On the six official rounds it is: {paired} EUR, a score of {money(score)} against 4,334.0, "
            f"still {money(score - LEADERBOARD['5th'])} EUR above 5th place. The test weeks (mid-April to "
            "early June) hold no peak like November-December, a plausible (untested) reason why even the "
            "variants without seasonality beat the benchmark there (post-freeze table).",
        ]
    lines += [
        "- Caveats: the development initial state is constructed (13-week mean sales times the official "
        "initial state's ratios); development demand is recorded sales, which understate demand in the "
        "flagged weeks exactly as the official simulator does; one development window of 24 scored weeks.",
    ]
    return lines


def optional_result(name: str) -> dict[str, Any] | None:
    path = OUT / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else None


def verdict(d: Mapping[str, float]) -> str:
    if d["ci_low"] > 0:
        return "reliably higher"
    if d["ci_high"] < 0:
        return "reliably lower"
    return "not reliably different"


def provenance(dev: Mapping[str, Any], final: Mapping[str, Any] | None) -> list[str]:
    """Which configuration and engine produced each VN2 number in this summary."""
    engine = dev["environment"].get("engine_version", "1.0.0")
    commit = dev["environment"]["git_commit"]
    frozen = json.loads(FROZEN.read_text()) if FROZEN.exists() else None
    recheck = optional_result("engine_1_1_0_recheck")
    production = optional_result("production_config_check")
    lines = [
        "## Which configuration produced which number",
        "",
        "Every engine policy below uses `lost_sales=True`, lead time 2 and review period 1. Only the row "
        "marked **the production configuration** is what production runs (engine 1.1.0 defaults); the row "
        "after it orders from the same paths with a method the product does not offer. Every pre-registered "
        f"and development number is engine {engine} (git {commit}), before the 1.1.0 freeze.",
        "",
        "| Number | Policy | Engine | Status |",
        "|---|---|---|---|",
    ]
    if final is not None and frozen is not None:
        lines.append(
            f"| Official {money(final['official']['official_score'])} EUR | `{frozen['candidate']}`: interim "
            f"recipe (AutoETS / TSB / MA13), {frozen['seasonality']} seasonality around `forecast()`, "
            f"{frozen['censoring']} as demand (no in-stock flags), horizon {frozen['forecast_horizon']}, "
            f"{frozen['method']} method | {engine} | pre-registered H5 result (frozen before the test) |"
        )
        lines.append(
            f"| Post-freeze table (official rounds) | the 12 research candidates (recipe x censoring x "
            f"seasonality x method), horizon {CONFIG.horizon} | {engine} | post-freeze, used for no choice |"
        )
    lines.append(f"| Development table | the same 12 candidates | {engine} | every choice made here |")
    if recheck is not None:
        lines.append(
            f"| Official {money(recheck['engine_1_1_0']['official_score'])} EUR | the frozen policy "
            "unchanged "
            f"| {recheck['engine_version']} | post hoc (`engine_1_1_0_recheck.json`) |"
        )
    if production is not None:
        configuration = production["configuration"]
        official = production["official"]["policies"]
        development = production["development"]["candidates"]
        lines += [
            f"| Official {money(official['production-fractile']['official_score'])} EUR; development "
            f"{money(development['production-fractile']['total_cost']['value'])} | **the production "
            "configuration**: `forecast(panel, ForecastConfig())` (production recipe, horizon "
            f"{configuration['forecast_config']['horizon']}, no seasonality, sales as demand with the "
            "in-stock flags), quantile method at service level "
            f"{configuration['positions']['service_level']:.3f} (the critical fractile; production passes "
            f"no costs) | {configuration['engine_version']} | post hoc (`production_config_check.json`) |",
            f"| Official {money(official['production-paths-cost']['official_score'])} EUR; development "
            f"{money(development['production-paths-cost']['total_cost']['value'])} | the production sample "
            "paths with the cost method, which the product does not offer | "
            f"{configuration['engine_version']} | post hoc, comparison only |",
        ]
    return [*lines, ""]


def post_hoc(dev: Mapping[str, Any]) -> list[str]:
    """Sections from the post-hoc result files, when present."""
    lines: list[str] = []
    production = optional_result("production_config_check")
    if production is not None:
        official = production["official"]
        development = production["development"]
        bench = official["policies"][BENCHMARK]["official_score"]
        lines += [
            "## Post hoc: the production configuration (after the final test)",
            "",
            "Written by `research/experiments/vn2_production.py` (`production_config_check.json`); nothing "
            "is chosen from it and the H5 result above stands. Engine "
            f"{production['configuration']['engine_version']}, `forecast(panel, ForecastConfig())` with the "
            "frozen defaults and the production recipe, the panel built as the service builds it, orders "
            "from `recommend` with a service level of 1/1.2 (production never passes costs). Orders under "
            "`orders_production_config/`.",
            "",
            "| Policy (official rounds) | Official score | Minus benchmark, paired [95% CI] | Fill rate | "
            "Avg end stock |",
            "|---|---|---|---|---|",
        ]
        paired = official["paired_total_differences_weeks_3_8"]
        for name, block in official["policies"].items():
            key = f"{name} minus benchmark"
            diff = with_ci(paired[key], "total_difference") if key in paired else "-"
            if name.startswith("interim-sales-pooled-cost"):
                diff = with_ci(final_frozen_minus_benchmark(), "total_difference")
            lines.append(
                f"| {name} | {money(block['official_score'])} | {diff} | {block['fill_rate']:.3f} | "
                f"{block['average_end_inventory_per_week']:,.0f} |"
            )
        lines += ["", f"Benchmark {money(bench)}; leaderboard 1st 3,763.2, 5th 3,824.4.", ""]
        lines += [
            f"- {label}: {with_ci(d, 'total_difference')} EUR ({verdict(d)})." for label, d in paired.items()
        ]
        lines += [
            "",
            "Development replay (the replay above, weeks 3-26; the last three rows are the cached "
            "engine-1.0.0 "
            "replays):",
            "",
            "| Policy | Cost weeks 3-26 [95% CI] | Fill rate | Avg end stock |",
            "|---|---|---|---|",
        ]
        for name, c in development["candidates"].items():
            lines.append(
                f"| {name} | {with_ci(c['total_cost'])} | {c['fill_rate']:.3f} | "
                f"{c['average_end_inventory_per_week']:,.0f} |"
            )
        lines.append("")
        dev_paired = development["paired_total_differences_weeks_3_26"]
        lines += [
            f"- {label}: {with_ci(d, 'total_difference')} EUR ({verdict(d)})."
            for label, d in dev_paired.items()
        ]
        official_gap = paired["production-fractile minus benchmark"]
        dev_gap = dev_paired["production-fractile minus benchmark"]
        beats = official_gap["ci_high"] < 0 and dev_gap["ci_high"] < 0
        stock = official["policies"]["production-fractile"]["average_end_inventory_per_week"]
        bench_stock = official["policies"][BENCHMARK]["average_end_inventory_per_week"]
        cost_gaps = (
            paired["production-paths-cost minus benchmark"],
            dev_paired["production-paths-cost minus benchmark"],
        )
        cost_beats = any(d["ci_high"] < 0 for d in cost_gaps)
        lines += [
            "",
            f"Reading: the production configuration {'beats' if beats else 'does not beat'} the benchmark on "
            f"VN2 (official rounds {with_ci(official_gap, 'total_difference')} EUR, {verdict(official_gap)}; "
            f"development {with_ci(dev_gap, 'total_difference')} EUR, {verdict(dev_gap)}). Its average end "
            f"stock over the official weeks is {stock:,.0f} units against the benchmark's "
            f"{bench_stock:,.0f}. The H5 result above is evidence for the frozen research policy (interim "
            "recipe, pooled seasonality, cost method, engine 1.0.0), not for the configuration that ships. "
            "The cost method on the same paths is cheaper than the service-level quantile on both replays; "
            "against the benchmark "
            f"it is {verdict(cost_gaps[0])} on the official rounds and {verdict(cost_gaps[1])} on development"
            f"{' (better on at least one)' if cost_beats else ''}.",
            "",
        ]
    records = optional_result("record_check")
    if records is not None:
        stamps = records["result_timestamps"]
        caches = records["dev_cache_modified"]
        shift = records["seasonal_factor_shift_at_internal_origins"]
        lines += [
            "## Record integrity: dev.json was rewritten after the final test",
            "",
            f"`dev.json` carries the timestamp {stamps['dev.json']}, later than `final.json` "
            f"({stamps['final.json']}) and `frozen_policy.json` ({stamps['frozen_policy.json']}). "
            "`vn2.py dev` "
            "was run again after the final test: with every variant cached, `run_dev` skips the replays and "
            "`summarize_dev` rewrote `dev.json` from the caches, and `write_result` stamps a new environment "
            "(SUMMARY.md and the figures were regenerated at the same minute, file times in "
            "`record_check.json`). The rewrite changed nothing else: the last dev cache was written at "
            f"{max(caches.values())}, before the freeze; recomputing the record from the caches gives the "
            f"same payload ({records['dev_json_payload_equals_recomputation_from_caches']}); its selection "
            f"`{records['dev_json_selected']}` is the frozen candidate, and the development cost "
            "`frozen_policy.json` recorded equals it "
            f"({records['frozen_development_total_cost_equals_dev_json']}). SHA-256 of dev.json: "
            f"`{records['dev_json_sha256']}`. Since then `summarize_dev` does not "
            "rewrite `dev.json` once `frozen_policy.json` exists (it stops if the payload would differ), and "
            "every result records the engine version.",
            "",
            "## The engine's internal backtest and the round's data",
            "",
            "Each policy is given only the sales up to the week before its order (`vn2_play` passes "
            "`Week k-1 - Sales`; the development replay passes the columns up to dev week k-1), so no week "
            "after a decision reaches it and every score above is out of sample. Inside a round, the "
            "`impute` candidates impute and the `pooled` candidates compute seasonal factors on the whole "
            "round panel before calling `forecast()`, so the engine's internal backtest at T-3, T-7, "
            "T-11 and T-15 fits and scores values transformed with weeks up to T, against ENGINE_SPEC "
            "rule 1. "
            "For the frozen candidate (no imputation) the seasonal factors of the weeks those backtests use "
            f"move by up to {shift['max']:.1%} (mean over weeks at most {shift['largest_mean']:.1%}) when "
            "estimated from the data cut at the internal origin (`record_check.json`). The residual pools, "
            "and so the cost-method orders, may be slightly too confident; the effect on cost was not "
            "measured. No test week enters a decision, so the pre-registered score was not re-run. The "
            "production configuration has no such step: `forecast()` receives the round panel unchanged.",
            "",
        ]
    return lines


def final_frozen_minus_benchmark() -> dict[str, float]:
    final = json.loads((OUT / "final.json").read_text())
    result: dict[str, float] = final["frozen_minus_benchmark_paired"]
    return result


def write_summary() -> None:
    dev = json.loads((OUT / "dev.json").read_text())
    final = json.loads((OUT / "final.json").read_text()) if (OUT / "final.json").exists() else None
    figures(dev, final)
    bench_dev = dev["candidates"][BENCHMARK]
    lines = [
        "# VN2 decision quality (H5)",
        "",
        "Written by `research/experiments/vn2.py`. All 599 Store x Product series (no subsample).",
        "Policy: `engine.pipeline.forecast` (horizon 3, 1,000 sample paths, seed 0) then",
        "`engine.inventory.recommend` with `StockPosition(lost_sales=True, lead_time=2, review_period=1)`,",
        "on hand = End Inventory, on order = In Transit W+1 (week 1) and W+2 (week 2).",
        f"Engine {dev['environment'].get('engine_version', '1.0.0')} for the H5 result, the post-freeze "
        "table and the development replay; the production configuration differs (next section).",
        "",
        *provenance(dev, final),
    ]
    if final is not None:
        o, bench = final["official"], final["benchmark_reproduced"]
        verdict = "holds" if final["h5_holds"] else "is refuted"
        lines += [
            f"## H5 verdict: {verdict}",
            "",
            f"Frozen configuration `{final['frozen_candidate']}`, played through `vn2_play.play` and",
            f"scored by `vn2_simulate`: **official score {money(o['official_score'])} EUR** (weeks 3-8),",
            f"against the benchmark's 4,334.0 (reproduced: {money(bench['official_score'])}).",
            "Leaderboard: 1st 3,763.2, 5th 3,824.4, benchmark 26th.",
            f"Setup (weeks 1-2, the same for every policy): {money(o['setup_cost'])}.",
            f"Paired difference frozen minus benchmark over series (weeks 3-8, EUR, total): "
            f"{with_ci(final['frozen_minus_benchmark_paired'], 'total_difference')}.",
            "",
            "Official weekly costs (EUR):",
            "",
            "| Week | Almanac holding | Almanac shortage | Almanac cost | Bench. holding | Bench. shortage |",
            "|---|---|---|---|---|---|",
        ]
        for w in range(1, 9):
            a, b = o["weekly"][str(w)], bench["weekly"][str(w)]
            note = " (setup)" if w <= SETUP_WEEKS else ""
            cells = [a["holding"], a["shortage"], a["holding"] + a["shortage"], b["holding"], b["shortage"]]
            lines.append(f"| {w}{note} | " + " | ".join(money(v) for v in cells) + " |")
        lines += [
            "",
            f"Fill rate weeks 3-8: Almanac {o['fill_rate']:.3f}, benchmark {bench['fill_rate']:.3f}.",
            f"Units ordered per round: Almanac {o['units_ordered']}, benchmark {bench['units_ordered']}.",
            "",
            "![weekly costs](final_weekly.png)",
            "",
            "### Every candidate on the official rounds (post-freeze, never used for any choice)",
            "",
            "| Candidate | Official score | Minus benchmark, paired [95% CI] | Fill rate |",
            "|---|---|---|---|",
        ]
        for name in sorted(
            CANDIDATES, key=lambda c: final["post_freeze_all_candidates"][c]["official_score"]
        ):
            c = final["post_freeze_all_candidates"][name]
            lines.append(
                f"| {name} | {money(c['official_score'])} | "
                f"{with_ci(c['minus_benchmark_paired'], 'total_difference')} | {c['fill_rate']:.3f} |"
            )
        lines.append("")
    lines += [*reading(dev, final), ""]
    lines += [
        "## Development replay (all choices made here)",
        "",
        dev["description"],
        f"Initial state at dev week 0 (units): {dev['initial_state_units']}.",
        f"Selection rule (fixed before the replay): {dev['selection_rule']}. Selected: `{dev['selected']}`.",
        "",
        "| Candidate | Cost weeks 3-26 [95% CI] | Holding | Shortage | Fill rate | Avg end stock |",
        "|---|---|---|---|---|---|",
    ]
    for name in [*dev["ranking"], BENCHMARK]:
        c = dev["candidates"][name]
        lines.append(
            f"| {name} | {with_ci(c['total_cost'])} | {money(c['holding_cost'])} | "
            f"{money(c['shortage_cost'])} | {c['fill_rate']:.3f} | "
            f"{c['average_end_inventory_per_week']:,.0f} |"
        )
    lines += [
        "",
        f"Benchmark policy on the same replay: {money(bench_dev['total_cost']['value'])}.",
        "",
        "Paired differences (total EUR over weeks 3-26, 95% paired bootstrap interval over series):",
        "",
        "| Comparison | Difference [95% CI] |",
        "|---|---|",
    ]
    for label, d in dev["comparisons"].items():
        lines.append(f"| {label} | {with_ci(d, 'total_difference')} |")
    lines += ["", "![dev cost](dev_cost.png)", ""]
    lines += post_hoc(dev)
    (OUT / "SUMMARY.md").write_text("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("stage", choices=("dev", "freeze", "final", "summary"))
    parser.add_argument(
        "--candidates",
        nargs="+",
        default=[*(v.name for v in VARIANTS), BENCHMARK],
        choices=[*(v.name for v in VARIANTS), BENCHMARK],
        help="forecast variants (and the benchmark) to replay in the dev stage; others must be cached",
    )
    args = parser.parse_args()
    if args.stage == "dev":
        run_dev(args.candidates)
    elif args.stage == "freeze":
        freeze()
    elif args.stage == "final":
        run_final()
    else:
        write_summary()


if __name__ == "__main__":
    main()
