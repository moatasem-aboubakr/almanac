"""VN1 final test (PROTOCOL.md rules 3 and 4): phase 2 forecast from phases 0 and 1 with the frozen engine.

The production configuration was frozen at git tag ``frozen-1.1.0`` (engine 1.1.0,
``research/results/FROZEN_CONFIG.json``) before this file was written. The frozen configuration is
``engine.pipeline.forecast(history, ForecastConfig())`` with its defaults; nothing here changes it, and no
number computed here is used to change it.

Stages (run from the repo root with ``PYTHONPATH=backend/src:.``, one process at a time):

``frozen --scope subsample|full``
    Checks that the installed engine is the frozen one (version, ``ForecastConfig`` defaults, production
    recipe, registry LightGBM), then forecasts the 13 weeks of phase 2 (origin 2024-01-01) from phases 0
    and 1 with the frozen pipeline, once, on (a) the fixed class-stratified 2,500-series subsample
    (``research.common.vn1_subsample``, seed 0, the series of every development experiment) or (b) all
    15,053 series. Scores point metrics (RMSSE, MASE, MAE, bias, VN1 score, scaled and relative bias) and
    the PIT coverage, Winkler score and SQL of the published quantiles (single weeks) and of path sums
    (4, 8 and 13 weeks, read at the sum map's levels, as ``final_config.confirm_stage``), overall and per
    demand class at the origin. ``full`` also writes the submission file in the official layout and scores
    it with the official ``vn1_score.py``, and places it among the published results. A stage refuses to
    run twice (each scope is scored once).

``candidates`` (post-freeze, PROTOCOL.md rule 4; requires the subsample's frozen result)
    Every development candidate of ``vn1_dev.py`` (baselines, statistical models, the six LightGBM
    variants) at the phase 2 origin on the subsample, cached under ``research/.cache/vn1_final``; and the
    pipeline with the engine 1.0.0 calibration (``legacy``: no residual cap, no recalibration) and with
    the cap but no recalibration (``cap99``), for the calibration comparison.

``chronos --model chronos_bolt_small|chronos_2`` (post-freeze; a separate process per model, LightGBM is
    never imported) Zero-shot Chronos on the subsample through ``research/forecasters/chronos.py``, with
    the settings of ``foundation.py`` (CPU, 2 torch threads, batches of 256).

``report``
    The post-freeze table (every candidate, the interim recipe, the equal-weight combinations, the recipe
    rebuilt from its cached members, Chronos mean and median), paired differences against the frozen
    pipeline, failure cases on the full panel, figures, ``research/results/final/vn1_final.json`` and
    ``research/results/final/SUMMARY.md``.

Intervals: 95% bootstrap over series (1,000 resamples, seed 0); differences paired over series.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd

from almanac.engine.backtest import run_backtest
from almanac.engine.classify import classify
from almanac.engine.metrics import ORIGIN, SCALE_MASE, SCALE_RMSSE
from almanac.engine.models.base import MEAN, STEP
from almanac.engine.types import IN_STOCK, PERIOD, PRICE, SERIES, TARGET, ForecastConfig
from research.common import (
    BOOTSTRAP_RESAMPLES,
    HORIZON,
    RESULTS,
    ROOT,
    VN1_FINAL_ORIGIN,
    VN1_SUBSAMPLE_SIZE,
    Fold,
    load_vn1_final,
    paired_difference,
    timed,
    vn1_subsample,
    write_result,
)

CACHE = ROOT / ".cache" / "vn1_final"
OUT = RESULTS / "final"
RAW = ROOT / "data" / "raw" / "vn1"
FROZEN_JSON = RESULTS / "FROZEN_CONFIG.json"
FINAL_FOLD = Fold("phase2", VN1_FINAL_ORIGIN)
CONTRACT = (SERIES, PERIOD, TARGET, PRICE, IN_STOCK)
DEMAND_CLASS = "demand_class"
CLASSES = ("smooth", "erratic", "intermittent", "lumpy", "short")
SCOPES = ("subsample", "full")
CHUNK = 2500
SEED = 0
VN1_IDS = ["Client", "Warehouse", "Product"]
PUBLISHED = {
    "1st: Jakub Figura and Philip Stubbs": 0.463746,
    "2nd: Justin Furlotte": 0.465685,
    "3rd: Arsa Nikzad": 0.475784,
    "4th: Antoine Schwartz": 0.477434,
    "5th: An Hoang": 0.480808,
    "Naive forecast (benchmark)": 0.506970,
    "12-week moving average (benchmark)": 0.804585,
}
PUBLISHED_FILES = {
    "1st: Jakub Figura and Philip Stubbs": "Top 5 forecasts/1st - Jakub Figura and Philip Stubbs.csv",
    "2nd: Justin Furlotte": "Top 5 forecasts/2nd - Justin Furlotte.csv",
    "3rd: Arsa Nikzad": "Top 5 forecasts/3rd - Arsa Nikzad.csv",
    "4th: Antoine Schwartz": "Top 5 forecasts/4th - Antoine Schwartz.csv",
    "5th: An Hoang": "Top 5 forecasts/5th - An Hoang.csv",
    "Naive forecast (benchmark)": "Benchmarks/Benchmark Phase 2 - Naive.csv",
    "12-week moving average (benchmark)": "Benchmarks/Benchmark Phase 2 - MA12.csv",
}
PIPELINE_VARIANTS = ("cap99", "legacy")
CHRONOS = ("chronos_bolt_small", "chronos_2")


# --- data ---------------------------------------------------------------------------------------------


def subsample_ids(history: pd.DataFrame) -> list[str]:
    """The fixed development subsample (classes at the first dev origin, seed 0)."""
    return sorted(vn1_subsample(history)[SERIES].unique())


def final_data(scope: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """History (phases 0 and 1, every column) and phase 2 actuals of the scope's series."""
    history, actuals = load_vn1_final()
    if scope == "subsample":
        ids = subsample_ids(history)
        history = history.loc[history[SERIES].isin(ids)].reset_index(drop=True)
        actuals = actuals.loc[actuals[SERIES].isin(ids)].reset_index(drop=True)
    assert history[PERIOD].max() == VN1_FINAL_ORIGIN
    assert actuals[PERIOD].min() > VN1_FINAL_ORIGIN
    assert actuals[TARGET].notna().all()
    return history, actuals


