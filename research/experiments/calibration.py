"""Calibration study (PROTOCOL.md H4): out-of-sample coverage of backtest-residual sample paths on VN1.

Development data only: the four VN1 development folds (``research.common.VN1_DEV_FOLDS``, origins 13 weeks
apart) on the fixed class-stratified subsample of 2,500 series (``research.common.vn1_subsample``). Phase 2
is never loaded.

Forecasters (point forecasts the residual paths are built around):

* ``recipe``: the chosen production recipe (``research/results/vn1/recipe.json``) run through
  ``engine.pipeline.RecipeForecaster`` exactly as the pipeline runs it (cached under
  ``research/.cache/calibration``).
* ``interim_recipe`` and ``lightgbm``: the interim recipe and the registry LightGBM, from the per-model
  backtests of ``research/experiments/vn1_dev.py`` (its cache; recomputed if missing), with the
  pipeline's fallback chain.

For each forecaster the residual paths of each test origin come from ``engine.calibration``: scaled error
vectors of the earlier folds are pooled by demand class and drawn around the test forecast. The test
origins are the three folds that have an earlier fold (2023-04-03, 2023-07-03 and phase 1, 2023-10-02).
Because the folds are a full horizon apart, every pool vector ends at or before its test origin.

Coverage is reported for the 50/80/90% central intervals of single weeks (each of the 13 steps; the mean
over steps) and of 4/8/13-week sums, with three tie conventions: the randomized PIT (``observed``, the
engine's figure since this study), ``y <= q`` with closed intervals (``closed``, the engine's previous
figure) and ``y < q`` with open intervals (``open``). Also the Winkler (interval) score and the scaled
quantile loss (SQL), both divided by the series' MASE scale (times k for a k-week sum). Intervals are 95%
bootstrap intervals over series (1,000 resamples); differences are paired (``paired_difference``).

Scale study (review issue c), development folds only. Variants of ``s_i(o)``:

* ``level_floor0.1``: recent 13-week mean, floor 0.1 unit (the engine default before this study);
* ``level_floor1``: the same with a floor of 1 unit;
* ``level_rel0.5``: floor 0.1 and at least half the series' mean demand in the weeks it sold;
* ``naive_mae``: the series' MASE scale (mean absolute week-on-week change since its first sale);
* ``level_floor0.1_cap99``: default scale, scaled errors winsorized at the 99th percentile of the
  absolute pool errors (computed from the pool origins only);
* ``forecast_mean`` (exploratory, added after the first run showed the lower tail missing): the mean point
  forecast of the origin-series pair over the horizon, floor 0.1, so a zero actual maps to an error of
  about -1 forecast level. Not an engine ``ScaleFunction`` (it needs the forecast); outside the rule.

Decision rule, fixed before running: the engine default changes to a variant only if, for the recipe, (1)
its paired single-week SQL difference against ``level_floor0.1`` has a 95% interval entirely below zero
and (2) its mean absolute coverage error (PIT convention; 50/80/90% intervals; single weeks and the three
sums; all series) is not larger. Among variants meeting both, the lowest SQL wins.

Pipeline-like check (review issue a): the production configuration backtests 4 origins 4 weeks apart, so
pool vectors overlap the test weeks. The recipe is also backtested at 2023-07-10, 2023-08-07 and
2023-09-04 (12, 8 and 4 weeks before phase 1), and the phase-1 coverage is computed with the strict rule
(only steps of pool vectors that end by the test origin) and with the previous rule (every earlier origin,
all steps), which lets the scored weeks into their own pools.

Run from the repo root (``PYTHONPATH=backend/src:.``): ``python research/experiments/calibration.py``.
Writes ``research/results/calibration/{calibration.json, SUMMARY.md, coverage_dev.png, scale_study.png}``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from almanac.engine.backtest import run_backtest
from almanac.engine.calibration import (
    ERROR,
    SCALE,
    ScaleFunction,
    coverage_table,
    holdout_forecasts,
    level_scale,
    pit_hits,
    scaled_errors,
)
from almanac.engine.metrics import (
    ORIGIN,
    SCALE_MASE,
    bootstrap_ci,
    interval_score,
    mean_statistic,
    naive_scales,
    scaled_quantile_loss,
)
from almanac.engine.models.base import MEAN
from almanac.engine.models.registry import ModelSettings
from almanac.engine.pipeline import FALLBACK_CHAIN, INTERIM_RECIPE, Recipe, RecipeForecaster
from almanac.engine.types import PERIOD, SERIES, TARGET, ForecastConfig, quantile_column
from research.common import (
    BOOTSTRAP_RESAMPLES,
    HORIZON,
    RESULTS,
    ROOT,
    VN1_DEV_FOLDS,
    VN1_SUBSAMPLE_SIZE,
    load_vn1_development,
    paired_difference,
    timed,
    vn1_subsample,
    write_result,
)
from research.experiments import vn1_dev

CACHE = ROOT / ".cache" / "calibration"
OUT = RESULTS / "calibration"
CONFIG = ForecastConfig()
QUANTILES = CONFIG.quantiles
INTERVALS: tuple[tuple[str, float, float], ...] = (("50", 0.25, 0.75), ("80", 0.1, 0.9), ("90", 0.05, 0.95))
SUMS = (4, 8, 13)
TARGETS = ("weeks", *(f"sum{k}" for k in SUMS))
N_PATHS = CONFIG.n_sample_paths
SEED = 0
MIN_HISTORY = CONFIG.min_history
H4_TOLERANCE = 0.05
DEFAULT_SCALE = "level_floor0.1"
PHASE1 = VN1_DEV_FOLDS[-1].origin
PIPELINE_LIKE_ORIGINS = tuple(PHASE1 - pd.Timedelta(weeks=w) for w in (12, 8, 4))
DEMAND_CLASS = "demand_class"
CLASSES = ("smooth", "erratic", "intermittent", "lumpy", "short")


@dataclass(frozen=True, slots=True)
class ScaleVariant:
    """A scale ``s_i(o)`` and, optionally, a winsorizing quantile of the absolute pool errors.

    ``forecast_floor`` set: the scale is instead the mean point forecast of the origin-series pair over
    the horizon, at least that floor (not expressible as an engine ``ScaleFunction``, which only sees the
    training panel). Such variants are exploratory and outside the decision rule."""

    scale: ScaleFunction
    cap_quantile: float | None = None
    forecast_floor: float | None = None


SCALES: dict[str, ScaleVariant] = {
    "level_floor0.1": ScaleVariant(level_scale),
    "level_floor1": ScaleVariant(partial(level_scale, floor=1.0)),
    "level_rel0.5": ScaleVariant(partial(level_scale, relative_floor=0.5)),
    "naive_mae": ScaleVariant(partial(naive_scales, power=1.0)),
    "level_floor0.1_cap99": ScaleVariant(level_scale, cap_quantile=0.99),
    "forecast_mean": ScaleVariant(level_scale, forecast_floor=0.1),
}


# --- backtests ----------------------------------------------------------------------------------------


def load_recipe() -> tuple[Recipe, str]:
    """The chosen recipe and the vn1_dev name of its LightGBM variant (checked against the registry)."""
    recipe, variant = vn1_dev.load_recipe()
    vn1_dev.check_registry_matches(variant)
    return recipe, variant


def recipe_backtest(panel: pd.DataFrame, recipe: Recipe, origins: Sequence[pd.Timestamp]) -> pd.DataFrame:
    """Backtest rows of the recipe at each origin, as the pipeline produces them (cached per origin)."""
    data = panel[list(vn1_dev.CONTRACT)]
    frames = []
    for origin in origins:
        path = CACHE / f"recipe__{origin.date().isoformat()}.parquet"
        if not path.exists():
            model = RecipeForecaster(
                recipe, ModelSettings(season_length=CONFIG.season_length, n_jobs=1), min_history=MIN_HISTORY
            )
            end = origin + pd.Timedelta(weeks=HORIZON)
            with timed() as clock:
                rows = run_backtest(data.loc[data[PERIOD] <= end], [model], origins=[origin], horizon=HORIZON)
            path.parent.mkdir(parents=True, exist_ok=True)
            rows.to_parquet(path, index=False)
            print(f"  recipe backtest {origin.date()}: {clock['seconds']} s", flush=True)
        frames.append(pd.read_parquet(path))
    return pd.concat(frames, ignore_index=True)


def cached_member_rows(panel: pd.DataFrame, lightgbm: str) -> dict[str, pd.DataFrame]:
    """Interim recipe and LightGBM (vn1_dev variant ``lightgbm``) backtest rows from the vn1_dev per-model
    cache, with the pipeline's fallback chain applied."""
    members = sorted({*INTERIM_RECIPE.model_names(), lightgbm, *FALLBACK_CHAIN})
    for name in members:
        for fold in VN1_DEV_FOLDS:
            vn1_dev.forecast_model(panel, name, fold, force=False)
    frame, _ = vn1_dev.with_fallback(vn1_dev.load_forecasts(members), members)
    frame = frame.merge(
        vn1_dev.origin_classes(panel), on=[ORIGIN, SERIES], how="left", validate="many_to_one"
    )
    classes = frame[DEMAND_CLASS]
    return {
        "interim_recipe": vn1_dev.rows_for(frame, dict(INTERIM_RECIPE.routes), classes),
        "lightgbm": vn1_dev.rows_for(frame, vn1_dev.single(((lightgbm, 1.0),)), classes),
    }


