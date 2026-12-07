"""Zero-shot pretrained foundation models on the VN1 development folds (hypothesis H3, PROTOCOL.md).

Chronos-Bolt Small and Chronos-2 (weights from ``research/data/download_models.py``) forecast the four VN1
development folds (``research.common.VN1_DEV_FOLDS``) over the fixed class-stratified subsample of 2,500
series (``research.common.vn1_subsample``), with no training and no tuning: each series' own history up to
the origin is the model's context. Both point forecasts the wrapper derives from the model's quantiles are
scored (``mean`` and ``median``, see ``research/forecasters/chronos.py``).

They are compared with the forecasts that ``research/experiments/vn1_dev.py`` cached for the same series
and folds (the tuned LightGBM variant named in ``results/vn1/recipe.json``, the best statistical model, TSB,
AutoETS, the baselines, and the chosen recipe rebuilt from its members), read from ``research/.cache``.
LightGBM is never imported here: torch and LightGBM bring different OpenMP runtimes.

Stages (run from the repo root with ``PYTHONPATH=backend/src:.``):

* ``forecast --model NAME [--device cpu|mps] [--folds ...]``: backtest forecasts of one model, cached per
  fold under ``research/.cache/foundation``. One process per model, so its peak RSS is that model's.
* ``report``: metrics overall and per demand class (class at each origin) with 1,000-resample bootstrap
  intervals, paired differences, cost, CPU-versus-MPS agreement when MPS forecasts exist, and the H3
  verdict. Writes ``results/foundation/foundation.json``, ``SUMMARY.md`` and figures.

H3 rule, fixed before any Chronos forecast was scored. For each Chronos variant (model and point forecast):

1. It *matches or beats* LightGBM if the 95% interval of its paired RMSSE difference against LightGBM
   (variant minus LightGBM, over series) has a lower end at or below zero; it *beats* it if the upper end
   is below zero.
2. It *under-forecasts intermittent demand* if the 95% interval of its scaled bias (mean over series of
   bias divided by the series' MASE scale) on intermittent series lies entirely below zero.
3. H3 is refuted if any variant matches or beats LightGBM without under-forecasting intermittent demand.

Phase 2 (the final test) is never loaded here.
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D

from almanac.engine.backtest import run_backtest
from almanac.engine.classify import classify
from almanac.engine.metrics import ORIGIN, SCALE_MASE, SCALE_RMSSE, bootstrap_ci, evaluate, mean_statistic
from almanac.engine.models.base import MEAN, STEP
from almanac.engine.types import PERIOD, SERIES, TARGET, DemandClass, ForecastConfig, quantile_column
from research.common import (
    BOOTSTRAP_RESAMPLES,
    HORIZON,
    RESULTS,
    ROOT,
    VN1_DEV_FOLDS,
    VN1_SUBSAMPLE_SIZE,
    Fold,
    load_vn1_development,
    paired_difference,
    timed,
    vn1_subsample,
    write_result,
)

MODELS_DIR = ROOT / ".cache" / "models"
CACHE = ROOT / ".cache" / "foundation"
REFERENCE_CACHE = ROOT / ".cache" / "vn1_dev"
VN1_RESULTS = RESULTS / "vn1"
OUT = RESULTS / "foundation"

MODELS = {"chronos_bolt_small": "chronos-bolt-small", "chronos_2": "chronos-2"}
LABELS = {"chronos_bolt_small": "Chronos-Bolt Small", "chronos_2": "Chronos-2"}
POINTS = ("mean", "median")
THREADS = 2
BATCH_SIZE = 256
INTERVAL = (0.1, 0.5, 0.9)
MIN_HISTORY = ForecastConfig().min_history
CLASSES = tuple(str(c) for c in DemandClass)
SPARSE = ("intermittent", "lumpy")
DEMAND_CLASS = "demand_class"
REPORTED = ("rmsse", "mase", "mae", "bias", "vn1")
BIAS_METRICS = ("scaled_bias", "relative_bias")
REFERENCE_EXTRAS = ("tsb", "auto_ets", "ma13", "naive", "zero")


# --- forecast stage -----------------------------------------------------------------------------------


def development_panel() -> pd.DataFrame:
    return vn1_subsample(load_vn1_development())


def peak_rss_mb() -> float:
    """Peak resident set size of this process so far (``ru_maxrss`` is bytes on macOS, KiB on Linux)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 2**20 if sys.platform == "darwin" else peak / 2**10


def cache_path(key: str, device: str, fold: Fold) -> Path:
    return CACHE / f"{key}@{device}__{fold.name}.parquet"


def run_path(key: str, device: str) -> Path:
    return CACHE / f"{key}@{device}__run.json"