def backtest_panel(history: pd.DataFrame, actuals: pd.DataFrame) -> pd.DataFrame:
    """History plus the phase 2 actuals (no price, in stock, static columns copied), for ``run_backtest``,
    which fits on the weeks up to the origin only and reads the later weeks as actuals."""
    static = [c for c in history.columns if c.startswith("static_")]
    statics = history.groupby(SERIES)[static].first()
    future = actuals.assign(**{PRICE: np.nan, IN_STOCK: True}).join(statics, on=SERIES)
    panel = pd.concat([history, future[history.columns]], ignore_index=True)
    return panel.sort_values([SERIES, PERIOD], ignore_index=True)


def origin_classes(history: pd.DataFrame) -> pd.DataFrame:
    classes = classify(history, min_history=ForecastConfig().min_history)
    return classes[[SERIES, DEMAND_CLASS]].assign(**{ORIGIN: VN1_FINAL_ORIGIN})


# --- the frozen configuration -------------------------------------------------------------------------


def verify_frozen() -> dict[str, Any]:
    """Stop unless the installed engine is the frozen configuration."""
    from almanac.engine import ENGINE_VERSION  # noqa: PLC0415
    from almanac.engine.pipeline import PRODUCTION_RECIPE  # noqa: PLC0415
    from research.experiments import vn1_dev  # noqa: PLC0415

    frozen = json.loads(FROZEN_JSON.read_text())
    config = json.loads(json.dumps(dataclasses.asdict(ForecastConfig())))
    recipe = json.loads(json.dumps(PRODUCTION_RECIPE.to_json()))
    checks = {
        "engine_version": frozen["engine_version"] == ENGINE_VERSION,
        "forecast_config": config == frozen["forecast_config"],
        "recipe": recipe == frozen["recipe"],
    }
    vn1_dev.check_registry_matches(frozen["lightgbm_variant"]["name"])
    checks["registry_lightgbm"] = True
    if not all(checks.values()):
        raise SystemExit(f"the installed engine is not the frozen configuration: {checks}")
    git = subprocess.run(
        ["git", "diff", "--quiet", "frozen-1.1.0", "--", "src"],  # noqa: S607
        cwd=ROOT.parent / "backend",
        check=False,
    )
    checks["backend_src_equals_tag_frozen-1.1.0"] = git.returncode == 0
    if git.returncode != 0:
        raise SystemExit("backend/src differs from tag frozen-1.1.0")
    return checks


def output_chunks(output: Any) -> list[Any]:
    """Slices of a ``ForecastOutput`` of at most ``CHUNK`` series (scoring all paths at once in float64
    would need several GB)."""
    index = output.series_index
    expected = np.repeat(index.to_numpy(), HORIZON)
    assert (output.forecasts[SERIES].to_numpy() == expected).all()
    chunks = []
    for start in range(0, len(index), CHUNK):
        stop = min(start + CHUNK, len(index))
        chunks.append(
            SimpleNamespace(
                series_index=index[start:stop],
                forecasts=output.forecasts.iloc[start * HORIZON : stop * HORIZON],
                sample_paths=output.sample_paths[start:stop],
                series_report=output.series_report,
                report=output.report,
            )
        )
    return chunks