# --- out-of-sample forecasts --------------------------------------------------------------------------


def holdout(
    rows: pd.DataFrame,
    panel: pd.DataFrame,
    variant: ScaleVariant,
    test_origins: Sequence[pd.Timestamp],
    *,
    previous_rule: bool = False,
) -> pd.DataFrame:
    """``engine.calibration.holdout_forecasts`` at each test origin from the origins up to it, with the
    MASE scale of each series at its test origin attached. ``previous_rule`` reproduces the rule before
    this study (every earlier origin, all steps) by moving the pool origins a horizon back in time, which
    only changes which steps are eligible."""
    errors = scaled_errors(rows, panel, min_history=MIN_HISTORY, scale=variant.scale)
    if variant.forecast_floor is not None:
        level = errors.groupby([ORIGIN, SERIES])[MEAN].transform("mean")
        errors[SCALE] = level.clip(lower=variant.forecast_floor)
        errors[ERROR] = (errors[TARGET] - errors[MEAN]) / errors[SCALE]
    scales = rows.groupby([ORIGIN, SERIES])[SCALE_MASE].first()
    frames = []
    for test_origin in test_origins:
        subset = errors.loc[errors[ORIGIN] <= test_origin].copy()
        pool = subset[ORIGIN] < test_origin
        if variant.cap_quantile is not None:
            cap = float(subset.loc[pool, ERROR].abs().quantile(variant.cap_quantile))
            subset[ERROR] = subset[ERROR].clip(-cap, cap)
        if previous_rule:
            subset.loc[pool, ORIGIN] = subset.loc[pool, ORIGIN] - pd.Timedelta(weeks=HORIZON)
        forecasts = holdout_forecasts(
            subset, quantiles=QUANTILES, n_paths=N_PATHS, sum_lengths=SUMS, seed=SEED
        ).assign(**{ORIGIN: test_origin})
        forecasts[SCALE_MASE] = scales.loc[test_origin].reindex(forecasts[SERIES]).to_numpy()
        frames.append(forecasts)
    return pd.concat(frames, ignore_index=True)