def forecast(panel: pd.DataFrame, key: str, device: str, folds: Sequence[Fold]) -> None:
    """Backtest one Chronos model on ``folds``; cache rows (mean, median, quantiles) and timings."""
    from research.forecasters.chronos import MEDIAN, ChronosForecaster, load_pipeline  # noqa: PLC0415

    data = panel[[SERIES, PERIOD, TARGET]]
    rss_data = peak_rss_mb()
    model_dir = MODELS_DIR / MODELS[key]
    with timed() as load_clock:
        pipeline = load_pipeline(model_dir, device=device, threads=THREADS)
    rss_loaded = peak_rss_mb()
    folds_meta: dict[str, Any] = {}
    for fold in folds:
        end = fold.origin + pd.Timedelta(weeks=HORIZON)
        model = ChronosForecaster(
            model_dir, name=key, device=device, batch_size=BATCH_SIZE, threads=THREADS, pipeline=pipeline
        )
        with timed() as clock:
            rows = run_backtest(
                data.loc[data[PERIOD] <= end], [model], origins=[fold.origin], horizon=HORIZON
            )
        assert model.quantiles_ is not None
        extra = model.quantiles_.drop(columns=[MEAN])
        rows = rows.merge(extra, on=[SERIES, STEP], how="left", validate="one_to_one")
        assert rows[MEDIAN].notna().all()
        path = cache_path(key, device, fold)
        path.parent.mkdir(parents=True, exist_ok=True)
        rows.to_parquet(path, index=False)
        n_series = int(rows[SERIES].nunique())
        folds_meta[fold.name] = {
            **clock,
            "inference_seconds": round(model.inference_seconds_, 3),
            "n_series": n_series,
            "inference_seconds_per_1000_series": round(1000 * model.inference_seconds_ / n_series, 3),
        }
        print(
            f"  {key}@{device} {fold.name}: backtest {clock['seconds']:.1f}s, "
            f"inference {model.inference_seconds_:.1f}s for {n_series} series",
            flush=True,
        )
    meta = {
        "model": key,
        "model_dir": str(model_dir.relative_to(ROOT)),
        "device": device,
        "threads": THREADS,
        "batch_size": BATCH_SIZE,
        "load": load_clock,
        "peak_rss_mb_after_data": round(rss_data, 1),
        "peak_rss_mb_after_load": round(rss_loaded, 1),
        "peak_rss_mb": round(peak_rss_mb(), 1),
        "folds": folds_meta,
    }
    run_path(key, device).write_text(json.dumps(meta, indent=2) + "\n")


# --- report stage: assembling forecasts ---------------------------------------------------------------


def reference_setup() -> dict[str, Any]:
    """What vn1_dev.py chose and cached: LightGBM variant, best statistical model, recipe, fallback chain."""
    recipe = json.loads((VN1_RESULTS / "recipe.json").read_text())
    selection = json.loads((VN1_RESULTS / "dev_selection.json").read_text())
    models = json.loads((VN1_RESULTS / "dev_models.json").read_text())
    lightgbm = recipe["lightgbm_variant"]["name"]
    routes = {
        c: [(lightgbm if name == "lightgbm" else name, float(w)) for name, w in route]
        for c, route in recipe["recipe"].items()
    }
    return {
        "lightgbm": lightgbm,
        "best_statistical": selection["best_statistical"],
        "recipe": routes,
        "fallback_chain": list(models["fallback_chain"]),
    }


def load_reference(name: str) -> pd.DataFrame:
    paths = [REFERENCE_CACHE / f"{name}__{fold.name}.parquet" for fold in VN1_DEV_FOLDS]
    missing = [p for p in paths if not p.exists()]
    if missing:
        raise SystemExit(f"missing {missing[0]}: run research/experiments/vn1_dev.py forecast first")
    return pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)


def load_chronos(key: str, device: str, folds: Sequence[Fold]) -> pd.DataFrame:
    paths = [cache_path(key, device, fold) for fold in folds]
    missing = [p for p in paths if not p.exists()]
    if missing:
        raise SystemExit(f"missing {missing[0]}: run this script's forecast stage for {key} on {device}")
    return pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)


def origin_classes(panel: pd.DataFrame) -> pd.DataFrame:
    """Demand class of every series at every fold origin, from the training weeks only."""
    frames = []
    for fold in VN1_DEV_FOLDS:
        classes = classify(panel.loc[panel[PERIOD] <= fold.origin], min_history=MIN_HISTORY)
        frames.append(classes[[SERIES, DEMAND_CLASS]].assign(**{ORIGIN: fold.origin}))
    return pd.concat(frames, ignore_index=True)


def assemble(panel: pd.DataFrame, setup: Mapping[str, Any]) -> tuple[pd.DataFrame, list[str], dict[str, int]]:
    """Wide frame (one row per origin, series and step) with one column per model and the recipe, after
    the fallback chain; also the Chronos quantile columns, the model names and the fallback counts."""
    keys = [ORIGIN, SERIES, STEP]
    members = {name for route in setup["recipe"].values() for name, _ in route}
    references = list(dict.fromkeys([setup["lightgbm"], setup["best_statistical"], *REFERENCE_EXTRAS]))
    loaded = list(dict.fromkeys([*references, *members, *setup["fallback_chain"]]))
    base = load_reference(loaded[0]).set_index(keys).sort_index()
    frame = base[[PERIOD, TARGET, SCALE_MASE, SCALE_RMSSE]].copy()
    for name in loaded:
        frame[name] = load_reference(name).set_index(keys)[MEAN].reindex(frame.index)
    chronos_names = []
    for key in MODELS:
        rows = load_chronos(key, "cpu", VN1_DEV_FOLDS).set_index(keys).sort_index()
        check_alignment(frame, rows, key)
        for point in POINTS:
            frame[f"{key}_{point}"] = rows[point]
            chronos_names.append(f"{key}_{point}")
        for q in INTERVAL:
            frame[f"{key}_{quantile_column(q)}"] = rows[quantile_column(q)]
    fallbacks = apply_fallback(frame, [*chronos_names, *references, *members], setup["fallback_chain"])
    frame = frame.reset_index().merge(
        origin_classes(panel), on=[ORIGIN, SERIES], how="left", validate="many_to_one"
    )
    frame["recipe"] = recipe_mean(frame, setup["recipe"])
    return frame, [*chronos_names, *references, "recipe"], fallbacks