def score_output(
    output: Any, history: pd.DataFrame, actuals: pd.DataFrame, *, recalibrated: bool
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Point rows and per-target interval scores of one pipeline forecast (``final_config``'s scoring)."""
    from research.experiments.final_config import pipeline_scores  # noqa: PLC0415

    train = history[list(CONTRACT)]
    points, scores = [], []
    for chunk in output_chunks(output):
        p, s = pipeline_scores(chunk, actuals, train, recalibrated=recalibrated)
        points.append(p)
        scores.append(s.assign(**{ORIGIN: VN1_FINAL_ORIGIN}))
    point_rows = pd.concat(points, ignore_index=True)
    classes = output.series_report.set_index(SERIES)[DEMAND_CLASS].astype(str)
    point_rows[DEMAND_CLASS] = classes.reindex(point_rows[SERIES]).to_numpy()
    return point_rows, pd.concat(scores, ignore_index=True)


def point_report(rows: pd.DataFrame) -> tuple[dict[str, Any], pd.DataFrame]:
    """Point and bias metrics overall and per class (``foundation.summarize``), and per-series values."""
    from research.experiments.foundation import summarize  # noqa: PLC0415

    overall, per_series = summarize(rows)
    by_class = {c: summarize(group)[0] for c, group in rows.groupby(DEMAND_CLASS, sort=True)}
    return {"overall": overall, "by_class": by_class}, per_series


def coverage_report(scores: pd.DataFrame) -> dict[str, Any]:
    from research.experiments import calibration as cal  # noqa: PLC0415

    summary = cal.summarize(scores)
    return summary | {"h4": cal.h4_verdict(summary)}


def peak_rss_mb() -> float:
    from research.experiments.foundation import peak_rss_mb as peak  # noqa: PLC0415

    return round(peak(), 1)


def frozen_stage(scope: str) -> None:
    result_path = OUT / f"vn1_frozen_{scope}.json"
    if result_path.exists():
        raise SystemExit(f"{result_path} exists: the {scope} final test was already scored once")
    from almanac.engine.pipeline import forecast  # noqa: PLC0415

    checks = verify_frozen()
    history, actuals = final_data(scope)
    train = history[list(CONTRACT)]
    print(f"frozen pipeline on {train[SERIES].nunique():,} series ({scope})", flush=True)
    with timed() as clock:
        output = forecast(train, ForecastConfig(), n_jobs=1)
    rss = peak_rss_mb()
    print(f"  forecast: {clock['seconds']} s, peak RSS {rss} MB", flush=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    output.forecasts.to_parquet(CACHE / f"frozen_{scope}_forecasts.parquet", index=False)
    output.series_report.to_parquet(CACHE / f"frozen_{scope}_series_report.parquet", index=False)
    with timed() as score_clock:
        points, scores = score_output(output, history, actuals, recalibrated=True)
    points.to_parquet(CACHE / f"frozen_{scope}_points.parquet", index=False)
    scores.to_parquet(CACHE / f"frozen_{scope}_scores.parquet", index=False)
    point, _ = point_report(points)
    coverage = coverage_report(scores)
    result: dict[str, Any] = {
        "description": f"FINAL TEST: frozen engine.pipeline.forecast, VN1 phase 2 from phases 0+1, {scope}",
        "scope": scope,
        "subsample": f"research.common.vn1_subsample: {VN1_SUBSAMPLE_SIZE} series, seed 0"
        if scope == "subsample"
        else "all series",
        "origin": VN1_FINAL_ORIGIN,
        "horizon": HORIZON,
        "frozen_checks": checks,
        "config": dataclasses.asdict(ForecastConfig()),
        "n_series_forecast": len(output.series_index),
        "n_series_scored": int(points[SERIES].nunique()),
        "class_counts": output.report["class_counts"],
        "models_used": output.report["models_used"],
        "fallbacks": output.report["fallbacks"],
        "calibration_report": output.report["calibration"],
        "point": point,
        "coverage": coverage,
        "cost": {
            "forecast": clock,
            "scoring": score_clock,
            "peak_rss_mb": rss,
            "stage_timings": output.report.get("timings_seconds"),
        },
    }
    if scope == "full":
        result["official"] = official_submission(output)
    write_result(f"final/vn1_frozen_{scope}", result)
    o = point["overall"]
    print(
        f"  RMSSE {o['rmsse']['value']:.4f} VN1 {o['vn1']['value']:.4f} "
        f"coverage weeks 80/90 {coverage['overall']['weeks']['pit_80']['value']:.3f}/"
        f"{coverage['overall']['weeks']['pit_90']['value']:.3f}",
        flush=True,
    )


# --- official submission (full scope) -----------------------------------------------------------------


def official_module() -> Any:
    """The official ``vn1_score.py``, unmodified, imported from its file."""
    spec = importlib.util.spec_from_file_location("vn1_score_official", RAW / "vn1_score.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def official_submission(output: Any) -> dict[str, Any]:
    """Write the submission in the layout of ``Phase 2 - Sales.csv``, score it with the official script
    (command line and function), and compare it with the published phase 2 forecasts."""
    module = official_module()
    sales = module.read_weekly(RAW / "Phase 2 - Sales.csv")
    wide = output.forecasts.pivot(index=SERIES, columns=STEP, values=MEAN)
    ids = pd.Index(["-".join(str(v) for v in key) for key in sales.index], name=SERIES)
    missing = ids.difference(wide.index)
    if len(missing):
        raise SystemExit(f"{len(missing)} series have no forecast")
    values = wide.reindex(ids).to_numpy(dtype="float64")
    assert np.isfinite(values).all()
    assert (values >= 0).all()
    submission = pd.DataFrame(
        values, index=sales.index, columns=[d.strftime("%Y-%m-%d") for d in sales.columns]
    )
    path = OUT / "vn1_phase2_submission.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    submission.reset_index().to_csv(path, index=False, float_format="%.6f")
    printed = subprocess.run(  # noqa: S603 - the interpreter running this script and a verified local file
        [sys.executable, "-I", str(RAW / "vn1_score.py"), str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    (OUT / "vn1_score_output.txt").write_text(printed)
    print(printed, flush=True)
    ours = module.align(module.read_weekly(path), sales)
    value, mae, bias = module.score(ours, sales)
    y = sales.to_numpy(dtype="float64")

    def totals(forecast: np.ndarray) -> np.ndarray:
        e = forecast - y
        return np.column_stack([np.abs(e).sum(axis=1), e.sum(axis=1), y.sum(axis=1)])

    def statistic(t: np.ndarray) -> np.ndarray:
        result: np.ndarray = (t[..., 0] + np.abs(t[..., 1])) / t[..., 2]
        return result

    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, len(y), size=(BOOTSTRAP_RESAMPLES, len(y)))
    t_ours = totals(ours.to_numpy(dtype="float64"))
    boot_ours = statistic(t_ours[draws].sum(axis=1))
    others: dict[str, Any] = {}
    for name, file in PUBLISHED_FILES.items():
        forecast = module.align(module.read_weekly(RAW / file), sales, file).to_numpy(dtype="float64")
        s, m, b = module.score(pd.DataFrame(forecast), sales)
        t_other = totals(forecast)
        boot_other = statistic(t_other[draws].sum(axis=1))
        difference = boot_ours - boot_other
        others[name] = {
            "published": PUBLISHED[name],
            "recomputed": {"score": s, "mae_pct": m, "bias_pct": b},
            "almanac_minus_this": {
                "mean_difference": float(value - s),
                "ci_low": float(np.quantile(difference, 0.025)),
                "ci_high": float(np.quantile(difference, 0.975)),
            },
        }
    better_than = [n for n, v in PUBLISHED.items() if value < v]
    return {
        "submission_file": str(path.relative_to(ROOT.parent)),
        "score": value,
        "mae_pct": mae,
        "bias_pct": bias,
        "score_ci_bootstrap_over_series": {
            "ci_low": float(np.quantile(boot_ours, 0.025)),
            "ci_high": float(np.quantile(boot_ours, 0.975)),
        },
        "official_script_output": printed,
        "published": others,
        "placement": {
            "better_than": better_than,
            "worse_than": [n for n, v in PUBLISHED.items() if value >= v],
            "rank_among_published_top5": 1
            + sum(1 for n, v in PUBLISHED.items() if v <= value and n[0].isdigit()),
        },
    }


# --- post-freeze candidates ---------------------------------------------------------------------------


def cache_path(name: str) -> Path:
    return CACHE / f"{name}__{FINAL_FOLD.name}.parquet"


def require_frozen_subsample() -> None:
    if not (OUT / "vn1_frozen_subsample.json").exists():
        raise SystemExit("score the frozen configuration first: vn1_final.py frozen --scope subsample")


def candidates_stage(names: Sequence[str] | None) -> None:
    require_frozen_subsample()
    from almanac.engine.pipeline import forecast  # noqa: PLC0415
    from research.experiments import vn1_dev  # noqa: PLC0415

    history, actuals = final_data("subsample")
    panel = backtest_panel(history, actuals)
    end = VN1_FINAL_ORIGIN + pd.Timedelta(weeks=HORIZON)
    assert panel[PERIOD].max() == end
    models = list(names or [*vn1_dev.BASELINES, *vn1_dev.STATISTICAL, *vn1_dev.GBM_VARIANTS])
    for name in models:
        path = cache_path(name)
        if path.exists():
            continue
        data = vn1_dev.model_input(panel, name)
        model = vn1_dev.build(name)
        with timed() as clock:
            rows = run_backtest(data, [model], origins=[VN1_FINAL_ORIGIN], horizon=HORIZON)
        rows.to_parquet(path, index=False)
        path.with_suffix(".json").write_text(json.dumps({"model": name, **clock}, indent=2))
        print(f"  {name:28s} {clock['seconds']:7.1f}s", flush=True)
    if names:
        return
    frozen = ForecastConfig()
    configs = {
        "cap99": dataclasses.replace(frozen, recalibrate=False),
        "legacy": dataclasses.replace(frozen, residual_cap_quantile=None, recalibrate=False),
    }
    for name, config in configs.items():
        if (CACHE / f"pipeline_{name}_scores.parquet").exists():
            continue
        with timed() as clock:
            output = forecast(history[list(CONTRACT)], config, n_jobs=1)
        points, scores = score_output(output, history, actuals, recalibrated=False)
        points.to_parquet(CACHE / f"pipeline_{name}_points.parquet", index=False)
        scores.to_parquet(CACHE / f"pipeline_{name}_scores.parquet", index=False)
        (CACHE / f"pipeline_{name}.json").write_text(json.dumps({"config": name, **clock}, indent=2))
        print(f"  pipeline {name}: {clock['seconds']} s", flush=True)


def chronos_stage(key: str) -> None:
    require_frozen_subsample()
    from research.experiments import foundation  # noqa: PLC0415

    history, actuals = final_data("subsample")
    panel = backtest_panel(history, actuals)
    foundation.CACHE = CACHE  # the final-test cache; the development cache is not touched
    foundation.forecast(panel, key, "cpu", [FINAL_FOLD])
    assert "lightgbm" not in sys.modules


# --- report -------------------------------------------------------------------------------------------


def load_candidates() -> tuple[pd.DataFrame, list[str], dict[str, int]]:
    """Wide frame of every post-freeze candidate's mean (fallback chain applied, as in vn1_dev)."""
    from research.experiments import vn1_dev  # noqa: PLC0415

    singles = [*vn1_dev.BASELINES, *vn1_dev.STATISTICAL, *vn1_dev.GBM_VARIANTS]
    frames = [pd.read_parquet(cache_path(name)) for name in singles]
    for key in CHRONOS:
        rows = pd.read_parquet(CACHE / f"{key}@cpu__{FINAL_FOLD.name}.parquet")
        for point in ("mean", "median"):
            frames.append(
                rows[[c for c in rows.columns if c != MEAN]].assign(
                    **{MEAN: rows[point], "model": f"{key}_{point}"}
                )[frames[0].columns]
            )
    long = pd.concat(frames, ignore_index=True)
    names = [*singles, *(f"{k}_{p}" for k in CHRONOS for p in ("mean", "median"))]
    frame, fallbacks = vn1_dev.with_fallback(long, names)
    return frame, names, fallbacks


def scaled_bias_by_class(rows: pd.DataFrame) -> dict[str, Any]:
    from research.experiments.foundation import summarize  # noqa: PLC0415

    return {
        c: {k: summarize(g)[0][k] for k in ("scaled_bias", "relative_bias", "rmsse")}
        for c, g in rows.groupby(DEMAND_CLASS, sort=True)
    }


def post_freeze() -> dict[str, Any]:
    from almanac.engine.pipeline import INTERIM_RECIPE  # noqa: PLC0415
    from research.experiments import vn1_dev  # noqa: PLC0415
    from research.experiments.final_config import paired_vn1  # noqa: PLC0415

    recipe_json = json.loads((RESULTS / "vn1" / "recipe.json").read_text())
    variant = recipe_json["lightgbm_variant"]["name"]
    history, _ = final_data("subsample")
    frame, names, fallbacks = load_candidates()
    frame = frame.merge(origin_classes(history), on=[ORIGIN, SERIES], how="left", validate="many_to_one")
    classes = frame[DEMAND_CLASS]
    frame[vn1_dev.LIGHTGBM] = frame[variant]
    routes = vn1_dev.candidate_routes([*vn1_dev.BASELINES, *vn1_dev.STATISTICAL, vn1_dev.LIGHTGBM])
    rows: dict[str, pd.DataFrame] = {}
    for name in names:
        rows[name] = vn1_dev.rows_for(frame, vn1_dev.single(((name, 1.0),)), classes)
    for name, route in routes.items():
        if "+" in name:
            rows[name] = vn1_dev.rows_for(frame, vn1_dev.single(route), classes)
    rows["interim_recipe"] = vn1_dev.rows_for(frame, dict(INTERIM_RECIPE.routes), classes)
    recipe_routes = {c: tuple((str(n), float(w)) for n, w in r) for c, r in recipe_json["recipe"].items()}
    rows["recipe_from_members"] = vn1_dev.rows_for(frame, recipe_routes, classes)

    frozen_points = pd.read_parquet(CACHE / "frozen_subsample_points.parquet")
    keys = [ORIGIN, SERIES, STEP]
    frozen_rows = frozen_points[[*keys, TARGET, SCALE_MASE, SCALE_RMSSE, DEMAND_CLASS, MEAN]]
    rows["FROZEN (pipeline)"] = frozen_rows
    for name in PIPELINE_VARIANTS:
        p = pd.read_parquet(CACHE / f"pipeline_{name}_points.parquet")
        assert np.allclose(p[MEAN].to_numpy(), frozen_rows[MEAN].to_numpy())
    check = frozen_rows.merge(rows["recipe_from_members"][[*keys, MEAN]], on=keys, suffixes=("", "_members"))
    max_member_difference = float((check[MEAN] - check["mean_members"]).abs().max())
    class_check = (
        check[DEMAND_CLASS]
        == frame.set_index(keys).loc[pd.MultiIndex.from_frame(check[keys]), DEMAND_CLASS].to_numpy()
    ).mean()

    from research.experiments.foundation import summarize  # noqa: PLC0415

    reports: dict[str, Any] = {}
    per_series: dict[str, pd.DataFrame] = {}
    for name, r in rows.items():
        overall, ps = summarize(r)
        reports[name] = {"overall": overall}
        per_series[name] = ps
        print(
            f"  {name:32s} RMSSE {overall['rmsse']['value']:.4f} VN1 {overall['vn1']['value']:.4f}",
            flush=True,
        )
    reference = "FROZEN (pipeline)"
    for name, r in rows.items():
        if name == reference:
            continue
        reports[name]["minus_frozen"] = {
            "rmsse": paired_difference(per_series[name]["rmsse"], per_series[reference]["rmsse"]),
            "mase": paired_difference(per_series[name]["mase"], per_series[reference]["mase"]),
            "vn1": paired_vn1(r, rows[reference]),
        }
    for name in (
        reference,
        variant,
        "imapa",
        "tsb",
        "interim_recipe",
        "lightgbm+auto_theta",
        *(f"{k}_{p}" for k in CHRONOS for p in ("mean", "median")),
    ):
        reports[name]["by_class"] = scaled_bias_by_class(rows[name])
    class_diffs = {}
    for name in (variant, *(f"{k}_median" for k in CHRONOS)):
        entry = {}
        for c in CLASSES:
            members = classes.loc[classes == c]
            ids = frame.loc[members.index, SERIES].unique()
            entry[c] = paired_difference(
                per_series[name]["rmsse"].reindex(ids), per_series[reference]["rmsse"].reindex(ids)
            )
        class_diffs[name] = entry
    # Hypotheses evaluated on the final test (post-freeze, for the record only)
    best_stat = min(vn1_dev.STATISTICAL, key=lambda n: reports[n]["overall"]["rmsse"]["value"])
    h1 = {
        "lightgbm": variant,
        "best_statistical_on_final": best_stat,
        "lightgbm_minus_imapa_rmsse": paired_difference(
            per_series[variant]["rmsse"], per_series["imapa"]["rmsse"]
        ),
        "lightgbm_minus_best_statistical_rmsse": paired_difference(
            per_series[variant]["rmsse"], per_series[best_stat]["rmsse"]
        ),
    }
    gains = {}
    for c in CLASSES:
        lgb = reports[variant]["by_class"][c]["rmsse"]["value"]
        ref = reports["imapa"]["by_class"][c]["rmsse"]["value"]
        gains[c] = 1 - lgb / ref
    h2 = {
        "relative_gain_vs_imapa": gains,
        "dense_mean": float(np.mean([gains["smooth"], gains["erratic"]])),
        "sparse_mean": float(np.mean([gains["intermittent"], gains["lumpy"]])),
    }
    h3 = {}
    for key in CHRONOS:
        for point in ("mean", "median"):
            name = f"{key}_{point}"
            d = paired_difference(per_series[name]["rmsse"], per_series[variant]["rmsse"])
            bias = reports[name]["by_class"]["intermittent"]["scaled_bias"]
            h3[name] = {
                "rmsse_minus_lightgbm": d,
                "matches_or_beats": d["ci_low"] <= 0,
                "scaled_bias_intermittent": bias,
                "under_forecasts_intermittent": bias["ci_high"] < 0,
                "refutes": d["ci_low"] <= 0 and not bias["ci_high"] < 0,
            }
    timings = {}
    for name in [*vn1_dev.BASELINES, *vn1_dev.STATISTICAL, *vn1_dev.GBM_VARIANTS]:
        timings[name] = json.loads(cache_path(name).with_suffix(".json").read_text())
    for key in CHRONOS:
        timings[key] = json.loads((CACHE / f"{key}@cpu__run.json").read_text())
    for name in PIPELINE_VARIANTS:
        timings[f"pipeline_{name}"] = json.loads((CACHE / f"pipeline_{name}.json").read_text())
    return {
        "label": "POST-FREEZE: scored after the configuration was frozen and the frozen result computed; "
        "never used for any choice (PROTOCOL.md rule 4)",
        "lightgbm_variant": variant,
        "fallback_forecasts": fallbacks,
        "recipe_from_members_max_abs_difference_vs_pipeline": max_member_difference,
        "class_agreement_pipeline_vs_classify": float(class_check),
        "models": reports,
        "rmsse_minus_frozen_by_class": class_diffs,
        "hypotheses_on_final_test": {"H1": h1, "H2": h2, "H3": h3},
        "timings": timings,
    }


def calibration_comparison() -> dict[str, Any]:
    out = {}
    for name in ("frozen", *PIPELINE_VARIANTS):
        file = "frozen_subsample_scores.parquet" if name == "frozen" else f"pipeline_{name}_scores.parquet"
        out[name] = coverage_report(pd.read_parquet(CACHE / file))
    return out


def failure_cases() -> dict[str, Any]:
    """Where the frozen forecast fails on the full panel: concentration of the VN1 error, the series with
    the largest absolute error totals and the largest under- and over-forecasts."""
    points = pd.read_parquet(CACHE / "frozen_full_points.parquet")
    report = pd.read_parquet(CACHE / "frozen_full_series_report.parquet").set_index(SERIES)
    history, _ = load_vn1_final()
    e = points[MEAN] - points[TARGET]
    per = (
        pd.DataFrame(
            {"abs_e": e.abs(), "e": e, "y": points[TARGET], "f": points[MEAN], SERIES: points[SERIES]}
        )
        .groupby(SERIES)
        .sum()
    )
    total_abs, total_y = per["abs_e"].sum(), per["y"].sum()
    ranked = per.sort_values("abs_e", ascending=False)
    share = ranked["abs_e"].cumsum() / total_abs
    recent = (
        history.loc[history[PERIOD] > VN1_FINAL_ORIGIN - pd.Timedelta(weeks=13)].groupby(SERIES)[TARGET].sum()
    )
    year = (
        history.loc[history[PERIOD] > VN1_FINAL_ORIGIN - pd.Timedelta(weeks=52)].groupby(SERIES)[TARGET].sum()
    )
    last_year_same = (
        history.loc[
            (history[PERIOD] > VN1_FINAL_ORIGIN - pd.Timedelta(weeks=52))
            & (history[PERIOD] <= VN1_FINAL_ORIGIN - pd.Timedelta(weeks=39))
        ]
        .groupby(SERIES)[TARGET]
        .sum()
    )

    def describe(ids: Sequence[str]) -> list[dict[str, Any]]:
        return [
            {
                SERIES: sid,
                "class": str(report.loc[sid, DEMAND_CLASS]),
                "model": str(report.loc[sid, "model"]),
                "history_weeks": int(report.loc[sid, "history_weeks"]),
                "forecast_13w": float(per.loc[sid, "f"]),
                "actual_13w": float(per.loc[sid, "y"]),
                "sales_last_13w_before_origin": float(recent.get(sid, 0.0)),
                "sales_last_52w_before_origin": float(year.get(sid, 0.0)),
                "sales_same_13w_last_year": float(last_year_same.get(sid, 0.0)),
                "abs_error": float(per.loc[sid, "abs_e"]),
                "share_of_total_abs_error": float(per.loc[sid, "abs_e"] / total_abs),
            }
            for sid in ids
        ]

    by_class = (
        per.join(report[DEMAND_CLASS].astype(str))
        .groupby(DEMAND_CLASS)[["abs_e", "e", "y"]]
        .sum()
        .assign(
            vn1=lambda d: (d["abs_e"] + d["e"].abs()) / d["y"], share_abs_e=lambda d: d["abs_e"] / total_abs
        )
    )
    zero_actual = per.loc[per["y"] == 0]
    # Against the published naive benchmark and the winning forecast, per class (same series and weeks).
    module = official_module()
    sales = module.read_weekly(RAW / "Phase 2 - Sales.csv")
    ids = pd.Index(["-".join(str(v) for v in key) for key in sales.index], name=SERIES)
    y = sales.to_numpy(dtype="float64")
    cls = report[DEMAND_CLASS].astype(str).reindex(ids).to_numpy()
    ours = pd.read_csv(OUT / "vn1_phase2_submission.csv").iloc[:, 3:].to_numpy(dtype="float64")
    compared = {"almanac_frozen": ours}
    for name in ("Naive forecast (benchmark)", "1st: Jakub Figura and Philip Stubbs"):
        compared[name] = module.align(module.read_weekly(RAW / PUBLISHED_FILES[name]), sales).to_numpy(
            dtype="float64"
        )
    versus: dict[str, Any] = {}
    for name, forecast in compared.items():
        err = forecast - y
        entry = {}
        for c in [*CLASSES, "all"]:
            rows = np.ones(len(y), bool) if c == "all" else cls == c
            entry[c] = {
                "abs_e_share_of_total_sales": float(np.abs(err[rows]).sum() / y.sum()),
                "e_share_of_total_sales": float(err[rows].sum() / y.sum()),
                "forecast_units": float(forecast[rows].sum()),
            }
        versus[name] = entry
    actual_by_class = {c: float(y[cls == c].sum()) for c in CLASSES}
    weekly_total = history.groupby(PERIOD)[TARGET].sum()
    phase1 = float(weekly_total.loc[weekly_total.index > VN1_FINAL_ORIGIN - pd.Timedelta(weeks=13)].sum())
    last_year = float(
        weekly_total.loc[
            (weekly_total.index > VN1_FINAL_ORIGIN - pd.Timedelta(weeks=52))
            & (weekly_total.index <= VN1_FINAL_ORIGIN - pd.Timedelta(weeks=39))
        ].sum()
    )
    lumpy = per.join(report[DEMAND_CLASS].astype(str)).query(f"{DEMAND_CLASS} == 'lumpy'")
    lumpy_hist = history.loc[history[SERIES].isin(lumpy.index)]
    lumpy_year = (
        lumpy_hist.loc[lumpy_hist[PERIOD] > VN1_FINAL_ORIGIN - pd.Timedelta(weeks=52)]
        .groupby(SERIES)[TARGET]
        .sum()
    )
    lumpy_diag = {
        "n_series": len(lumpy),
        "share_with_zero_phase2_sales": float((lumpy["y"] == 0).mean()),
        "forecast_units": float(lumpy["f"].sum()),
        "actual_units": float(lumpy["y"].sum()),
        "last_52w_units_scaled_to_13w": float(lumpy_year.sum() / 4),
        "share_of_class_overforecast_from_top_20_series": float(
            lumpy["e"].sort_values(ascending=False).head(20).sum() / lumpy["e"].sum()
        ),
    }
    return {
        "total_units_phase1": phase1,
        "total_units_phase2": float(total_y),
        "total_units_same_13w_last_year": last_year,
        "actual_units_by_class": actual_by_class,
        "versus_published_by_class": versus,
        "lumpy": lumpy_diag,
        "n_series": len(per),
        "total_abs_error": float(total_abs),
        "total_actual": float(total_y),
        "share_of_abs_error_top_1pct_series": float(share.iloc[max(1, len(per) // 100) - 1]),
        "share_of_abs_error_top_10_series": float(share.iloc[9]),
        "series_for_half_of_abs_error": int((share < 0.5).sum() + 1),
        "by_class": by_class.reset_index().to_dict(orient="records"),
        "series_with_zero_actual": {
            "count": len(zero_actual),
            "forecast_units": float(zero_actual["f"].sum()),
            "share_of_total_abs_error": float(zero_actual["abs_e"].sum() / total_abs),
        },
        "largest_abs_error": describe(ranked.index[:8]),
        "largest_under_forecast": describe(per.sort_values("e").index[:5]),
        "largest_over_forecast": describe(per.sort_values("e", ascending=False).index[:5]),
    }


def report_stage() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    full_path = OUT / "vn1_frozen_full.json"
    full = json.loads(full_path.read_text()) if full_path.exists() else None
    print("post-freeze table", flush=True)
    post = post_freeze()
    calibration = calibration_comparison()
    failures = failure_cases() if full is not None else None
    result = {
        "description": "VN1 final test (phase 2): frozen results and the post-freeze table",
        "frozen_subsample_file": "research/results/final/vn1_frozen_subsample.json",
        "frozen_full_file": "research/results/final/vn1_frozen_full.json" if full else None,
        "post_freeze": post,
        "post_freeze_calibration_subsample": calibration,
        "failure_cases_full": failures,
    }
    write_result("final/vn1_final", result)
    import research.experiments.vn1_final_report as figures  # noqa: PLC0415

    figures.write_all()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("stage", choices=("frozen", "candidates", "chronos", "report"))
    parser.add_argument("--scope", choices=SCOPES)
    parser.add_argument("--model", choices=CHRONOS)
    parser.add_argument("--models", nargs="*")
    args = parser.parse_args()
    if args.stage == "frozen":
        if args.scope is None:
            parser.error("--scope is required")
        frozen_stage(args.scope)
    elif args.stage == "candidates":
        candidates_stage(args.models)
    elif args.stage == "chronos":
        if args.model is None:
            parser.error("--model is required")
        chronos_stage(args.model)
    else:
        report_stage()


if __name__ == "__main__":
    main()