def target_of(forecasts: pd.DataFrame) -> pd.Series:
    return pd.Series(
        np.where(forecasts["aggregation"] == "step", "weeks", "sum" + forecasts["k"].astype(str)),
        index=forecasts.index,
    )


def row_scores(forecasts: pd.DataFrame) -> pd.DataFrame:
    """Per forecast row: interval hits in the three tie conventions, scaled Winkler scores and SQL."""
    y = forecasts[TARGET].to_numpy(dtype="float64")
    below, at = forecasts["cdf_below"].to_numpy(), forecasts["cdf_at"].to_numpy()
    k = np.where(forecasts["aggregation"] == "sum", forecasts["k"], 1)
    unit = forecasts[SCALE_MASE].to_numpy(dtype="float64") * k
    scores = pd.DataFrame({SERIES: forecasts[SERIES], DEMAND_CLASS: forecasts[DEMAND_CLASS]})
    scores["target"] = target_of(forecasts)
    scores["k"] = forecasts["k"].to_numpy()
    for q in QUANTILES:
        value = forecasts[quantile_column(q)].to_numpy(dtype="float64")
        scores[f"pit_q{q:g}"] = pit_hits(below, at, q)
        scores[f"closed_q{q:g}"] = (y <= value).astype(float)
    for name, lower, upper in INTERVALS:
        low = forecasts[quantile_column(lower)].to_numpy(dtype="float64")
        high = forecasts[quantile_column(upper)].to_numpy(dtype="float64")
        scores[f"pit_{name}"] = pit_hits(below, at, upper) - pit_hits(below, at, lower)
        scores[f"closed_{name}"] = ((y >= low) & (y <= high)).astype(float)
        scores[f"open_{name}"] = ((y > low) & (y < high)).astype(float)
        alpha = 1.0 - (upper - lower)
        scores[f"winkler_{name}"] = interval_score(y[:, None], low[:, None], high[:, None], alpha) / unit
    qpred = forecasts[[quantile_column(q) for q in QUANTILES]].to_numpy(dtype="float64")
    scores["sql"] = scaled_quantile_loss(y[:, None], qpred[:, None, :], QUANTILES, unit)
    return scores