def check_alignment(frame: pd.DataFrame, rows: pd.DataFrame, key: str) -> None:
    """The Chronos backtest must cover exactly the cached forecasts, with the same actuals and scales."""
    if not rows.index.equals(frame.index):
        raise SystemExit(f"{key}: forecasts do not cover the same origins, series and steps as vn1_dev")
    for column in (TARGET, SCALE_MASE, SCALE_RMSSE):
        if not np.allclose(rows[column], frame[column], equal_nan=True):
            raise SystemExit(f"{key}: {column} differs from the vn1_dev cache")


def apply_fallback(frame: pd.DataFrame, names: Sequence[str], chain: Sequence[str]) -> dict[str, int]:
    """Replace every forecast (origin-series pair) with a non-finite value along the pipeline's chain, in
    place; returns the number of forecasts that fell back per model."""
    level = [ORIGIN, SERIES]
    counts: dict[str, int] = {}
    for name in names:
        failed = ~np.isfinite(frame[name]).groupby(level=level).transform("all")
        counts[name] = int(failed.groupby(level=level).first().sum())
        for fallback in chain:
            still = ~np.isfinite(frame[name]).groupby(level=level).transform("all")
            if not still.any():
                break
            frame.loc[still, name] = frame.loc[still, fallback]
    return counts


def recipe_mean(frame: pd.DataFrame, routes: Mapping[str, Sequence[tuple[str, float]]]) -> np.ndarray:
    """The chosen recipe from its cached members: each class gets its route's weighted mean."""
    values = np.full(len(frame), np.nan)
    for demand_class, route in routes.items():
        rows = (frame[DEMAND_CLASS] == demand_class).to_numpy()
        total = sum(weight for _, weight in route)
        values[rows] = sum(frame.loc[rows, name].to_numpy() * weight for name, weight in route) / total
    return values


# --- report stage: metrics ----------------------------------------------------------------------------


