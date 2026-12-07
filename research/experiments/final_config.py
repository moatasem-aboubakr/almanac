"""Final production configuration of the forecasting engine (development data only; PROTOCOL.md rule 2).

VN1 development folds (``research.common.VN1_DEV_FOLDS``) on the fixed class-stratified subsample of 2,500
series (``research.common.vn1_subsample``, seed 0). Phase 2 is never loaded (no ``load_vn1_final``, no
``actuals_phase2``); nothing here touches Online Retail. Intervals are 95% bootstrap intervals over series
(1,000 resamples, seed 0); differences are paired over series.

Stages (run from the repo root with ``PYTHONPATH=backend/src:.``), each written before it was run:

``seasonality`` (writes ``research/results/vn1/seasonality.json``)
    The chosen recipe (``research/results/vn1/recipe.json``) with and without ``research.lib.seasonality``'s
    pooled yearly factors. At each fold the factors come from the training weeks only (``period <=
    origin``); the recipe forecasts the deseasonalized panel and its forecast is multiplied by the factors
    of the 13 forecast weeks. Scored on the original actuals with the original RMSSE/MASE scales. The
    plain recipe is the cached pipeline-identical backtest of ``calibration.py``.
    **Rule (pre-registered):** pooled seasonality is adopted for production only if the paired RMSSE
    difference (seasonal minus plain, per series averaged over the four folds) has a 95% interval entirely
    below 0.

``recalibration`` (writes ``research/results/calibration/recalibration.json``)
    Out-of-sample evaluation exactly as ``calibration.py``: test origins 2023-04-03, 2023-07-03 and
    phase 1 (2023-10-02); the paths at each test origin are drawn from the dev folds before it (same
    pools, seed and metrics: PIT coverage, Winkler and SQL, scaled by the MASE scale). The quantile map at
    a test origin ``T`` (``engine.calibration.fit_quantile_map``) is estimated from PIT rows of strictly
    earlier backtest origins whose scored weeks all precede ``T`` (``holdout_pits``; at each such origin
    the paths come from the origins before it). One extra calibration-only backtest origin, 2022-10-03
    (13 weeks before the first fold), is added so that the first test origin also has a map; it is used
    only as a pool for those PIT rows, never for the test paths, so the "before" numbers reproduce
    ``calibration/SUMMARY.md``. Configurations:

    * ``baseline``: scale ``level_floor0.1``, no cap, no recalibration (SUMMARY.md's figures);
    * ``cap99``: errors capped at the 99th percentile of the absolute pool errors (task 2, adopted as a
      bug fix whatever this stage finds; the production base the recalibration is judged against);
    * ``cap99_recal_pooled``: cap99 + one pooled map for single weeks and one for sums;
    * ``cap99_recal_class``: cap99 + maps per demand class (class at the origin) with the pooled map as
      fallback below 500 rows, single weeks and sums separately;
    * ``cap99_recal_class_stepmap`` (diagnostic, outside the rule): the per-class single-week map also
      applied to sums, to check whether sums need their own map.

    Map settings fixed before running: path-level grid of 1,001 points on [0, 1], ``min_rows`` 500.
    **Rule (pre-registered):** a recalibration candidate (``cap99_recal_pooled``, ``cap99_recal_class``)
    is adopted only if, against ``cap99``, (1) its mean absolute coverage error (PIT convention; 50/80/90%
    intervals; single weeks and the 4/8/13-week sums; all series) is lower and (2) SQL does not get
    reliably worse: for none of the targets (weeks, sum4, sum8, sum13) does the paired SQL difference
    (candidate minus cap99) have a 95% interval entirely above 0. Among candidates meeting both, the one
    with the lower mean absolute coverage error wins; if none, production keeps unmapped quantiles.

``confirm`` (writes ``research/results/vn1/frozen_confirm.json`` and ``research/results/FROZEN_CONFIG.json``)
    The frozen configuration (``engine.pipeline.forecast`` with its defaults) run on each dev fold's
    training weeks, scored on the 13 weeks after it: point metrics, and coverage, Winkler and SQL of the
    published (recalibrated) quantiles and of path sums, against the same pipeline with the 1.0.0
    calibration (no cap, no recalibration). Confirmation only; nothing is chosen here (superseded by
    amendment 1).

Amendment 1 (written after the first ``confirm`` run, before the runs it governs)
    The first confirm run of the adopted ``cap99_recal_class`` gave paired SQL (pipeline frozen minus
    pipeline 1.0.0) weeks +0.0065 [+0.0034, +0.0100], sum4 +0.0040 [+0.0016, +0.0063], sum8 +0.0030
    [+0.0006, +0.0055]: criterion (2) of the rule fails in the production configuration (4 backtest
    origins 4 weeks apart), while the mean absolute coverage error fell from 12.4 to 0.7 points. A
    development-data diagnostic (``recalibration_diagnostic.py``) traced the SQL rise to the upper
    quantiles at fold 2023-01-02 (the map, fitted on October-December 2022 backtest targets, widened the
    upper tail before quiet January-March weeks: q0.95 read at path level 0.971); q0.05, q0.1 and q0.25
    improved at every fold. (The diagnostic first only printed its tables; its numbers, re-run on the same
    cached development backtests, are in ``research/results/calibration/recalibration_diagnostic.json``:
    pooled q0.95 level 0.971 at fold 2023-01-02; scaled pinball change of q0.9 / q0.95 there +0.174 /
    +0.229; q0.05, q0.1 and q0.25 negative at all four folds.) Therefore:

    * the confirmation now also decides: a recalibration variant ships only if it meets the
      pre-registered rule both in the ``recalibration`` stage (against ``cap99``) and in the ``confirm``
      stage (pipeline with the variant against the pipeline with cap99 and no recalibration, same rule);
    * one variant is added, motivated by the premise of the task (lower tail badly under-covered, upper
      quantiles close to nominal): ``cap99_recal_class_lower``, the per-class map applied only to nominal
      levels below 0.5 (q0.05, q0.1, q0.25; a mapped level never exceeds 0.5), every other quantile read
      at its nominal level (``ForecastConfig.recalibrate_below = 0.5``);
    * order: ``cap99_recal_class_lower`` if it passes both stages; otherwise the two-sided winner of the
      recalibration stage if it passes both; otherwise no recalibration.

    Caveat: the lower-tail variant's development results are not independent evidence, because the
    per-quantile breakdown of the diagnostic had been seen when the variant was defined: both its
    confirm-stage SQL and its mean absolute coverage error (0.9 points, ``frozen_confirm.json``
    ``amendment_1``) were measured on the development folds it was chosen on.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from almanac.engine import ENGINE_VERSION
from almanac.engine.calibration import (
    ALL_CLASSES,
    QuantileMap,
    build_pools,
    fit_quantile_map,
    holdout_forecasts,
    holdout_pits,
    level_column,
    level_scale,
    pit_hits,
    sample_paths,
    scaled_errors,
)
from almanac.engine.metrics import (
    ORIGIN,
    SCALE_MASE,
    SCALE_RMSSE,
    bootstrap_ci,
    naive_scales,
)
from almanac.engine.models.base import MEAN, STEP
from almanac.engine.models.registry import ModelSettings
from almanac.engine.pipeline import (
    PRODUCTION_RECIPE,
    Recipe,
    RecipeForecaster,
    forecast,
)
from almanac.engine.types import PERIOD, SERIES, TARGET, ForecastConfig, quantile_column
from research.common import (
    BOOTSTRAP_RESAMPLES,
    HORIZON,
    RESULTS,
    VN1_DEV_FOLDS,
    VN1_SUBSAMPLE_SIZE,
    load_vn1_development,
    paired_difference,
    timed,
    vn1_subsample,
    write_result,
)
from research.experiments import calibration as cal
from research.experiments import vn1_dev
from research.lib.seasonality import (
    deseasonalize,
    pooled_seasonal_factors,
    seasonal_multipliers,
)

CONFIG = ForecastConfig()
QUANTILES = CONFIG.quantiles
MIN_HISTORY = CONFIG.min_history
SEED = 0
DEMAND_CLASS = "demand_class"
CLASSES = ("smooth", "erratic", "intermittent", "lumpy", "short")
DEV_ORIGINS = tuple(fold.origin for fold in VN1_DEV_FOLDS)
TEST_ORIGINS = DEV_ORIGINS[1:]
EXTRA_ORIGIN = DEV_ORIGINS[0] - pd.Timedelta(weeks=HORIZON)  # 2022-10-03, calibration-only
CAP = 0.99
MAP_MIN_ROWS = 500
MAP_GRID = 1001
SEASONALITY_RULE = (
    "adopt pooled seasonality only if the paired RMSSE difference (seasonal minus plain) has a 95% "
    "interval entirely below 0"
)
RECALIBRATION_RULE = (
    "adopt a recalibration candidate only if, against cap99, its mean absolute coverage error (PIT; "
    "50/80/90%; weeks and 4/8/13-week sums; all series) is lower and no target's (weeks, sum4, sum8, "
    "sum13) paired SQL difference has a 95% interval entirely above 0; lowest coverage error among those"
)
CANDIDATES = ("cap99_recal_pooled", "cap99_recal_class")
LOWER_VARIANT = "cap99_recal_class_lower"  # amendment 1
LOWER_CUT = 0.5


def development_panel() -> pd.DataFrame:
    return vn1_subsample(load_vn1_development())[list(vn1_dev.CONTRACT)]


def recipe() -> Recipe:
    chosen, _ = cal.load_recipe()
    if chosen.to_json() != PRODUCTION_RECIPE.to_json():
        raise SystemExit("engine.pipeline.PRODUCTION_RECIPE differs from research/results/vn1/recipe.json")
    return chosen


def paired_vn1(a: pd.DataFrame, b: pd.DataFrame) -> dict[str, float]:
    """VN1 score of ``a`` minus that of ``b`` (pooled totals), with a paired bootstrap over series."""
    keys = [ORIGIN, SERIES, STEP]
    joined = a[[*keys, TARGET, MEAN]].merge(b[[*keys, MEAN]], on=keys, suffixes=("_a", "_b"))
    totals = (
        pd.DataFrame(
            {
                SERIES: joined[SERIES],
                "abs_a": (joined["mean_a"] - joined[TARGET]).abs(),
                "e_a": joined["mean_a"] - joined[TARGET],
                "abs_b": (joined["mean_b"] - joined[TARGET]).abs(),
                "e_b": joined["mean_b"] - joined[TARGET],
                "y": joined[TARGET],
            }
        )
        .groupby(SERIES)[["abs_a", "e_a", "abs_b", "e_b", "y"]]
        .sum()
    )

    def statistic(sums: np.ndarray) -> np.ndarray:
        s = sums
        result: np.ndarray = (s[..., 0] + np.abs(s[..., 1]) - s[..., 2] - np.abs(s[..., 3])) / s[..., 4]
        return result

    value, low, high = bootstrap_ci(
        totals.to_numpy(dtype="float64"),
        statistic,
        n_boot=BOOTSTRAP_RESAMPLES,
        seed=SEED,
    )
    return {
        "mean_difference": value,
        "ci_low": low,
        "ci_high": high,
        "n_series": len(totals),
    }


# --- seasonality ------------------------------------------------------------------------------------------


def seasonal_rows(
    panel: pd.DataFrame, chosen: Recipe, plain: pd.DataFrame
) -> tuple[pd.DataFrame, dict[str, Any]]:
    frames, factors_used = [], {}
    for origin in DEV_ORIGINS:
        train = panel.loc[panel[PERIOD] <= origin]
        factors = pooled_seasonal_factors(train)
        model = RecipeForecaster(
            chosen,
            ModelSettings(season_length=CONFIG.season_length, n_jobs=1),
            min_history=MIN_HISTORY,
        )
        predicted = model.fit(deseasonalize(train, factors)).predict(HORIZON)
        multipliers = seasonal_multipliers(origin, HORIZON, factors)
        predicted[MEAN] = predicted[MEAN].to_numpy() * multipliers[predicted[STEP].to_numpy() - 1]
        base = plain.loc[plain[ORIGIN] == origin].drop(columns=[MEAN])
        frames.append(base.merge(predicted[[SERIES, STEP, MEAN]], on=[SERIES, STEP], how="left"))
        factors_used[origin.date().isoformat()] = {
            "multipliers": [round(float(m), 4) for m in multipliers],
            "factor_range": [
                round(float(factors.min()), 4),
                round(float(factors.max()), 4),
            ],
        }
    rows = pd.concat(frames, ignore_index=True)
    assert np.isfinite(rows[MEAN]).all()
    return rows, factors_used


def seasonality_stage() -> dict[str, Any]:
    panel = development_panel()
    chosen = recipe()
    plain = cal.recipe_backtest(panel, chosen, list(DEV_ORIGINS))
    # Sanity: the cached plain backtest is what RecipeForecaster gives now.
    first = DEV_ORIGINS[0]
    model = RecipeForecaster(
        chosen,
        ModelSettings(season_length=CONFIG.season_length, n_jobs=1),
        min_history=MIN_HISTORY,
    )
    again = model.fit(panel.loc[panel[PERIOD] <= first]).predict(HORIZON)
    check = plain.loc[plain[ORIGIN] == first].merge(again, on=[SERIES, STEP], suffixes=("", "_now"))
    cache_gap = float((check[MEAN] - check["mean_now"]).abs().max())
    seasonal, factors_used = seasonal_rows(panel, chosen, plain)
    classes = vn1_dev.origin_classes(panel)
    plain = plain.merge(classes, on=[ORIGIN, SERIES], how="left", validate="many_to_one")
    seasonal = seasonal.merge(classes, on=[ORIGIN, SERIES], how="left", validate="many_to_one")
    rmsse_diff = vn1_dev.compare(seasonal, plain)
    by_class = {
        c: vn1_dev.compare(
            seasonal.loc[seasonal[DEMAND_CLASS] == c],
            plain.loc[plain[DEMAND_CLASS] == c],
        )
        for c in CLASSES
    }
    by_fold = {
        fold.name: vn1_dev.compare(
            seasonal.loc[seasonal[ORIGIN] == fold.origin],
            plain.loc[plain[ORIGIN] == fold.origin],
        )
        for fold in VN1_DEV_FOLDS
    }
    adopted = rmsse_diff["ci_high"] < 0
    return {
        "description": "pooled seasonality around the chosen recipe, VN1 dev folds (phase 2 never loaded)",
        "rule": SEASONALITY_RULE,
        "cache_check_max_abs_difference": cache_gap,
        "plain": vn1_dev.summary(plain),
        "seasonal": vn1_dev.summary(seasonal),
        "rmsse_seasonal_minus_plain": rmsse_diff,
        "vn1_seasonal_minus_plain": paired_vn1(seasonal, plain),
        "rmsse_seasonal_minus_plain_by_class": by_class,
        "rmsse_seasonal_minus_plain_by_fold": by_fold,
        "factors": factors_used,
        "adopted": bool(adopted),
    }


# --- recalibration ----------------------------------------------------------------------------------------


def recal_scores(forecasts: pd.DataFrame) -> pd.DataFrame:
    """``calibration.row_scores`` with PIT hits counted at the level each quantile was read at."""
    scores = cal.row_scores(forecasts)
    if level_column(QUANTILES[0]) not in forecasts.columns:
        return scores
    below, at = forecasts["cdf_below"].to_numpy(), forecasts["cdf_at"].to_numpy()

    def hits(q: float) -> np.ndarray:
        return pit_hits(below, at, forecasts[level_column(q)].to_numpy(dtype="float64"))

    for q in QUANTILES:
        scores[f"pit_q{q:g}"] = hits(q)
    for name, lower, upper in cal.INTERVALS:
        scores[f"pit_{name}"] = hits(upper) - hits(lower)
    return scores


def with_step_map_for_sums(qmap: QuantileMap) -> QuantileMap:
    step = qmap.hit_rates.get("step", {})
    return dataclasses.replace(
        qmap,
        hit_rates={"step": step, "sum": step},
        rows={"step": qmap.rows.get("step", {}), "sum": qmap.rows.get("step", {})},
    )


def mean_over_sum13_paths(
    errors: pd.DataFrame, test_origin: pd.Timestamp, cap: float | None
) -> dict[str, Any]:
    """The product bug of task 2 at one test origin: SKUs whose 13-week path-sum mean exceeds its 95th
    percentile, and the largest ratio of that mean to the point-forecast sum."""
    pool = errors.loc[errors[ORIGIN] < test_origin]
    test = errors.loc[errors[ORIGIN] == test_origin]
    pools = build_pools(pool, horizon=HORIZON, cap_quantile=cap)
    point = test.pivot(index=SERIES, columns=STEP, values=MEAN).reindex(columns=range(1, HORIZON + 1))
    units = test.groupby(SERIES)[["scale", DEMAND_CLASS]].first().reindex(point.index)
    paths = sample_paths(
        point.to_numpy(),
        units["scale"].to_numpy(),
        units[DEMAND_CLASS].tolist(),
        pools,
        n_paths=CONFIG.n_sample_paths,
        rng=np.random.default_rng(SEED),
    )
    sums = paths.sum(axis=2, dtype=np.float64)
    mean, q95 = sums.mean(axis=1), np.quantile(sums, 0.95, axis=1)
    ratio = mean / np.maximum(point.to_numpy().sum(axis=1), 1.0)
    return {
        "cap": pools.cap,
        "series": len(mean),
        "mean_above_q95": int((mean > q95).sum()),
        "max_mean_over_point_sum": float(ratio.max()),
        "p99_mean_over_point_sum": float(np.quantile(ratio, 0.99)),
    }


def recalibration_stage() -> dict[str, Any]:
    panel = development_panel()
    chosen = recipe()
    seasonality = json.loads((RESULTS / "vn1" / "seasonality.json").read_text())
    if seasonality["adopted"]:
        raise SystemExit("seasonality was adopted: evaluate the recalibration on the seasonal recipe")
    rows = cal.recipe_backtest(panel, chosen, [EXTRA_ORIGIN, *DEV_ORIGINS])
    errors = scaled_errors(rows, panel, min_history=MIN_HISTORY, scale=level_scale)
    mase = rows.groupby([ORIGIN, SERIES])[SCALE_MASE].first()
    dev_errors = errors.loc[errors[ORIGIN] >= DEV_ORIGINS[0]]

    configs: dict[str, list[pd.DataFrame]] = {
        name: []
        for name in (
            "baseline",
            "cap99",
            "cap99_recal_pooled",
            "cap99_recal_class",
            "cap99_recal_class_stepmap",
            LOWER_VARIANT,
        )
    }
    maps: dict[str, Any] = {}
    for test_origin in TEST_ORIGINS:
        test_errors = dev_errors.loc[dev_errors[ORIGIN] <= test_origin]
        pits = holdout_pits(
            errors.loc[errors[ORIGIN] < test_origin],
            n_paths=CONFIG.n_sample_paths,
            sum_lengths=cal.SUMS,
            seed=SEED,
            cap_quantile=CAP,
        )
        pooled = fit_quantile_map(
            pits,
            before=test_origin,
            by_class=False,
            min_rows=MAP_MIN_ROWS,
            grid_size=MAP_GRID,
        )
        by_class = fit_quantile_map(
            pits,
            before=test_origin,
            by_class=True,
            min_rows=MAP_MIN_ROWS,
            grid_size=MAP_GRID,
        )
        maps[test_origin.date().isoformat()] = {
            "pit_origins": sorted({o.date().isoformat() for o in pd.to_datetime(pits[ORIGIN])}),
            "pooled": pooled.to_json(QUANTILES),
            "by_class": by_class.to_json(QUANTILES),
        }
        settings: dict[str, tuple[float | None, QuantileMap | None]] = {
            "baseline": (None, None),
            "cap99": (CAP, None),
            "cap99_recal_pooled": (CAP, pooled),
            "cap99_recal_class": (CAP, by_class),
            "cap99_recal_class_stepmap": (CAP, with_step_map_for_sums(by_class)),
            LOWER_VARIANT: (CAP, dataclasses.replace(by_class, mapped_below=LOWER_CUT)),
        }
        for name, (cap, qmap) in settings.items():
            forecasts = holdout_forecasts(
                test_errors,
                quantiles=QUANTILES,
                n_paths=CONFIG.n_sample_paths,
                sum_lengths=cal.SUMS,
                seed=SEED,
                cap_quantile=cap,
                quantile_map=qmap,
            ).assign(**{ORIGIN: test_origin})
            forecasts[SCALE_MASE] = mase.loc[test_origin].reindex(forecasts[SERIES]).to_numpy()
            configs[name].append(forecasts)
        print(f"  test origin {test_origin.date()} done", flush=True)

    scores = {name: recal_scores(pd.concat(frames, ignore_index=True)) for name, frames in configs.items()}
    results = {name: cal.summarize(s) for name, s in scores.items()}

    def sql_diffs(a: str, b: str) -> dict[str, Any]:
        return {
            t: paired_difference(cal.per_series(scores[a], "sql", t), cal.per_series(scores[b], "sql", t))
            for t in cal.TARGETS
        }

    def coverage_diffs(a: str, b: str) -> dict[str, Any]:
        """Paired differences of |coverage - nominal| per series would mix signs; report the per-target
        coverage differences instead (after minus before), PIT convention."""
        return {
            f"{t}_{n}": paired_difference(
                cal.per_series(scores[a], f"pit_{n}", t),
                cal.per_series(scores[b], f"pit_{n}", t),
            )
            for t in cal.TARGETS
            for n, _, _ in cal.INTERVALS
        }

    comparisons = {
        "cap99_vs_baseline": {
            "sql": sql_diffs("cap99", "baseline"),
            "coverage": coverage_diffs("cap99", "baseline"),
        },
        **{
            f"{c}_vs_cap99": {
                "sql": sql_diffs(c, "cap99"),
                "coverage": coverage_diffs(c, "cap99"),
            }
            for c in (*CANDIDATES, "cap99_recal_class_stepmap", LOWER_VARIANT)
        },
        "cap99_recal_class_vs_baseline": {
            "sql": sql_diffs("cap99_recal_class", "baseline"),
            "coverage": coverage_diffs("cap99_recal_class", "baseline"),
        },
        "cap99_recal_class_stepmap_vs_cap99_recal_class": {
            "sql": sql_diffs("cap99_recal_class_stepmap", "cap99_recal_class"),
            "coverage": coverage_diffs("cap99_recal_class_stepmap", "cap99_recal_class"),
        },
    }
    base_gap = results["cap99"]["mean_abs_coverage_error"]
    checks = {}
    for c in (*CANDIDATES, LOWER_VARIANT):
        diffs = comparisons[f"{c}_vs_cap99"]["sql"]
        gap = results[c]["mean_abs_coverage_error"]
        checks[c] = {
            "mean_abs_coverage_error": gap,
            "coverage_error_falls": gap < base_gap,
            "sql_reliably_worse_on": [t for t, d in diffs.items() if d["ci_low"] > 0],
        }
        checks[c]["passes"] = checks[c]["coverage_error_falls"] and not checks[c]["sql_reliably_worse_on"]
    passing = [c for c in CANDIDATES if checks[c]["passes"]]
    chosen_variant = min(passing, key=lambda c: checks[c]["mean_abs_coverage_error"]) if passing else None
    bug = {
        "baseline": mean_over_sum13_paths(dev_errors, TEST_ORIGINS[-1], None),
        "cap99": mean_over_sum13_paths(dev_errors, TEST_ORIGINS[-1], CAP),
    }
    return {
        "description": "quantile-level recalibration and residual cap, VN1 dev folds (phase 2 never loaded)",
        "subsample": f"research.common.vn1_subsample: {VN1_SUBSAMPLE_SIZE} series, seed 0",
        "test_origins": list(TEST_ORIGINS),
        "extra_calibration_origin": EXTRA_ORIGIN,
        "cap_quantile": CAP,
        "map_settings": {"min_rows": MAP_MIN_ROWS, "grid_size": MAP_GRID},
        "rule": RECALIBRATION_RULE,
        "results": results,
        "comparisons": comparisons,
        "maps": maps,
        "decision": {
            "checks": checks,
            "baseline_for_rule": "cap99",
            "cap99_gap": base_gap,
            "adopted": chosen_variant,
            "amendment_1_lower_variant_passes": checks[LOWER_VARIANT]["passes"],
        },
        "product_bug_phase1_sum13": bug,
        "reproduces_summary": {
            "baseline_weeks_pit_80": results["baseline"]["overall"]["weeks"]["pit_80"]["value"],
            "cap99_sql_sum13": results["cap99"]["overall"]["sum13"]["sql"]["value"],
        },
    }


# --- confirmation -----------------------------------------------------------------------------------------


def pipeline_scores(
    output: Any, actual: pd.DataFrame, train: pd.DataFrame, recalibrated: bool
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Point rows for ``evaluate`` and per-target scores (as ``calibration.row_scores``) of one pipeline
    forecast against the 13 weeks after its origin."""
    origin = train[PERIOD].max()
    index = output.series_index
    y = (
        actual.assign(**{STEP: ((actual[PERIOD] - origin) // pd.Timedelta(weeks=1)).astype(int)})
        .pivot(index=SERIES, columns=STEP, values=TARGET)
        .reindex(index=index, columns=range(1, HORIZON + 1))
        .to_numpy(dtype="float64")
    )
    keep = np.isfinite(y).all(axis=1)
    frame = output.forecasts
    scales = pd.DataFrame(
        {
            SCALE_MASE: naive_scales(train, power=1.0),
            SCALE_RMSSE: naive_scales(train, power=2.0),
        }
    )
    points = frame.assign(**{TARGET: y.ravel(), ORIGIN: origin}).join(scales, on=SERIES)
    points = points.loc[np.repeat(keep, HORIZON)]

    report = output.report["calibration"]
    classes = output.series_report.set_index(SERIES).loc[index, DEMAND_CLASS].astype(str).to_numpy()
    paths = output.sample_paths.astype(np.float64)
    levels_json = (report.get("recalibration") or {}).get("levels", {}) if recalibrated else {}

    def levels_for(aggregation: str) -> np.ndarray:
        curves = levels_json.get(aggregation, {})
        out = np.empty((len(index), len(QUANTILES)))
        for i, c in enumerate(classes):
            entry = curves.get(c) or curves.get(ALL_CLASSES)
            out[i] = [entry[quantile_column(q)] for q in QUANTILES] if entry else QUANTILES
        return out

    step_levels = levels_for("step")
    published = np.stack(
        [frame[quantile_column(q)].to_numpy().reshape(len(index), HORIZON) for q in QUANTILES],
        -1,
    )
    targets: list[tuple[str, int, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = [
        ("step", k, y[:, k - 1], paths[:, :, k - 1], published[:, k - 1, :], step_levels)
        for k in range(1, HORIZON + 1)
    ]
    sum_levels = levels_for("sum")
    for k in cal.SUMS:
        sums = paths[:, :, :k].sum(axis=2)
        values = np.stack([np.quantile(sums[i], sum_levels[i]) for i in range(len(index))])
        targets.append(("sum", k, y[:, :k].sum(axis=1), sums, values, sum_levels))
    frames = []
    mase = scales[SCALE_MASE].reindex(index).to_numpy()
    for aggregation, k, target, target_paths, values, levels in targets:
        part = pd.DataFrame(
            {
                SERIES: index,
                DEMAND_CLASS: classes,
                "aggregation": aggregation,
                "k": k,
                TARGET: target,
                MEAN: 0.0,
                "cdf_below": (target_paths < target[:, None]).mean(axis=1),
                "cdf_at": (target_paths <= target[:, None]).mean(axis=1),
                SCALE_MASE: mase,
            }
        )
        for j, q in enumerate(QUANTILES):
            part[quantile_column(q)] = values[:, j]
            part[level_column(q)] = levels[:, j]
        frames.append(part.loc[keep])
    return points, recal_scores(pd.concat(frames, ignore_index=True))


def confirm_stage() -> dict[str, Any]:
    panel = development_panel()
    chosen = recipe()
    seasonality = json.loads((RESULTS / "vn1" / "seasonality.json").read_text())
    recal = json.loads((RESULTS / "calibration" / "recalibration.json").read_text())
    frozen = ForecastConfig()
    configs = {
        "frozen": frozen,
        "two_sided": dataclasses.replace(frozen, recalibrate_below=1.0),
        "cap99": dataclasses.replace(frozen, recalibrate=False),
        "legacy": dataclasses.replace(frozen, residual_cap_quantile=None, recalibrate=False),
    }
    plain = cal.recipe_backtest(panel, chosen, list(DEV_ORIGINS))
    runs: dict[str, dict[str, list[pd.DataFrame]]] = {name: {"points": [], "scores": []} for name in configs}
    reports: dict[str, Any] = {}
    timings: dict[str, Any] = {}
    for fold in VN1_DEV_FOLDS:
        train = panel.loc[panel[PERIOD] <= fold.origin]
        end = fold.origin + pd.Timedelta(weeks=HORIZON)
        actual = panel.loc[(panel[PERIOD] > fold.origin) & (panel[PERIOD] <= end)]
        for name, config in configs.items():
            with timed() as clock:
                output = forecast(train, config, n_jobs=1)
            points, scores = pipeline_scores(output, actual, train, recalibrated=config.recalibrate)
            runs[name]["points"].append(points)
            runs[name]["scores"].append(scores.assign(**{ORIGIN: fold.origin}))
            timings[f"{name}/{fold.name}"] = clock
            if name == "frozen":
                reports[fold.name] = {
                    "calibration": output.report["calibration"],
                    "models_used": output.report["models_used"],
                    "fallbacks": output.report["fallbacks"],
                    "engine_version": output.report["engine_version"],
                }
            print(f"  {name} {fold.name}: {clock['seconds']} s", flush=True)
    frozen_points = pd.concat(runs["frozen"]["points"], ignore_index=True)
    frozen_points = frozen_points.merge(vn1_dev.origin_classes(panel), on=[ORIGIN, SERIES], how="left")
    check = frozen_points.merge(
        plain[[ORIGIN, SERIES, STEP, MEAN]],
        on=[ORIGIN, SERIES, STEP],
        suffixes=("", "_cached"),
    )
    summaries = {name: cal.summarize(pd.concat(r["scores"], ignore_index=True)) for name, r in runs.items()}
    stacked = {name: pd.concat(r["scores"], ignore_index=True) for name, r in runs.items()}

    def sql(a: str, b: str) -> dict[str, Any]:
        return {
            t: paired_difference(cal.per_series(stacked[a], "sql", t), cal.per_series(stacked[b], "sql", t))
            for t in cal.TARGETS
        }

    sql_differences = {
        "frozen_minus_legacy": sql("frozen", "legacy"),
        "frozen_minus_cap99": sql("frozen", "cap99"),
        "two_sided_minus_cap99": sql("two_sided", "cap99"),
        "two_sided_minus_legacy": sql("two_sided", "legacy"),
        "cap99_minus_legacy": sql("cap99", "legacy"),
    }
    # Amendment 1: the pre-registered rule, applied in the production configuration against cap99.
    base_gap = summaries["cap99"]["mean_abs_coverage_error"]
    checks = {}
    for name in ("frozen", "two_sided"):
        diffs = sql_differences[f"{name}_minus_cap99"]
        gap = summaries[name]["mean_abs_coverage_error"]
        worse = [t for t, d in diffs.items() if d["ci_low"] > 0]
        checks[name] = {
            "mean_abs_coverage_error": gap,
            "coverage_error_falls": gap < base_gap,
            "sql_reliably_worse_on": worse,
            "passes": gap < base_gap and not worse,
        }
    stage = recal["decision"]
    if stage["amendment_1_lower_variant_passes"] and checks["frozen"]["passes"]:
        decision = LOWER_VARIANT
    elif stage["adopted"] == "cap99_recal_class" and checks["two_sided"]["passes"]:
        decision = "cap99_recal_class"
    else:
        decision = "none"
    expected = {LOWER_VARIANT: (True, LOWER_CUT), "cap99_recal_class": (True, 1.0), "none": (False, None)}
    defaults_match = (
        frozen.recalibrate,
        frozen.recalibrate_below if frozen.recalibrate else None,
    ) == expected[decision]
    point = vn1_dev.full_report(frozen_points)
    result = {
        "description": "frozen configuration through engine.pipeline.forecast on the 4 VN1 dev folds",
        "engine_version": ENGINE_VERSION,
        "config": dataclasses.asdict(frozen),
        "point": point,
        "point_matches_cached_recipe_max_abs_difference": float(
            (check[MEAN] - check["mean_cached"]).abs().max()
        ),
        "coverage": summaries,
        "sql_differences": sql_differences,
        "amendment_1": {"checks_vs_cap99": checks, "decision": decision, "defaults_match": defaults_match},
        "reports": reports,
        "timings": timings,
    }
    write_result("vn1/frozen_confirm", result)
    if not defaults_match:
        raise SystemExit(
            f"decision {decision} does not match the ForecastConfig defaults: update them and rerun"
        )
    write_frozen_config(chosen, seasonality, recal, result)
    write_frozen_sections(seasonality, recal, result)
    return result


def write_frozen_config(
    chosen: Recipe,
    seasonality: Mapping[str, Any],
    recal: Mapping[str, Any],
    confirmed: Mapping[str, Any],
) -> None:
    variant = json.loads((RESULTS / "vn1" / "recipe.json").read_text())["lightgbm_variant"]
    config = ForecastConfig()
    amendment = confirmed["amendment_1"]
    body = {
        "engine_version": ENGINE_VERSION,
        "frozen_on": "VN1 development folds only (3 phase-0 origins and phase 1), 2,500-series subsample; "
        "VN2 development replay; no final-test data loaded",
        "description": (
            "engine.pipeline.forecast(panel, ForecastConfig()) with its defaults is the production "
            "configuration: the per-class recipe below; LightGBM = registry 'lightgbm' (Tweedie objective, "
            "price features, no calendar features); residual sample paths with scale level_scale "
            "(13-week mean, floor 0.1 unit), scaled errors capped at the 99th percentile of the pool's "
            "absolute errors; published quantiles below the median (q0.05, q0.1, q0.25) read at "
            "recalibrated path levels estimated out of sample from the backtest origins, per demand class "
            "with a pooled fallback; the median and upper quantiles read at their nominal levels; sample "
            "paths (used for inventory decisions) not recalibrated; no pooled seasonality."
        ),
        "recipe": chosen.to_json(),
        "lightgbm_variant": variant,
        "fallback_chain": ["auto_ets", "ma13", "zero"],
        "scale": {
            "function": "level_scale",
            "window": 13,
            "floor": 0.1,
            "relative_floor": 0.0,
        },
        "residual_cap": {
            "quantile": config.residual_cap_quantile,
            "of": "absolute scaled errors of all vectors in the pool (all classes and steps)",
            "status": "deliberate deviation from the scale rule of calibration/SUMMARY.md, adopted as a bug "
            "fix",
        },
        "recalibration": {
            "enabled": config.recalibrate,
            "by_class": config.recalibration_by_class,
            "min_rows": config.recalibration_min_rows,
            "recalibrate_below": config.recalibrate_below,
            "grid_size": MAP_GRID,
            "targets": "single weeks and multi-week sums mapped separately (the sum map is reported; the "
            "published per-week quantiles use the single-week map)",
            "pit_rows": "holdout_pits over the backtest origins (4 origins, 4 weeks apart): rows whose "
            "scored "
            "weeks end by the forecast origin",
            "rule": RECALIBRATION_RULE,
            "pre_registered_decision": recal["decision"]["adopted"],
            "amendment_1": "two-sided map failed the SQL criterion in the production configuration; the "
            "lower-tail variant is adopted only if it passes the rule in both stages (see final_config.py)",
            "decision": amendment["decision"],
            "checks_production_configuration": amendment["checks_vs_cap99"],
            "mean_abs_coverage_error_dev_test_origins": {
                name: recal["results"][name]["mean_abs_coverage_error"]
                for name in ("baseline", "cap99", *CANDIDATES, LOWER_VARIANT)
            },
        },
        "seasonality": {
            "pooled": bool(seasonality["adopted"]),
            "rule": SEASONALITY_RULE,
            "rmsse_seasonal_minus_plain": seasonality["rmsse_seasonal_minus_plain"],
            "vn1_seasonal_minus_plain": seasonality["vn1_seasonal_minus_plain"],
        },
        "forecast_config": dataclasses.asdict(config),
        "development_evidence": {
            "rmsse": confirmed["point"]["overall"]["rmsse"],
            "vn1": confirmed["point"]["overall"]["vn1"],
            "mean_abs_coverage_error": {
                name: confirmed["coverage"][name]["mean_abs_coverage_error"] for name in confirmed["coverage"]
            },
        },
        "result_files": [
            "research/results/vn1/recipe.json",
            "research/results/vn1/seasonality.json",
            "research/results/calibration/recalibration.json",
            "research/results/vn1/frozen_confirm.json",
        ],
    }
    (RESULTS / "FROZEN_CONFIG.json").write_text(json.dumps(body, indent=2, default=str) + "\n")


# --- summaries -----------------------------------------------------------------------------------------

SECTION = "\n## Frozen configuration"


def pct(entry: Mapping[str, Any]) -> str:
    return cal.cell(entry)


def num(entry: Mapping[str, Any]) -> str:
    return cal.cell(entry, percent=False)


def diff(d: Mapping[str, Any], digits: int = 4) -> str:
    return f"{d['mean_difference']:+.{digits}f} [{d['ci_low']:+.{digits}f}, {d['ci_high']:+.{digits}f}]"


def replace_section(path: Any, lines: Sequence[str]) -> None:
    """Replace (or add) the trailing ``## Frozen configuration`` section of a summary file."""
    text = path.read_text()
    head = text.split(SECTION, 1)[0].rstrip("\n")
    path.write_text(head + "\n" + "\n".join(lines) + "\n")


def write_frozen_sections(
    seasonality: Mapping[str, Any], recal: Mapping[str, Any], confirmed: Mapping[str, Any]
) -> None:
    cov = confirmed["coverage"]
    frozen, legacy = cov["frozen"], cov["legacy"]
    sql = confirmed["sql_differences"]
    point = confirmed["point"]["overall"]
    sd = seasonality["rmsse_seasonal_minus_plain"]
    dev = [
        "",
        "## Frozen configuration (engine 1.1.0)",
        "",
        "Written by `research/experiments/final_config.py` (stages `seasonality` and `confirm`; rules",
        "fixed in its docstring before each run). Development data only; phase 2 was not loaded. Full "
        "record:",
        "`research/results/FROZEN_CONFIG.json`.",
        "",
        "Pooled seasonality (`research.lib.seasonality`, factors from the training weeks of each fold) around the",
        "chosen recipe:",
        "",
        "| Forecast | RMSSE | VN1 score | Bias |",
        "|---|---|---|---|",
        f"| recipe | {num(seasonality['plain']['rmsse'])} | {num(seasonality['plain']['vn1'])} | "
        f"{seasonality['plain']['bias']['value']:.2f} |",
        f"| recipe + pooled seasonality | {num(seasonality['seasonal']['rmsse'])} | "
        f"{num(seasonality['seasonal']['vn1'])} | {seasonality['seasonal']['bias']['value']:.2f} |",
        "",
        f"Paired RMSSE seasonal minus plain {diff(sd)}; VN1 score "
        f"{diff(seasonality['vn1_seasonal_minus_plain'])}.",
        "By class: "
        + "; ".join(f"{c} {diff(v)}" for c, v in seasonality["rmsse_seasonal_minus_plain_by_class"].items())
        + ". By fold: "
        + "; ".join(f"{f} {diff(v)}" for f, v in seasonality["rmsse_seasonal_minus_plain_by_fold"].items())
        + ".",
        f"Rule: {SEASONALITY_RULE}. Decision: {'adopted' if seasonality['adopted'] else 'not adopted'}",
        "(the decisive VN2 effect does not carry over: the yearly factors forecast a November peak in",
        "phase 1 that VN1 did not have).",
        "",
        "Confirmation: `engine.pipeline.forecast(train, ForecastConfig())` with the frozen defaults on each",
        f"fold: RMSSE {num(point['rmsse'])}, VN1 score {num(point['vn1'])}, MASE {num(point['mase'])},",
        f"bias {point['bias']['value']:.2f}; the point forecasts equal the recipe backtest above (largest",
        f"absolute difference {confirmed['point_matches_cached_recipe_max_abs_difference']:g}).",
        "Out-of-sample PIT coverage of the published 80% / 90% intervals (mean over the 13 single weeks): "
        f"{100 * frozen['overall']['weeks']['pit_80']['value']:.1f}% / "
        f"{100 * frozen['overall']['weeks']['pit_90']['value']:.1f}% (engine 1.0.0: "
        f"{100 * legacy['overall']['weeks']['pit_80']['value']:.1f}% / "
        f"{100 * legacy['overall']['weeks']['pit_90']['value']:.1f}%); details in",
        "`research/results/calibration/SUMMARY.md`.",
    ]
    replace_section(RESULTS / "vn1" / "DEV_SUMMARY.md", dev)

    results = recal["results"]
    comp = recal["comparisons"]
    names = [
        "baseline",
        "cap99",
        "cap99_recal_pooled",
        "cap99_recal_class",
        LOWER_VARIANT,
        "cap99_recal_class_stepmap",
    ]
    bug = recal["product_bug_phase1_sum13"]
    cal_lines = [
        "",
        "## Frozen configuration: residual cap and quantile-level recalibration (engine 1.1.0)",
        "",
        "Written by `research/experiments/final_config.py` (stages `recalibration` and `confirm`; the rules",
        "and amendment 1 are in its docstring, each written before the runs it governs). Development "
        "data only;",
        "phase 2 was not loaded. Full record: `research/results/FROZEN_CONFIG.json`.",
        "",
        "### Residual cap (adopted as a bug fix)",
        "",
        "Scaled errors are clipped at the 99th percentile of the pool's absolute errors (`build_pools(...,",
        "cap_quantile=0.99)`), a deliberate deviation from the scale rule above: rare huge scaled errors of",
        "series whose scale was tiny made some SKUs' mean cover demand exceed their 95th percentile. At",
        f"phase 1 the cap is {bug['cap99']['cap']:.1f} scales; SKUs with mean 13-week path sum above its",
        f"95th percentile: {bug['baseline']['mean_above_q95']} without, "
        f"{bug['cap99']['mean_above_q95']} with",
        "the cap;",
        "largest ratio of that mean to the point-forecast sum: "
        f"{bug['baseline']['max_mean_over_point_sum']:.0f} -> "
        f"{bug['cap99']['max_mean_over_point_sum']:.0f} (99th",
        f"percentile {bug['baseline']['p99_mean_over_point_sum']:.1f} -> "
        f"{bug['cap99']['p99_mean_over_point_sum']:.1f}).",
        "Paired SQL cap99 minus baseline: "
        + "; ".join(f"{t} {diff(d)}" for t, d in comp["cap99_vs_baseline"]["sql"].items())
        + ".",
        "",
        "### Recalibration on the test origins of this study",
        "",
        "For a test origin T, PIT rows come from holdout paths at strictly earlier backtest origins "
        "(each drawn",
        "from the origins before it), only rows whose weeks all precede T; the map reads nominal level "
        "tau at",
        "the path level whose hit rate in those rows was tau (`engine.calibration.fit_quantile_map`), "
        "per class",
        "with a pooled fallback (500 rows), single weeks and sums separately. A calibration-only backtest",
        "origin, 2022-10-03, gives the first test origin a map; the test paths are exactly those above.",
        "Coverage of a quantile read at level l counts the randomized-PIT hit at l.",
        "",
        "| Configuration | Coverage error mean / max | weeks 50 / 80 / 90% | sum13 50 / 80 / 90% | SQL weeks "
        "vs cap99 | SQL sum4 vs cap99 | SQL sum8 vs cap99 | SQL sum13 vs cap99 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name in names:
        r = results[name]
        o = r["overall"]
        vs = comp.get(f"{name}_vs_cap99", {}).get("sql")
        sql_cells = [diff(vs[t]) if vs else "-" for t in cal.TARGETS]
        cal_lines.append(
            f"| {name} | {100 * r['mean_abs_coverage_error']:.1f} / "
            f"{100 * r['max_abs_coverage_error']:.1f} | "
            + " / ".join(f"{100 * o['weeks'][f'pit_{n}']['value']:.1f}" for n in ("50", "80", "90"))
            + " | "
            + " / ".join(f"{100 * o['sum13'][f'pit_{n}']['value']:.1f}" for n in ("50", "80", "90"))
            + " | "
            + " | ".join(sql_cells)
            + " |"
        )
    checks = recal["decision"]["checks"]
    cal_lines += [
        "",
        f"Rule (pre-registered): {RECALIBRATION_RULE}. Passing: "
        + ", ".join(c for c in CANDIDATES if checks[c]["passes"])
        + f"; chosen `{recal['decision']['adopted']}`. Amendment 1 variant `{LOWER_VARIANT}` (lower "
        "tail only):"
        f" passes {checks[LOWER_VARIANT]['passes']}. `cap99_recal_class_stepmap` (diagnostic) applies the",
        "single-week map to sums: its sum coverage is as close to nominal and its sum SQL equal or better",
        "(stepmap minus own sum map: "
        + "; ".join(
            f"{t} {diff(d)}"
            for t, d in comp["cap99_recal_class_stepmap_vs_cap99_recal_class"]["sql"].items()
            if t != "weeks"
        )
        + "), so sums do not need a map of their own; the engine still fits one (it is only reported).",
        "",
        "Quantile hit rates (PIT, single weeks / 13-week sum):",
        "",
        "| Configuration | " + " | ".join(f"q{q:g}" for q in QUANTILES) + " |",
        "|" + "---|" * (1 + len(QUANTILES)),
    ]
    for name in ("cap99", "cap99_recal_class", LOWER_VARIANT):
        hits = results[name]["quantile_hit_rates"]
        cal_lines.append(
            f"| {name} | "
            + " | ".join(
                f"{100 * hits['weeks'][f'q{q:g}']['pit']:.1f} / {100 * hits['sum13'][f'q{q:g}']['pit']:.1f}"
                for q in QUANTILES
            )
            + " |"
        )
    amendment = confirmed["amendment_1"]
    cal_lines += [
        "",
        "### Production configuration: `pipeline.forecast` on the four development folds (amendment 1)",
        "",
        "Each fold's training weeks through `engine.pipeline.forecast` (4 backtest origins 4 weeks "
        "apart, as in",
        "production), scored on the 13 weeks after the fold: `frozen` = the 1.1.0 defaults (cap99, "
        "lower-tail",
        "map), `two_sided` = every level mapped, `cap99` = no recalibration, `legacy` = engine 1.0.0",
        "calibration. Published per-week quantiles; sums read from the paths at the sum map's levels.",
        "",
        "| Configuration | Coverage error mean / max | weeks 80% | weeks 90% | sum13 80% | sum13 90% | "
        "weeks 50% |",
        "|---|---|---|---|---|---|---|",
    ]
    for name in ("legacy", "cap99", "two_sided", "frozen"):
        r = cov[name]
        o = r["overall"]
        cal_lines.append(
            f"| {name} | {100 * r['mean_abs_coverage_error']:.1f} / "
            f"{100 * r['max_abs_coverage_error']:.1f} | "
            f"{pct(o['weeks']['pit_80'])} | {pct(o['weeks']['pit_90'])} | {pct(o['sum13']['pit_80'])} | "
            f"{pct(o['sum13']['pit_90'])} | {pct(o['weeks']['pit_50'])} |"
        )
    cal_lines += ["", "| Paired SQL difference | weeks | sum4 | sum8 | sum13 |", "|---|---|---|---|---|"]
    for key in ("frozen_minus_cap99", "two_sided_minus_cap99", "frozen_minus_legacy", "cap99_minus_legacy"):
        cal_lines.append(f"| {key} | " + " | ".join(diff(sql[key][t]) for t in cal.TARGETS) + " |")
    cal_lines += [
        "",
        f"SQL of the frozen configuration: weeks {num(frozen['overall']['weeks']['sql'])}, sum13 "
        f"{num(frozen['overall']['sum13']['sql'])}; Winkler 80% weeks "
        f"{num(frozen['overall']['weeks']['winkler_80'])}"
        f" (legacy {num(legacy['overall']['weeks']['winkler_80'])}).",
        "",
        "Amendment 1 checks against cap99 in this configuration: "
        + "; ".join(
            f"{k}: coverage error {100 * v['mean_abs_coverage_error']:.1f} points, SQL reliably worse on "
            f"{', '.join(v['sql_reliably_worse_on']) or 'none'}, passes {v['passes']}"
            for k, v in amendment["checks_vs_cap99"].items()
        )
        + f". Decision: `{amendment['decision']}`.",
        "",
        "PIT coverage of 80% / 90% intervals per class (frozen; legacy in parentheses):",
        "",
        "| Class | n | weeks | sum4 | sum8 | sum13 |",
        "|---|---|---|---|---|---|",
    ]
    for c in CLASSES:
        f_block, l_block = frozen["by_class"].get(c), legacy["by_class"].get(c)
        if not f_block:
            continue
        cells = [
            f"{100 * f_block[t]['pit_80']['value']:.1f} / {100 * f_block[t]['pit_90']['value']:.1f} "
            f"({100 * l_block[t]['pit_80']['value']:.1f} / {100 * l_block[t]['pit_90']['value']:.1f})"
            for t in cal.TARGETS
        ]
        cal_lines.append(f"| {c} | {f_block['weeks']['pit_80']['n_series']} | " + " | ".join(cells) + " |")
    within = all(
        abs(frozen["overall"][t][f"pit_{n}"]["value"] - float(n) / 100) <= cal.H4_TOLERANCE
        for t in cal.TARGETS
        for n in ("80", "90")
    )
    cal_lines += [
        "",
        "H4 on development data: the published 80% and 90% intervals of the frozen configuration are "
        "within 5",
        f"points of nominal for single weeks and all sums: {within}. The raw sample paths are "
        "unchanged, so for",
        "them H4 stays refuted (their lower tail is still too high); the median is still read at its nominal",
        "level and is hit about 64% of the time, which leaves the 50% interval a few points wide of nominal.",
        "",
        "Why the paths are not recalibrated: inventory decisions use the upper part of the cover-demand",
        "distribution (service levels and cost fractiles above 0.5), whose quantiles are already within "
        "about a",
        "point of nominal (q0.9 / q0.95 hit 90.1% / 95.0% for single weeks, 90.3% / 94.5% for 13-week sums,",
        "frozen pipeline); remapping the paths' upper levels made SQL reliably worse above; a per-value",
        "transform of the paths would change the week-to-week dependence that lead-time sums rely on; "
        "and the",
        "VN2 decision evidence (H5) was obtained with unrecalibrated paths (engine 1.0.0, with the interim",
        "recipe, pooled seasonality and the cost method, not the production configuration; its own VN2 replay",
        "is post hoc, research/results/vn2/SUMMARY.md). Known effect left in place: the paths' lower tail",
        "is too high, so lost-sales simulation slightly understates the stock left at arrival.",
    ]
    replace_section(cal.OUT / "SUMMARY.md", cal_lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("stage", choices=("seasonality", "recalibration", "confirm"))
    args = parser.parse_args()
    with timed() as clock:
        if args.stage == "seasonality":
            result = seasonality_stage()
            write_result("vn1/seasonality", result)
            print(
                json.dumps(
                    {
                        k: result[k]
                        for k in (
                            "rmsse_seasonal_minus_plain",
                            "vn1_seasonal_minus_plain",
                            "adopted",
                        )
                    },
                    default=str,
                )
            )
        elif args.stage == "recalibration":
            result = recalibration_stage()
            write_result("calibration/recalibration", result)
            print(json.dumps(result["decision"], indent=1, default=str))
        else:
            result = confirm_stage()
            print(json.dumps(result["point"]["overall"], default=str))
    print(f"{args.stage} done in {clock['seconds']} s", flush=True)


if __name__ == "__main__":
    main()