def on_targets(scores: pd.DataFrame, reference: pd.DataFrame) -> pd.Series:
    """Rows of ``scores`` whose target (kind and k) also appears in ``reference``."""
    keys = set(zip(reference["target"], reference["k"], strict=True))
    return pd.Series(
        [key in keys for key in zip(scores["target"], scores["k"], strict=True)], index=scores.index
    )


def per_series(scores: pd.DataFrame, column: str, target: str) -> pd.Series:
    rows = scores.loc[scores["target"] == target]
    return rows.groupby(SERIES)[column].mean()


def estimate(values: pd.Series) -> dict[str, float]:
    clean = values.dropna().to_numpy(dtype="float64")
    value, low, high = bootstrap_ci(
        np.column_stack([clean, np.ones_like(clean)]), mean_statistic, n_boot=BOOTSTRAP_RESAMPLES, seed=SEED
    )
    return {"value": value, "ci_low": low, "ci_high": high, "n_series": len(clean)}


def summarize(scores: pd.DataFrame) -> dict[str, Any]:
    """Coverage, Winkler and SQL per target with bootstrap intervals over series, for all series and per
    class at the test origin, plus the coverage gap summary used by the decision rule."""

    def block(subset: pd.DataFrame) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for target in TARGETS:
            if not (subset["target"] == target).any():
                continue
            entry: dict[str, Any] = {"sql": estimate(per_series(subset, "sql", target))}
            for name, _, _ in INTERVALS:
                for metric in ("pit", "closed", "open", "winkler"):
                    entry[f"{metric}_{name}"] = estimate(per_series(subset, f"{metric}_{name}", target))
            out[target] = entry
        return out

    quantile_hits = {
        target: {
            f"q{q:g}": {
                "pit": float(group[f"pit_q{q:g}"].mean()),
                "closed": float(group[f"closed_q{q:g}"].mean()),
            }
            for q in QUANTILES
        }
        for target, group in scores.groupby("target", sort=False)
    }

    overall = block(scores)
    gaps = [
        abs(overall[t][f"pit_{name}"]["value"] - float(name) / 100)
        for t in overall
        for name, _, _ in INTERVALS
    ]
    return {
        "overall": overall,
        "by_class": {c: block(g) for c, g in scores.groupby(DEMAND_CLASS, sort=True)},
        "mean_abs_coverage_error": float(np.mean(gaps)),
        "max_abs_coverage_error": float(np.max(gaps)),
        "quantile_hit_rates": quantile_hits,
    }


def step_coverage(forecasts: pd.DataFrame) -> dict[str, dict[str, float]]:
    """PIT coverage of each interval at each single step (all series), from ``engine.coverage_table``."""
    table = coverage_table(forecasts, quantiles=QUANTILES)
    rows = table.loc[(table[DEMAND_CLASS] == "all") & (table["aggregation"] == "step")]
    return {
        f"interval_{name}": {
            str(int(k)): float(v)
            for k, v in rows.loc[rows["kind"] == f"interval_{name}"].set_index("k")["observed"].items()
        }
        for name, _, _ in INTERVALS
    }


def engine_table(forecasts: pd.DataFrame) -> list[dict[str, Any]]:
    """The engine's own coverage table (pooled over test origins), for the record."""
    table = coverage_table(forecasts, quantiles=QUANTILES)
    keep = table["kind"].str.startswith("interval") & (
        (table["aggregation"] == "sum") | (table["k"].isin([1, 4, 8, 13]))
    )
    records: list[dict[str, Any]] = table.loc[keep].to_dict(orient="records")
    return records


# --- study ----------------------------------------------------------------------------------------------


def h4_verdict(summary: Mapping[str, Any]) -> dict[str, Any]:
    """H4: 80% and 90% PIT coverage within 5 points of nominal for single weeks and every sum."""
    checks = {}
    for target, entry in summary["overall"].items():
        for name in ("80", "90"):
            observed = entry[f"pit_{name}"]["value"]
            checks[f"{target}_{name}"] = {
                "observed": observed,
                "nominal": float(name) / 100,
                "gap": observed - float(name) / 100,
                "within": abs(observed - float(name) / 100) <= H4_TOLERANCE,
            }
    return {"holds": all(c["within"] for c in checks.values()), "checks": checks}