def rows_of(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    columns = [ORIGIN, SERIES, STEP, TARGET, SCALE_MASE, SCALE_RMSSE, DEMAND_CLASS]
    return frame[columns].assign(**{MEAN: frame[name].to_numpy()})


def bias_per_series(rows: pd.DataFrame) -> pd.DataFrame:
    """Per series: scaled bias (bias over the MASE scale, averaged over origins), Σ error and Σ actual."""
    error = (rows[MEAN] - rows[TARGET]).rename("e")
    grouped = pd.concat([rows[[ORIGIN, SERIES, TARGET, SCALE_MASE]], error], axis=1).groupby([ORIGIN, SERIES])
    unit = pd.DataFrame(
        {
            "scaled_bias": grouped["e"].mean() / grouped[SCALE_MASE].first(),
            "e": grouped["e"].sum(),
            "y": grouped[TARGET].sum(),
        }
    )
    return unit.groupby(level=SERIES).agg(scaled_bias=("scaled_bias", "mean"), e=("e", "sum"), y=("y", "sum"))


def interval(estimate: tuple[float, float, float]) -> dict[str, float]:
    return dict(zip(("value", "ci_low", "ci_high"), (float(v) for v in estimate), strict=True))


def metric_intervals(summary: pd.DataFrame, metrics: Sequence[str]) -> dict[str, dict[str, float]]:
    """``{metric: {value, ci_low, ci_high}}`` from an ``engine.metrics.evaluate`` summary frame."""
    keys = ["value", "ci_low", "ci_high"]
    table = summary.set_index("metric")
    values = table.loc[list(metrics), keys].to_numpy(dtype=float)
    return {m: dict(zip(keys, map(float, row), strict=True)) for m, row in zip(metrics, values, strict=True)}


def summarize(rows: pd.DataFrame) -> tuple[dict[str, Any], pd.DataFrame]:
    """Point and bias metrics with 95% bootstrap intervals, and the per-series values for paired tests.

    ``relative_bias`` is Σ(forecast - actual) / Σ actual pooled over series (bootstrapped over series)."""
    evaluation = evaluate(rows, n_boot=BOOTSTRAP_RESAMPLES, seed=0)
    report: dict[str, Any] = metric_intervals(evaluation.summary, REPORTED)
    bias = bias_per_series(rows)
    scaled = bias["scaled_bias"].to_numpy()
    report["scaled_bias"] = interval(
        bootstrap_ci(
            np.column_stack([scaled, np.ones_like(scaled)]), mean_statistic, n_boot=BOOTSTRAP_RESAMPLES
        )
    )
    report["relative_bias"] = interval(
        bootstrap_ci(bias[["e", "y"]].to_numpy(), mean_statistic, n_boot=BOOTSTRAP_RESAMPLES)
    )
    report["n_series"] = len(evaluation.per_series)
    per_series = evaluation.per_series.set_index(SERIES)[["rmsse", "mase"]].join(bias["scaled_bias"])
    return report, per_series


def probabilistic(frame: pd.DataFrame, key: str) -> dict[str, Any]:
    """Scores of the model's own 10%, 50% and 90% quantiles (no calibration), overall and per class."""
    columns = {f"{key}_{quantile_column(q)}": quantile_column(q) for q in INTERVAL}
    rows = rows_of(frame, f"{key}_median").join(frame[list(columns)].rename(columns=columns))

    def scores(subset: pd.DataFrame) -> dict[str, Any]:
        summary = evaluate(subset, quantiles=INTERVAL, n_boot=BOOTSTRAP_RESAMPLES, seed=0).summary
        return metric_intervals(summary, ("coverage_80", "interval_score_80", "sql", "wql"))

    return {
        "overall": scores(rows),
        "by_class": {c: scores(g) for c, g in rows.groupby(DEMAND_CLASS, sort=True)},
    }


def model_reports(
    frame: pd.DataFrame, names: Sequence[str], fallbacks: Mapping[str, int]
) -> tuple[dict[str, Any], dict[str, dict[str, pd.DataFrame]]]:
    """Reports overall and per class for every model, and their per-series values (key 'overall' or a
    class) for the paired comparisons."""
    reports: dict[str, Any] = {}
    series: dict[str, dict[str, pd.DataFrame]] = {}
    for name in names:
        rows = rows_of(frame, name)
        overall, per_overall = summarize(rows)
        by_class, per_class = {}, {}
        for demand_class, group in rows.groupby(DEMAND_CLASS, sort=True):
            by_class[str(demand_class)], per_class[str(demand_class)] = summarize(group)
        reports[name] = {"overall": overall, "by_class": by_class, "fallback_forecasts": fallbacks.get(name)}
        series[name] = {"overall": per_overall, **per_class}
        print(f"  {name:28s} RMSSE {overall['rmsse']['value']:.4f}", flush=True)
    return reports, series


def comparisons(
    series: Mapping[str, Mapping[str, pd.DataFrame]], chronos: Sequence[str], against: Sequence[str]
) -> dict[str, Any]:
    """Paired differences (Chronos variant minus reference) of RMSSE, MASE and scaled bias, per scope."""
    out: dict[str, Any] = {}
    for name in chronos:
        for reference in against:
            out[f"{name}_minus_{reference}"] = {
                scope: {
                    metric: paired_difference(values[metric], series[reference][scope][metric])
                    for metric in ("rmsse", "mase", "scaled_bias")
                }
                for scope, values in series[name].items()
            }
    return out


def h3_verdict(
    reports: Mapping[str, Any], paired: Mapping[str, Any], chronos: Sequence[str], lightgbm: str
) -> dict[str, Any]:
    """The H3 rule in the module docstring, applied to every Chronos variant.

    Also reported, as a sensitivity added after the results were seen and not part of the rule: the same
    rule with the pooled relative bias (Σ error / Σ actual) on intermittent series in place of the scaled
    bias, and which variants contradict H3's first clause on their own by beating LightGBM."""
    variants: dict[str, Any] = {}
    for name in chronos:
        d = paired[f"{name}_minus_{lightgbm}"]["overall"]["rmsse"]
        by_class = reports[name]["by_class"]
        matches = d["ci_low"] <= 0
        under = by_class["intermittent"]["scaled_bias"]["ci_high"] < 0
        under_relative = by_class["intermittent"]["relative_bias"]["ci_high"] < 0
        variants[name] = {
            "rmsse_minus_lightgbm": d,
            "matches_or_beats_lightgbm": bool(matches),
            "beats_lightgbm": bool(d["ci_high"] < 0),
            **{f"{m}_{c}": by_class[c][m] for m in BIAS_METRICS for c in SPARSE},
            "under_forecasts_intermittent": bool(under),
            "under_forecasts_lumpy": bool(by_class["lumpy"]["scaled_bias"]["ci_high"] < 0),
            "refutes_h3": bool(matches and not under),
            "sensitivity_under_forecasts_intermittent_relative_bias": bool(under_relative),
            "sensitivity_refutes_h3_relative_bias": bool(matches and not under_relative),
        }
    return {
        "rule": " ".join((__doc__ or "").split("H3 rule, ")[1].split("Phase 2")[0].split()),
        "lightgbm_reference": lightgbm,
        "variants": variants,
        "h3_refuted": any(v["refutes_h3"] for v in variants.values()),
        "sensitivity_h3_refuted_relative_bias": any(
            v["sensitivity_refutes_h3_relative_bias"] for v in variants.values()
        ),
        "first_clause_contradicted_by": [n for n, v in variants.items() if v["beats_lightgbm"]],
    }


def cost(setup: Mapping[str, Any]) -> dict[str, Any]:
    """Load time, inference time per fold and per 1,000 series, and peak RSS of each Chronos run, next to
    the backtest seconds per fold that vn1_dev.py recorded for its models (fit and predict)."""
    runs = {key: json.loads(run_path(key, "cpu").read_text()) for key in MODELS}
    references = {}
    for name in (setup["lightgbm"], setup["best_statistical"], "auto_ets", "tsb"):
        metas = [json.loads((REFERENCE_CACHE / f"{name}__{f.name}.json").read_text()) for f in VN1_DEV_FOLDS]
        references[name] = {
            "seconds_per_fold": {m["fold"]: m["seconds"] for m in metas},
            "load_before_per_fold": {m["fold"]: m["load_before"] for m in metas},
        }
    return {"chronos_cpu_runs": runs, "vn1_dev_backtest_seconds": references}


def device_check(frame: pd.DataFrame) -> dict[str, Any]:
    """CPU against MPS on every fold that has MPS forecasts: agreement of the forecasts and speed."""
    keys = [ORIGIN, SERIES, STEP]
    out: dict[str, Any] = {}
    for key in MODELS:
        if not run_path(key, "mps").exists():
            continue
        mps_run = json.loads(run_path(key, "mps").read_text())
        cpu_run = json.loads(run_path(key, "cpu").read_text())
        folds = [f for f in VN1_DEV_FOLDS if f.name in mps_run["folds"]]
        mps = load_chronos(key, "mps", folds).set_index(keys)
        cpu = frame.set_index(keys).loc[mps.index]
        entry: dict[str, Any] = {"folds": [f.name for f in folds]}
        for point in POINTS:
            gap = (mps[point] - cpu[f"{key}_{point}"]).abs()
            entry[f"max_abs_difference_{point}"] = float(gap.max())
            entry[f"mean_abs_difference_{point}"] = float(gap.mean())
        entry["inference_seconds"] = {
            f.name: {
                "cpu": cpu_run["folds"][f.name]["inference_seconds"],
                "mps": mps_run["folds"][f.name]["inference_seconds"],
            }
            for f in folds
        }
        entry["peak_rss_mb"] = {"cpu": cpu_run["peak_rss_mb"], "mps": mps_run["peak_rss_mb"]}
        entry["load_seconds"] = {"cpu": cpu_run["load"]["seconds"], "mps": mps_run["load"]["seconds"]}
        out[key] = entry
    return out


def report(panel: pd.DataFrame) -> None:
    setup = reference_setup()
    frame, names, fallbacks = assemble(panel, setup)
    chronos = [n for n in names if n.startswith(tuple(MODELS))]
    lightgbm, best_stat = setup["lightgbm"], setup["best_statistical"]
    print("metrics per model", flush=True)
    reports, series = model_reports(frame, names, fallbacks)
    paired = comparisons(series, chronos, [lightgbm, best_stat, "recipe"])
    paired |= {
        f"{key}_median_minus_{key}_mean": comparisons(series, [f"{key}_median"], [f"{key}_mean"])[
            f"{key}_median_minus_{key}_mean"
        ]
        for key in MODELS
    }
    verdict = h3_verdict(reports, paired, chronos, lightgbm)
    payload = {
        "description": "zero-shot Chronos on the 4 VN1 development folds against the vn1_dev cached models",
        "subsample": f"research.common.vn1_subsample: {VN1_SUBSAMPLE_SIZE} series, seed 0",
        "folds": [{"name": f.name, "origin": f.origin} for f in VN1_DEV_FOLDS],
        "horizon": HORIZON,
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "references": setup,
        "chronos_settings": {"threads": THREADS, "batch_size": BATCH_SIZE, "device": "cpu", "clip_at": 0.0},
        "class_counts_per_fold": {
            str(origin): group[DEMAND_CLASS].value_counts().to_dict()
            for origin, group in frame.drop_duplicates([ORIGIN, SERIES]).groupby(ORIGIN)
        },
        "models": reports,
        "probabilistic_chronos_own_quantiles": {key: probabilistic(frame, key) for key in MODELS},
        "paired_differences": paired,
        "h3": verdict,
        "cost": cost(setup),
        "cpu_vs_mps": device_check(frame),
    }
    write_result("foundation/foundation", payload)
    figure_rmsse(reports, setup)
    figure_bias(reports, setup)
    write_summary(json.loads((OUT / "foundation.json").read_text()))


# --- summary and figures ------------------------------------------------------------------------------


def label(name: str) -> str:
    for key, text in LABELS.items():
        if name.startswith(key):
            return f"{text} ({name.removeprefix(key + '_')})"
    return name


def cell(entry: Mapping[str, float], digits: int = 3) -> str:
    return f"{entry['value']:.{digits}f} [{entry['ci_low']:.{digits}f}, {entry['ci_high']:.{digits}f}]"


def diff(d: Mapping[str, float]) -> str:
    return f"{d['mean_difference']:+.4f} [{d['ci_low']:+.4f}, {d['ci_high']:+.4f}]"


def write_summary(result: Mapping[str, Any]) -> None:
    models, setup = result["models"], result["references"]
    lightgbm, best_stat = setup["lightgbm"], setup["best_statistical"]
    chronos = [n for n in models if n.startswith(tuple(MODELS))]
    lines = [
        "# Zero-shot foundation models on VN1 (development folds, hypothesis H3)",
        "",
        "Written by `research/experiments/foundation.py` (stages `forecast` per model, then `report`).",
        "Development data only: the four VN1 development folds (origins 2023-01-02, 2023-04-03, 2023-07-03",
        "inside phase 0, and phase 1 forecast from phase 0), 13-week horizon, on the fixed class-stratified",
        f"subsample of {VN1_SUBSAMPLE_SIZE:,} series (`research.common.vn1_subsample`, seed 0).",
        "Phase 2 was not loaded. Both Chronos models ran on all four folds, zero-shot (no training, no",
        f"tuning), on CPU with {THREADS} torch threads, batches of {BATCH_SIZE} series; the context is each",
        "series' full history up to the origin. Quantiles are clipped at zero; `mean` is the",
        "probability-weighted average of the model's quantiles, `median` its 0.5 quantile",
        "(`research/forecasters/chronos.py`). Reference models",
        "are the forecasts `vn1_dev.py` cached for the same series and folds; the recipe is rebuilt from its",
        "cached members. Intervals: 95% bootstrap over series (1,000 resamples); differences: paired",
        "bootstrap over series. Classes are taken at each origin. Scaled bias is the mean over series of",
        "bias / MASE scale; relative bias is Σ(forecast - actual) / Σ actual. Positive bias = over-forecast.",
        "",
        "## All models (sorted by RMSSE)",
        "",
        "| Model | RMSSE | MASE | VN1 score | Bias (units) | Scaled bias | Relative bias | Fallbacks |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name in sorted(models, key=lambda n: models[n]["overall"]["rmsse"]["value"]):
        o = models[name]["overall"]
        fallbacks = models[name]["fallback_forecasts"]
        lines.append(
            f"| {label(name)} | {cell(o['rmsse'])} | {cell(o['mase'])} | {cell(o['vn1'])} "
            f"| {o['bias']['value']:+.2f} | {cell(o['scaled_bias'])} | {cell(o['relative_bias'])} "
            f"| {'-' if fallbacks is None else fallbacks} |"
        )
    shown = [*chronos, lightgbm, best_stat, "recipe"]
    lines += class_table(models, shown, "rmsse", "RMSSE by demand class", 3)
    lines += class_table(models, shown, "scaled_bias", "Scaled bias by demand class", 3, with_ci=True)
    lines += class_table(models, shown, "relative_bias", "Relative bias by demand class", 3, with_ci=True)
    lines += paired_section(result, chronos, [lightgbm, best_stat, "recipe"])
    lines += probabilistic_section(result["probabilistic_chronos_own_quantiles"])
    lines += cost_section(result["cost"], result["cpu_vs_mps"])
    lines += h3_section(result["h3"])
    lines += [
        "",
        "Figures: `foundation_rmsse.png` (RMSSE of every model), `foundation_bias_by_class.png` (scaled",
        "bias by class).",
        "",
    ]
    (OUT / "SUMMARY.md").write_text("\n".join(lines))


def class_table(
    models: Mapping[str, Any],
    shown: Sequence[str],
    metric: str,
    title: str,
    digits: int,
    *,
    with_ci: bool = False,
) -> list[str]:
    lines = ["", f"## {title} (class at the origin)", ""]
    if with_ci:
        lines += ["| Model | " + " | ".join(CLASSES) + " |", "|---" * (len(CLASSES) + 1) + "|"]
        for name in shown:
            values = [cell(models[name]["by_class"][c][metric], digits) for c in CLASSES]
            lines.append(f"| {label(name)} | " + " | ".join(values) + " |")
        return lines
    counts = {c: models[shown[0]]["by_class"][c]["n_series"] for c in CLASSES}
    lines += [
        "| Class | " + " | ".join(label(n) for n in shown) + " |",
        "|---" * (len(shown) + 1) + "|",
    ]
    for c in CLASSES:
        values = [f"{models[n]['by_class'][c][metric]['value']:.{digits}f}" for n in shown]
        lines.append(f"| {c} (n={counts[c]}) | " + " | ".join(values) + " |")
    return lines


def paired_section(result: Mapping[str, Any], chronos: Sequence[str], against: Sequence[str]) -> list[str]:
    paired = result["paired_differences"]
    lines = [
        "",
        "## Paired differences, Chronos minus reference (negative favours Chronos for RMSSE and MASE)",
        "",
        "| Comparison | RMSSE | MASE | Scaled bias | Series |",
        "|---|---|---|---|---|",
    ]
    names = [f"{n}_minus_{r}" for n in chronos for r in against]
    names += [f"{key}_median_minus_{key}_mean" for key in MODELS]
    for name in names:
        d = paired[name]["overall"]
        lines.append(
            f"| {name} | {diff(d['rmsse'])} | {diff(d['mase'])} | {diff(d['scaled_bias'])} "
            f"| {d['rmsse']['n_series']} |"
        )
    lightgbm = against[0]
    for metric, title in (("rmsse", "RMSSE"), ("scaled_bias", "Scaled bias")):
        lines += [
            "",
            f"{title} difference against `{lightgbm}` by class:",
            "",
            "| Variant | " + " | ".join(CLASSES) + " |",
            "|---" * (len(CLASSES) + 1) + "|",
        ]
        for name in chronos:
            by_class = paired[f"{name}_minus_{lightgbm}"]
            lines.append(
                f"| {label(name)} | " + " | ".join(diff(by_class[c][metric]) for c in CLASSES) + " |"
            )
    return lines


def probabilistic_section(scores: Mapping[str, Any]) -> list[str]:
    lines = [
        "",
        "## Chronos' own quantiles (uncalibrated; information only, no reference model scored here)",
        "",
        "| Model | Scope | Coverage of 10-90% interval (nominal 0.80) | Winkler score 80% "
        "| Scaled quantile loss |",
        "|---|---|---|---|---|",
    ]
    for key, entry in scores.items():
        for scope, values in [("overall", entry["overall"]), *entry["by_class"].items()]:
            lines.append(
                f"| {LABELS[key]} | {scope} | {cell(values['coverage_80'])} "
                f"| {cell(values['interval_score_80'], 2)} | {cell(values['sql'])} |"
            )
    return lines


def cost_section(costs: Mapping[str, Any], devices: Mapping[str, Any]) -> list[str]:
    lines = [
        "",
        "## Cost (CPU, 2 torch threads, nice 15, shared laptop)",
        "",
        "| Model | Load s | Inference s per fold (mean) | Inference s per 1,000 series | Peak RSS MB "
        "(after data load) | Load average before |",
        "|---|---|---|---|---|---|",
    ]
    for key, run in costs["chronos_cpu_runs"].items():
        folds = run["folds"].values()
        lines.append(
            f"| {LABELS[key]} | {run['load']['seconds']:.1f} "
            f"| {np.mean([f['inference_seconds'] for f in folds]):.1f} "
            f"| {np.mean([f['inference_seconds_per_1000_series'] for f in folds]):.2f} "
            f"| {run['peak_rss_mb']:.0f} ({run['peak_rss_mb_after_data']:.0f}) "
            f"| {np.mean([f['load_before'] for f in folds]):.1f} |"
        )
    lines += [
        "",
        "Backtest seconds per fold (fit and predict, 2,500 series) recorded by `vn1_dev.py`, for scale:",
        "",
    ]
    for name, entry in costs["vn1_dev_backtest_seconds"].items():
        seconds = entry["seconds_per_fold"].values()
        lines.append(f"* `{name}`: {np.mean(list(seconds)):.1f} s per fold (mean of {len(seconds)} folds)")
    if devices:
        lines += ["", "CPU against MPS (Apple GPU):", ""]
        for key, entry in devices.items():
            seconds = "; ".join(
                f"{fold}: CPU {s['cpu']:.1f}s, MPS {s['mps']:.1f}s"
                for fold, s in entry["inference_seconds"].items()
            )
            lines.append(
                f"* {LABELS[key]} ({', '.join(entry['folds'])}): inference {seconds}; largest absolute "
                f"difference of the mean forecast {entry['max_abs_difference_mean']:.2e} units "
                f"(mean {entry['mean_abs_difference_mean']:.2e}); peak RSS CPU "
                f"{entry['peak_rss_mb']['cpu']:.0f} MB, MPS {entry['peak_rss_mb']['mps']:.0f} MB "
                "(unified memory: GPU allocations are not all counted in RSS)."
            )
    return lines


def h3_section(verdict: Mapping[str, Any]) -> list[str]:
    lines = [
        "",
        "## H3 on development data",
        "",
        f"Rule, {verdict['rule']}",
        "",
        f"| Variant | RMSSE minus `{verdict['lightgbm_reference']}` | Matches or beats | Scaled bias, "
        "intermittent | Under-forecasts intermittent | Scaled bias, lumpy | Refutes H3 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, v in verdict["variants"].items():
        lines.append(
            f"| {label(name)} | {diff(v['rmsse_minus_lightgbm'])} | {v['matches_or_beats_lightgbm']} "
            f"| {cell(v['scaled_bias_intermittent'])} | {v['under_forecasts_intermittent']} "
            f"| {cell(v['scaled_bias_lumpy'])} | {v['refutes_h3']} |"
        )
    outcome = "refuted" if verdict["h3_refuted"] else "not refuted"
    lines += [
        "",
        f"**H3 is {outcome} on development data** by this rule.",
        "",
        "Sensitivity, added after the results were seen (not part of the rule): with the pooled relative",
        "bias on intermittent series in place of the scaled bias,",
        "",
        "| Variant | Relative bias, intermittent | Under-forecasts | Relative bias, lumpy | Refutes H3 |",
        "|---|---|---|---|---|",
    ]
    for name, v in verdict["variants"].items():
        lines.append(
            f"| {label(name)} | {cell(v['relative_bias_intermittent'])} "
            f"| {v['sensitivity_under_forecasts_intermittent_relative_bias']} "
            f"| {cell(v['relative_bias_lumpy'])} | {v['sensitivity_refutes_h3_relative_bias']} |"
        )
    outcome = "refuted" if verdict["sensitivity_h3_refuted_relative_bias"] else "not refuted"
    beaten = ", ".join(label(n) for n in verdict["first_clause_contradicted_by"]) or "none"
    lines += [
        "",
        f"With that measure H3 would be {outcome}. Variants whose RMSSE is reliably below LightGBM's (which",
        f"contradicts H3's first clause, 'do not beat a tuned LightGBM', on its own): {beaten}.",
    ]
    return lines


COLORS = {
    "baseline": "#9c9c9c",
    "statistical": "#257de0",
    "lightgbm": "#f47230",
    "recipe": "#00b894",
    "foundation": "#6a4ce2",
}
MODEL_COLORS = {"chronos_bolt_small": "#6a4ce2", "chronos_2": "#00b894"}


def family(name: str, setup: Mapping[str, Any]) -> str:
    if name.startswith(tuple(MODELS)):
        return "foundation"
    if name == setup["lightgbm"]:
        return "lightgbm"
    if name == "recipe":
        return "recipe"
    if name in {"naive", "ma13", "zero"}:
        return "baseline"
    return "statistical"


def tidy(ax: Any) -> None:
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.set_axisbelow(True)


def figure_rmsse(reports: Mapping[str, Any], setup: Mapping[str, Any]) -> None:
    names = sorted(reports, key=lambda n: reports[n]["overall"]["rmsse"]["value"], reverse=True)
    fig, ax = plt.subplots(figsize=(7, 0.34 * len(names) + 1.3))
    for i, name in enumerate(names):
        e = reports[name]["overall"]["rmsse"]
        color = COLORS[family(name, setup)]
        ax.plot([e["ci_low"], e["ci_high"]], [i, i], color=color, linewidth=2, solid_capstyle="round")
        ax.plot(e["value"], i, "o", color=color, markersize=7, markeredgecolor="white", markeredgewidth=1.5)
    ax.set_yticks(range(len(names)), [label(n) for n in names], fontsize=8)
    ax.set_xlabel("Mean RMSSE, 4 development folds (95% bootstrap CI)", fontsize=9)
    ax.set_title("VN1 development: zero-shot Chronos against cached models", fontsize=10, loc="left")
    ax.grid(axis="x", color="#e5e5e5", linewidth=0.8)
    tidy(ax)
    used = dict.fromkeys(family(n, setup) for n in names)
    handles = [Line2D([], [], marker="o", color=COLORS[f], linestyle="", label=f) for f in used]
    ax.legend(handles=handles, frameon=False, fontsize=8, loc="lower right")
    fig.tight_layout()
    fig.savefig(OUT / "foundation_rmsse.png", dpi=150)
    plt.close(fig)


def figure_bias(reports: Mapping[str, Any], setup: Mapping[str, Any]) -> None:
    series = [(f"{key}_{point}", MODEL_COLORS[key], point == "mean") for key in MODELS for point in POINTS]
    series += [
        (setup["lightgbm"], COLORS["lightgbm"], True),
        (setup["best_statistical"], COLORS["statistical"], True),
    ]
    offsets = np.linspace(-0.3, 0.3, len(series))
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    ax.axhline(0, color="#666666", linewidth=0.8)
    for (name, color, filled), offset in zip(series, offsets, strict=True):
        for i, demand_class in enumerate(CLASSES):
            e = reports[name]["by_class"][demand_class]["scaled_bias"]
            ax.plot([i + offset] * 2, [e["ci_low"], e["ci_high"]], color=color, linewidth=2)
            ax.plot(
                i + offset,
                e["value"],
                "o",
                markersize=7,
                color=color,
                markerfacecolor=color if filled else "white",
                markeredgewidth=1.5,
                label=label(name) if i == 0 else None,
            )
    ax.set_xticks(range(len(CLASSES)), CLASSES, fontsize=9)
    ax.set_ylabel("Scaled bias: mean of bias / MASE scale\n(95% CI; below 0 = under-forecast)", fontsize=8)
    ax.set_title("VN1 development: forecast bias by demand class at the origin", fontsize=10, loc="left")
    ax.grid(axis="y", color="#e5e5e5", linewidth=0.8)
    tidy(ax)
    ax.legend(frameon=False, fontsize=7, ncol=2)
    fig.tight_layout()
    fig.savefig(OUT / "foundation_bias_by_class.png", dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("stage", choices=("forecast", "report"))
    parser.add_argument("--model", choices=tuple(MODELS), help="forecast stage: the model to run")
    parser.add_argument("--device", choices=("cpu", "mps"), default="cpu")
    parser.add_argument("--folds", nargs="*", choices=[f.name for f in VN1_DEV_FOLDS], help="default: all")
    args = parser.parse_args()
    panel = development_panel()
    if args.stage == "forecast":
        if args.model is None:
            parser.error("forecast needs --model")
        folds = [f for f in VN1_DEV_FOLDS if not args.folds or f.name in args.folds]
        forecast(panel, args.model, args.device, folds)
    else:
        report(panel)


if __name__ == "__main__":
    main()