def choose_scale(results: Mapping[str, Any], sql_differences: Mapping[str, Any]) -> dict[str, Any]:
    default_gap = results[DEFAULT_SCALE]["mean_abs_coverage_error"]
    eligible = {
        name: diff
        for name, diff in sql_differences.items()
        if SCALES[name].forecast_floor is None
        and diff["ci_high"] < 0
        and results[name]["mean_abs_coverage_error"] <= default_gap
    }
    chosen = min(eligible, key=lambda n: eligible[n]["mean_difference"]) if eligible else DEFAULT_SCALE
    return {
        "rule": "adopt a pre-registered variant only if its paired single-week SQL difference vs "
        "level_floor0.1 has a 95% interval below 0 and its mean absolute coverage error is not larger; "
        "lowest SQL among those",
        "eligible": sorted(eligible),
        "chosen": chosen,
        "change_default": chosen != DEFAULT_SCALE,
    }


def run() -> dict[str, Any]:
    panel = vn1_subsample(load_vn1_development())
    recipe, lightgbm = load_recipe()
    dev_origins = [fold.origin for fold in VN1_DEV_FOLDS]
    test_origins = dev_origins[1:]
    with timed() as clock:
        forecasters = {
            "recipe": recipe_backtest(panel, recipe, dev_origins),
            **cached_member_rows(panel, lightgbm),
        }
    print(f"backtests ready in {clock['seconds']} s", flush=True)

    scale_results: dict[str, Any] = {}
    recipe_scores: dict[str, pd.DataFrame] = {}
    timings: dict[str, float] = {}
    for name, variant in SCALES.items():
        with timed() as clock:
            forecasts = holdout(forecasters["recipe"], panel, variant, test_origins)
            scores = row_scores(forecasts)
        recipe_scores[name] = scores
        scale_results[name] = summarize(scores) | {"step_coverage_pit": step_coverage(forecasts)}
        if name == DEFAULT_SCALE:
            scale_results[name]["engine_coverage_table"] = engine_table(forecasts)
        timings[f"recipe/{name}"] = clock["seconds"]
        print(f"recipe {name}: {clock['seconds']} s", flush=True)

    base = recipe_scores[DEFAULT_SCALE]
    sql_differences = {
        name: paired_difference(per_series(s, "sql", "weeks"), per_series(base, "sql", "weeks"))
        for name, s in recipe_scores.items()
        if name != DEFAULT_SCALE
    }
    sum13_differences = {
        name: paired_difference(per_series(s, "sql", "sum13"), per_series(base, "sql", "sum13"))
        for name, s in recipe_scores.items()
        if name != DEFAULT_SCALE
    }
    decision = choose_scale(scale_results, sql_differences)
    chosen = SCALES[decision["chosen"]]

    others: dict[str, Any] = {}
    for name in ("interim_recipe", "lightgbm"):
        with timed() as clock:
            scores = row_scores(holdout(forecasters[name], panel, chosen, test_origins))
        others[name] = summarize(scores)
        timings[f"{name}/{decision['chosen']}"] = clock["seconds"]
        print(f"{name}: {clock['seconds']} s", flush=True)

    with timed() as clock:
        pipeline_rows = recipe_backtest(panel, recipe, [*PIPELINE_LIKE_ORIGINS, PHASE1])
        strict = row_scores(holdout(pipeline_rows, panel, chosen, [PHASE1]))
        previous = row_scores(holdout(pipeline_rows, panel, chosen, [PHASE1], previous_rule=True))
    timings["pipeline_like"] = clock["seconds"]
    pipeline_like = {
        "origins": [*PIPELINE_LIKE_ORIGINS, PHASE1],
        "strict": summarize(strict),
        "previous_rule": summarize(previous),
        "previous_rule_on_strict_targets": summarize(previous.loc[on_targets(previous, strict)]),
        "strict_targets": [t for t in TARGETS if t in set(strict["target"])],
    }
    final = scale_results[decision["chosen"]]
    return {
        "description": "H4 calibration study on VN1 development folds (phase 2 never loaded)",
        "subsample": f"research.common.vn1_subsample: {VN1_SUBSAMPLE_SIZE} series, seed 0",
        "folds": [{"name": f.name, "origin": f.origin} for f in VN1_DEV_FOLDS],
        "test_origins": test_origins,
        "quantiles": list(QUANTILES),
        "n_paths": N_PATHS,
        "seed": SEED,
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "recipe": recipe.to_json(),
        "scale_variants": {
            n: {"scale": repr(v.scale), "cap_quantile": v.cap_quantile, "forecast_floor": v.forecast_floor}
            for n, v in SCALES.items()
        },
        "recipe_by_scale": scale_results,
        "sql_weeks_minus_default": sql_differences,
        "sql_sum13_minus_default": sum13_differences,
        "scale_decision": decision,
        "other_forecasters": others,
        "pipeline_like": pipeline_like,
        "h4": {
            "configuration": {"forecaster": "recipe", "scale": decision["chosen"], "convention": "PIT"},
            **h4_verdict(final),
            "previous_engine_figure_closed": {
                t: {n: final["overall"][t][f"closed_{n}"]["value"] for n in ("80", "90")}
                for t in final["overall"]
            },
        },
        "timings_seconds": timings,
    }


# --- report ---------------------------------------------------------------------------------------------


def cell(entry: Mapping[str, Any], percent: bool = True) -> str:
    f, digits = (100.0, 1) if percent else (1.0, 3)
    low, high = f * entry["ci_low"], f * entry["ci_high"]
    return f"{f * entry['value']:.{digits}f} [{low:.{digits}f}, {high:.{digits}f}]"


def difference(d: Mapping[str, Any] | None) -> str:
    if d is None:
        return "-"
    return f"{d['mean_difference']:+.3g} [{d['ci_low']:+.3g}, {d['ci_high']:+.3g}]"


def coverage_lines(
    summary: Mapping[str, Any], *, conventions: Sequence[str] = ("pit", "closed", "open")
) -> list[str]:
    head = "| Target | " + " | ".join(f"{c} {n}%" for n, _, _ in INTERVALS for c in conventions) + " |"
    lines = [head, "|" + "---|" * (1 + len(INTERVALS) * len(conventions))]
    for target, entry in summary["overall"].items():
        cells = [cell(entry[f"{c}_{n}"]) for n, _, _ in INTERVALS for c in conventions]
        lines.append(f"| {target} | " + " | ".join(cells) + " |")
    return lines


def class_lines(summary: Mapping[str, Any]) -> list[str]:
    lines = [
        "| Class | n | " + " | ".join(f"{t} 80% / 90%" for t in TARGETS) + " |",
        "|" + "---|" * (2 + len(TARGETS)),
    ]
    for demand_class in CLASSES:
        block = summary["by_class"].get(demand_class)
        if not block:
            continue
        n = block["weeks"]["pit_80"]["n_series"]
        cells = [
            f"{100 * block[t]['pit_80']['value']:.1f} / {100 * block[t]['pit_90']['value']:.1f}"
            if t in block
            else "-"
            for t in TARGETS
        ]
        lines.append(f"| {demand_class} | {n} | " + " | ".join(cells) + " |")
    return lines


def quantile_lines(summary: Mapping[str, Any]) -> list[str]:
    hits = summary["quantile_hit_rates"]
    lines = [
        "| Target | " + " | ".join(f"q{q:g}" for q in QUANTILES) + " |",
        "|" + "---|" * (1 + len(QUANTILES)),
    ]
    for target in TARGETS:
        cells = [
            f"{100 * hits[target][f'q{q:g}']['pit']:.1f} ({100 * hits[target][f'q{q:g}']['closed']:.1f})"
            for q in QUANTILES
        ]
        lines.append(f"| {target} | " + " | ".join(cells) + " |")
    return lines


def write_summary(result: Mapping[str, Any]) -> None:
    scales = result["recipe_by_scale"]
    decision = result["scale_decision"]
    final = scales[decision["chosen"]]
    h4 = result["h4"]
    pl = result["pipeline_like"]
    lines = [
        "# Calibration study (H4)",
        "",
        "Written by `research/experiments/calibration.py`. Development data only: VN1 development folds",
        f"on the fixed class-stratified subsample of {VN1_SUBSAMPLE_SIZE:,} series",
        "(`research.common.vn1_subsample`, seed 0). Test origins 2023-04-03, 2023-07-03 and phase 1",
        "(2023-10-02), each calibrated from the folds before it; the folds are a full 13-week horizon apart,",
        "so every pool vector ends by its test origin. Phase 2 was not loaded.",
        f"{N_PATHS} sample paths per series, seed {SEED}. Coverage in percent; brackets are 95% bootstrap",
        "intervals over series (1,000 resamples), paired for differences. `weeks` is the mean over the 13",
        "single steps; `sumK` the sum of the first K weeks. Conventions: `pit` = randomized PIT (ties at a",
        "quantile, mostly zero demand at a zero quantile, counted in proportion; now the engine's figure),",
        "`closed` = y in [lo, hi] (the engine's figure before this study), `open` = y in (lo, hi).",
        f"Forecaster: the chosen recipe `{json.dumps(result['recipe'])}` run through",
        "`RecipeForecaster`.",
        "",
        f"## H4 verdict: {'holds' if h4['holds'] else 'refuted'} on development data",
        "",
        f"Configuration: chosen recipe, scale `{decision['chosen']}`, PIT convention. H4 requires 80% and",
        "90% coverage within 5 points of nominal for single weeks and multi-week sums.",
        "",
        "| Check | Observed (PIT) | Gap (points) | Within 5 points | Previous figure (closed) |",
        "|---|---|---|---|---|",
    ]
    for key, check in h4["checks"].items():
        target, name = key.rsplit("_", 1)
        closed = h4["previous_engine_figure_closed"][target][name]
        lines.append(
            f"| {key} | {100 * check['observed']:.1f}% | {100 * check['gap']:+.1f} | {check['within']} "
            f"| {100 * closed:.1f}% |"
        )
    lines += [
        "",
        "## Chosen recipe: coverage, all series",
        "",
        *coverage_lines(final),
        "",
        "Quantile hit rates, PIT convention (closed `y <= q` in parentheses); a calibrated forecast has",
        "hit rate equal to q:",
        "",
        *quantile_lines(final),
        "",
        "Winkler score (divided by the MASE scale, times K for sums) and scaled quantile loss:",
        "",
        "| Target | Winkler 50% | Winkler 80% | Winkler 90% | SQL |",
        "|---|---|---|---|---|",
    ]
    for target, entry in final["overall"].items():
        cells = [cell(entry[f"winkler_{n}"], percent=False) for n, _, _ in INTERVALS]
        lines.append(f"| {target} | " + " | ".join(cells) + f" | {cell(entry['sql'], percent=False)} |")
    lines += [
        "",
        "Coverage (PIT) of 80% / 90% intervals per demand class at the test origin:",
        "",
        *class_lines(final),
        "",
        "## Before and after the fixes (chosen recipe)",
        "",
        "Before: closed intervals, every earlier origin pooled, scale `level_floor0.1`. After: PIT",
        f"convention, strict pools, scale `{decision['chosen']}`. On these folds the two pool rules",
        "coincide (origins a horizon apart); the pipeline-like check below isolates the pool rule.",
        "",
        "| Target | 50% before | 50% after | 80% before | 80% after | 90% before | 90% after |",
        "|---|---|---|---|---|---|---|",
    ]
    before = scales[DEFAULT_SCALE]["overall"]
    for target in TARGETS:
        b, a = before[target], final["overall"][target]
        cells = [
            f"{100 * b[f'closed_{n}']['value']:.1f} | {100 * a[f'pit_{n}']['value']:.1f}"
            for n, _, _ in INTERVALS
        ]
        lines.append(f"| {target} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Pool rule in the pipeline's configuration (review issue a)",
        "",
        "Recipe backtested at 2023-07-10, 2023-08-07, 2023-09-04 and phase 1 (4 weeks apart, as with the",
        "default `backtest_step` = 4); coverage at phase 1 only (one origin, so wider intervals). The strict",
        "rule can score only targets whose weeks precede the test origin in some pool vector:",
        f"{', '.join(pl['strict_targets'])}, with single weeks 1-12 (no week 13, no 13-week sum). The",
        "previous rule, shown on the same targets, also pooled the later steps of vectors that cover the",
        "scored weeks.",
        "",
        "| Target | strict 80% | previous 80% | strict 90% | previous 90% |",
        "|---|---|---|---|---|",
    ]
    for target in pl["strict_targets"]:
        s, p = pl["strict"]["overall"][target], pl["previous_rule_on_strict_targets"]["overall"][target]
        cells = [cell(s["pit_80"]), cell(p["pit_80"]), cell(s["pit_90"]), cell(p["pit_90"])]
        lines.append(f"| {target} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Scale study (review issue c)",
        "",
        "Chosen recipe, PIT convention. SQL differences are paired against `level_floor0.1` (negative is",
        "better). Coverage error: mean and max of |coverage - nominal| over the 50/80/90% intervals of",
        "single weeks and the three sums, in points.",
        "",
        "| Scale | Coverage error mean / max | weeks 80% | sum13 80% | SQL weeks | SQL weeks diff "
        "| SQL sum13 diff |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, res in scales.items():
        overall = res["overall"]
        cells = [
            f"{100 * res['mean_abs_coverage_error']:.1f} / {100 * res['max_abs_coverage_error']:.1f}",
            cell(overall["weeks"]["pit_80"]),
            cell(overall["sum13"]["pit_80"]),
            cell(overall["weeks"]["sql"], percent=False),
            difference(result["sql_weeks_minus_default"].get(name)),
            difference(result["sql_sum13_minus_default"].get(name)),
        ]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += [
        "",
        f"Rule (fixed before running): {decision['rule']}.",
        f"Eligible: {', '.join(decision['eligible']) or 'none'}. Decision: `{decision['chosen']}`; engine",
        f"default changed: {decision['change_default']}.",
        "",
        f"## Other forecasters (scale `{decision['chosen']}`, same test origins)",
        "",
    ]
    for name, res in result["other_forecasters"].items():
        lines += [f"### {name}", "", *coverage_lines(res, conventions=("pit", "closed")), ""]
    lines += [
        "Figures: `coverage_dev.png` (coverage against nominal, before and after), `scale_study.png`",
        "(scale variants).",
        "",
    ]
    (OUT / "SUMMARY.md").write_text("\n".join(lines))


def figure_coverage(result: Mapping[str, Any]) -> None:
    final = result["recipe_by_scale"][result["scale_decision"]["chosen"]]["overall"]
    before = result["recipe_by_scale"][DEFAULT_SCALE]["overall"]
    fig, axes = plt.subplots(1, len(TARGETS), figsize=(10, 3.0), sharey=True)
    nominal = [float(n) / 100 for n, _, _ in INTERVALS]
    for ax, target in zip(axes, TARGETS, strict=True):
        ax.plot([0.4, 1.0], [0.4, 1.0], color="#999999", linewidth=1, zorder=1)
        ax.fill_between([0.4, 1.0], [0.35, 0.95], [0.45, 1.05], color="#eeeeee", zorder=0)
        for key, source, color, label in (
            ("closed", before, "#f47230", "before (closed, y <= q)"),
            ("pit", final, "#257de0", "after (randomized PIT)"),
        ):
            values = [source[target][f"{key}_{n}"] for n, _, _ in INTERVALS]
            ax.errorbar(
                nominal,
                [v["value"] for v in values],
                yerr=[
                    [v["value"] - v["ci_low"] for v in values],
                    [v["ci_high"] - v["value"] for v in values],
                ],
                fmt="o-",
                color=color,
                markersize=6,
                linewidth=2,
                markeredgecolor="white",
                label=label,
                zorder=2,
            )
        ax.set_title(target, fontsize=9, loc="left")
        ax.set_xticks(nominal, [f"{n}%" for n, _, _ in INTERVALS], fontsize=8)
        ax.tick_params(labelsize=8)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.grid(color="#e5e5e5", linewidth=0.8)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("Observed coverage", fontsize=9)
    axes[0].legend(frameon=False, fontsize=7, loc="upper left")
    fig.suptitle(
        "VN1 development: interval coverage of the recipe's sample paths (grey band: within 5 points)",
        fontsize=10,
        x=0.01,
        ha="left",
    )
    fig.tight_layout()
    fig.savefig(OUT / "coverage_dev.png", dpi=150)
    plt.close(fig)


def figure_scales(result: Mapping[str, Any]) -> None:
    names = list(result["recipe_by_scale"])
    diffs = result["sql_weeks_minus_default"]
    gaps = [100 * result["recipe_by_scale"][n]["mean_abs_coverage_error"] for n in names]
    fig, (left, right) = plt.subplots(1, 2, figsize=(9, 2.8))
    y = np.arange(len(names))
    left.barh(y, gaps, color="#257de0", height=0.5)
    left.set_yticks(y, names, fontsize=8)
    left.set_xlabel("Mean |coverage - nominal| (points)", fontsize=8)
    left.invert_yaxis()
    for i, name in enumerate(names):
        if name in diffs:
            d = diffs[name]
            right.plot([d["ci_low"], d["ci_high"]], [i, i], color="#257de0", linewidth=2)
            right.plot(d["mean_difference"], i, "o", color="#257de0", markersize=6, markeredgecolor="white")
    right.axvline(0, color="#999999", linewidth=1)
    right.set_yticks(y, [""] * len(names))
    right.set_ylim(left.get_ylim())
    right.set_xlabel("Single-week SQL minus level_floor0.1 (95% CI)", fontsize=8)
    for ax in (left, right):
        ax.tick_params(labelsize=8)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.grid(axis="x", color="#e5e5e5", linewidth=0.8)
        ax.set_axisbelow(True)
    fig.suptitle("VN1 development: residual scale variants (recipe)", fontsize=10, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(OUT / "scale_study.png", dpi=150)
    plt.close(fig)


def main() -> None:
    with timed() as clock:
        result = run()
    result["total_seconds"] = clock["seconds"]
    write_result("calibration/calibration", result)
    figure_coverage(result)
    figure_scales(result)
    write_summary(result)
    print(f"done in {clock['seconds']} s; H4 holds: {result['h4']['holds']}", flush=True)


if __name__ == "__main__":
    main()
