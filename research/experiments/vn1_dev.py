"""VN1 development benchmark and the choice of the production recipe (PROTOCOL.md, development data only).

Every candidate model is backtested on the four VN1 development folds (``research.common.VN1_DEV_FOLDS``)
over the fixed class-stratified subsample of 2,500 series (``research.common.vn1_subsample``). Models see
the columns the production pipeline passes (series, period, y, price, in_stock); only the
``lgb_tweedie_static`` variant also gets the ``static_*`` columns, to measure what they would add. A series
whose forecast is not finite falls back along the pipeline's chain (AutoETS, then MA(13), then zero) for
every model alike, and the number of fallbacks is reported.

Stages (run from the repo root with ``PYTHONPATH=backend/src:.``):

* ``forecast``: backtest forecasts of every model, cached per model and fold under ``research/.cache``.
* ``select``: metrics overall, per demand class (class at each origin) and per fold, with 1,000-resample
  bootstrap intervals; the LightGBM variant; its seed variance; combinations; and the recipe, chosen by
  the rules in :func:`choose_recipe`. Writes ``dev_models.json``, ``dev_seeds.json``,
  ``dev_selection.json`` and ``recipe.json``.
* ``confirm``: backtests the chosen recipe through ``engine.pipeline.RecipeForecaster`` exactly as the
  pipeline runs it, and writes ``dev_recipe_confirm.json``, ``DEV_SUMMARY.md`` and the figures.

Phase 2 (the final test) is never loaded here.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from almanac.engine.backtest import MODEL, run_backtest
from almanac.engine.classify import classify
from almanac.engine.metrics import ORIGIN, evaluate
from almanac.engine.models.base import MEAN, Forecaster
from almanac.engine.models.gbm import LightGBMForecaster
from almanac.engine.models.registry import ModelSettings, build_model
from almanac.engine.pipeline import FALLBACK_CHAIN, INTERIM_RECIPE, Recipe, RecipeForecaster
from almanac.engine.types import IN_STOCK, PERIOD, PRICE, SERIES, TARGET, DemandClass, ForecastConfig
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

CACHE = ROOT / ".cache" / "vn1_dev"
OUT = RESULTS / "vn1"
MIN_HISTORY = ForecastConfig().min_history
SEASON = ForecastConfig().season_length
CONTRACT = (SERIES, PERIOD, TARGET, PRICE, IN_STOCK)
CLASSES = tuple(str(c) for c in DemandClass)
DEMAND_CLASS = "demand_class"
REPORTED = ("rmsse", "mase", "mae", "bias", "vn1")

BASELINES = ("naive", "seasonal_naive", "ma13", "zero")
STATISTICAL = ("auto_ets", "auto_theta", "croston_sba", "tsb", "adida", "imapa")
INTERMITTENT = ("croston_sba", "tsb", "adida", "imapa")
LIGHTGBM = "lightgbm"
SEEDS = (0, 1, 2)


@dataclass(frozen=True, slots=True)
class Variant:
    """A LightGBM configuration: overrides of the engine defaults; ``static`` adds the static_* columns."""

    overrides: Mapping[str, Any] = field(default_factory=dict)
    static: bool = False


GBM_VARIANTS: dict[str, Variant] = {
    "lgb_tweedie": Variant({"objective": "tweedie", "use_price": True, "use_calendar": True}),
    "lgb_l2": Variant({"objective": "l2", "use_price": True, "use_calendar": True}),
    "lgb_tweedie_noprice": Variant({"objective": "tweedie", "use_price": False, "use_calendar": True}),
    "lgb_tweedie_nocal": Variant({"objective": "tweedie", "use_price": True, "use_calendar": False}),
    "lgb_tweedie_noprice_nocal": Variant({"objective": "tweedie", "use_price": False, "use_calendar": False}),
    "lgb_tweedie_static": Variant(
        {"objective": "tweedie", "use_price": True, "use_calendar": True}, static=True
    ),
}
SHIPPABLE_VARIANTS = tuple(name for name, variant in GBM_VARIANTS.items() if not variant.static)
COMBINATIONS: tuple[tuple[str, ...], ...] = (
    (LIGHTGBM, "tsb"),
    (LIGHTGBM, "auto_ets"),
    (LIGHTGBM, "auto_theta"),
    (LIGHTGBM, "tsb", "auto_theta"),
)

Route = tuple[tuple[str, float], ...]


# --- data and forecasts -------------------------------------------------------------------------------


def development_panel() -> pd.DataFrame:
    return vn1_subsample(load_vn1_development())


def gbm(name: str, seed: int = 0) -> LightGBMForecaster:
    variant = GBM_VARIANTS[name]
    label = name if seed == 0 else f"{name}@seed{seed}"
    return LightGBMForecaster(name=label, season_length=SEASON, seed=seed, **variant.overrides)


def build(name: str) -> Forecaster:
    if name in BASELINES or name in STATISTICAL:
        return build_model(name, ModelSettings(season_length=SEASON, n_jobs=1))
    base, _, seed = name.partition("@seed")
    return gbm(base, int(seed) if seed else 0)


def model_input(panel: pd.DataFrame, name: str) -> pd.DataFrame:
    base = name.partition("@seed")[0]
    static = base in GBM_VARIANTS and GBM_VARIANTS[base].static
    extra = [c for c in panel.columns if c.startswith("static_")] if static else []
    return panel[[*CONTRACT, *extra]]


def cache_path(name: str, fold: Fold) -> Path:
    return CACHE / f"{name}__{fold.name}.parquet"


def forecast_model(panel: pd.DataFrame, name: str, fold: Fold, *, force: bool) -> dict[str, Any]:
    """Backtest ``name`` at ``fold`` (cached) and return its timing record."""
    path = cache_path(name, fold)
    meta_path = path.with_suffix(".json")
    if path.exists() and meta_path.exists() and not force:
        cached: dict[str, Any] = json.loads(meta_path.read_text())
        return cached
    data = model_input(panel, name)
    end = fold.origin + pd.Timedelta(weeks=HORIZON)
    model = build(name)
    with timed() as clock:
        rows = run_backtest(data.loc[data[PERIOD] <= end], [model], origins=[fold.origin], horizon=HORIZON)
    meta: dict[str, Any] = {"model": name, "fold": fold.name, **clock}
    if isinstance(model, LightGBMForecaster):
        meta["training_examples"] = model.training_examples_
        if model.booster_ is not None:
            gains = model.booster_.feature_importance(importance_type="gain")
            meta["feature_gain"] = dict(zip(model.feature_names(), np.asarray(gains).tolist(), strict=True))
    path.parent.mkdir(parents=True, exist_ok=True)
    rows.to_parquet(path, index=False)
    meta_path.write_text(json.dumps(meta, indent=2))
    print(f"  {name:28s} {fold.name:15s} {clock['seconds']:7.1f}s", flush=True)
    return meta


def load_forecasts(names: Sequence[str]) -> pd.DataFrame:
    frames = [pd.read_parquet(cache_path(name, fold)) for name in names for fold in VN1_DEV_FOLDS]
    return pd.concat(frames, ignore_index=True)


def origin_classes(panel: pd.DataFrame) -> pd.DataFrame:
    """Demand class of every series at every fold origin, from the training weeks only."""
    frames = []
    for fold in VN1_DEV_FOLDS:
        classes = classify(panel.loc[panel[PERIOD] <= fold.origin], min_history=MIN_HISTORY)
        frames.append(classes[[SERIES, DEMAND_CLASS]].assign(**{ORIGIN: fold.origin}))
    return pd.concat(frames, ignore_index=True)


def with_fallback(forecasts: pd.DataFrame, models: Sequence[str]) -> tuple[pd.DataFrame, dict[str, int]]:
    """Wide frame of means (one column per model) with the pipeline's fallback chain applied per forecast
    (origin-series pair), and the number of forecasts that fell back for each model."""
    keys = [ORIGIN, SERIES, "step"]
    wide = forecasts.pivot(index=keys, columns=MODEL, values=MEAN)
    base = forecasts.loc[forecasts[MODEL] == models[0]].set_index(keys)
    frame = base[[PERIOD, TARGET, "scale_mase", "scale_rmsse"]].copy()
    counts: dict[str, int] = {}
    for model in models:
        values = wide[model].copy()
        failed = ~np.isfinite(values).groupby(level=[ORIGIN, SERIES]).transform("all")
        counts[model] = int(failed.groupby(level=[ORIGIN, SERIES]).first().sum())
        for fallback in FALLBACK_CHAIN:
            still = ~np.isfinite(values).groupby(level=[ORIGIN, SERIES]).transform("all")
            if not still.any():
                break
            values[still] = wide[fallback][still]
        frame[model] = values
    return frame.reset_index(), counts


def rows_for(frame: pd.DataFrame, route_by_class: Mapping[str, Route], classes: pd.Series) -> pd.DataFrame:
    """Evaluation rows of a recipe-like forecast: each origin-series pair gets its class's weighted mean."""
    mean = np.full(len(frame), np.nan)
    for demand_class, route in route_by_class.items():
        rows = (classes == demand_class).to_numpy()
        if not rows.any():
            continue
        total = sum(weight for _, weight in route)
        mean[rows] = sum(frame.loc[rows, name].to_numpy() * weight for name, weight in route) / total
    return frame[[ORIGIN, SERIES, "step", TARGET, "scale_mase", "scale_rmsse", DEMAND_CLASS]].assign(
        **{MEAN: mean}
    )


def single(route: Route) -> dict[str, Route]:
    return dict.fromkeys(CLASSES, route)


def route_label(route: Route) -> str:
    return "+".join(name for name, _ in route) if len({w for _, w in route}) == 1 else str(route)


# --- metrics ------------------------------------------------------------------------------------------


def summary(rows: pd.DataFrame, *, n_boot: int = BOOTSTRAP_RESAMPLES) -> dict[str, Any]:
    evaluation = evaluate(rows, n_boot=n_boot, seed=0)
    table = evaluation.summary.set_index("metric")
    return {
        metric: {k: float(table.loc[metric, k]) for k in ("value", "ci_low", "ci_high")}
        for metric in REPORTED
    } | {
        "n_series": int(table.loc["rmsse", "n_series"]),
        "n_forecasts": int(rows.groupby([ORIGIN, SERIES]).ngroups),
    }


def per_series_rmsse(rows: pd.DataFrame) -> pd.Series:
    """Mean RMSSE of each series over its origins (as ``evaluate`` computes it, without the bootstrap)."""
    error = rows[MEAN] - rows[TARGET]
    unit = (error**2).groupby([rows[ORIGIN], rows[SERIES]]).mean()
    scale = rows.groupby([ORIGIN, SERIES])["scale_rmsse"].first()
    return np.sqrt(unit / scale).groupby(level=SERIES).mean()


def full_report(rows: pd.DataFrame) -> dict[str, Any]:
    """Overall, per-class and per-fold summaries of one forecast."""
    by_fold = {
        fold.name: summary(rows.loc[rows[ORIGIN] == fold.origin], n_boot=200) for fold in VN1_DEV_FOLDS
    }
    by_class = {c: summary(group) for c, group in rows.groupby(DEMAND_CLASS, sort=True)}
    return {"overall": summary(rows), "by_class": by_class, "by_fold_200_resamples": by_fold}


def compare(a: pd.DataFrame, b: pd.DataFrame) -> dict[str, float]:
    return paired_difference(per_series_rmsse(a), per_series_rmsse(b))


# --- selection ----------------------------------------------------------------------------------------


def candidate_routes(singles: Sequence[str]) -> dict[str, Route]:
    routes = {name: ((name, 1.0),) for name in singles}
    for members in COMBINATIONS:
        routes["+".join(members)] = tuple((name, 1.0) for name in members)
    return routes


def best_global(frame: pd.DataFrame, classes: pd.Series, routes: Mapping[str, Route]) -> str:
    scores = {
        name: per_series_rmsse(rows_for(frame, single(r), classes)).mean() for name, r in routes.items()
    }
    return min(scores, key=lambda name: scores[name])


def routed(
    frame: pd.DataFrame, classes: pd.Series, routes: Mapping[str, Route], global_name: str
) -> tuple[dict[str, str], dict[str, Any]]:
    """Per-class routes: the best route of a class replaces the global one there only if its paired RMSSE
    difference against the global route on that class has a 95% interval entirely below zero."""
    chosen: dict[str, str] = {}
    evidence: dict[str, Any] = {}
    for demand_class in CLASSES:
        in_class = (classes == demand_class).to_numpy()
        sub, sub_classes = frame.loc[in_class], classes[in_class]
        if not in_class.any():
            chosen[demand_class] = global_name
            continue
        series = {
            name: per_series_rmsse(rows_for(sub, single(route), sub_classes))
            for name, route in routes.items()
        }
        best = min(series, key=lambda name: series[name].mean())
        difference = paired_difference(series[best], series[global_name])
        adopt = best != global_name and difference["ci_high"] < 0
        chosen[demand_class] = best if adopt else global_name
        evidence[demand_class] = {
            "best": best,
            "best_rmsse": float(series[best].mean()),
            "global_rmsse": float(series[global_name].mean()),
            "best_minus_global": difference,
            "adopted": adopt,
        }
    return chosen, evidence


def choose_recipe(frame: pd.DataFrame, classes: pd.Series, routes: Mapping[str, Route]) -> dict[str, Any]:
    """Recipe rules, written before any development metric was computed:

    1. The global route is the candidate (single model or equal-weight combination, applied to every
       class) with the lowest mean development RMSSE.
    2. In each class, the candidate with the lowest RMSSE in that class replaces the global route there
       only if its paired RMSSE difference against the global route has a 95% interval entirely below 0.
    3. Routing is kept only if a leave-one-fold-out run of rules 1 and 2 (choose on three folds, score on
       the fourth) has a lower RMSSE than the leave-one-fold-out global choice; otherwise rule 1's route
       serves every class.
    """
    global_name = best_global(frame, classes, routes)
    per_class, evidence = routed(frame, classes, routes, global_name)

    nested_routed, nested_global, picks = [], [], {}
    for fold in VN1_DEV_FOLDS:
        train = (frame[ORIGIN] != fold.origin).to_numpy()
        g = best_global(frame.loc[train], classes[train], routes)
        r, _ = routed(frame.loc[train], classes[train], routes, g)
        held = ~train
        nested_global.append(rows_for(frame.loc[held], single(routes[g]), classes[held]))
        nested_routed.append(rows_for(frame.loc[held], {c: routes[n] for c, n in r.items()}, classes[held]))
        picks[fold.name] = {"global": g, "routes": r}
    nested_r, nested_g = pd.concat(nested_routed), pd.concat(nested_global)
    nested = compare(nested_r, nested_g)
    use_routing = any(name != global_name for name in per_class.values()) and nested["mean_difference"] < 0
    final = per_class if use_routing else dict.fromkeys(CLASSES, global_name)
    return {
        "global": global_name,
        "per_class_candidate": per_class,
        "per_class_evidence": evidence,
        "leave_one_fold_out": {
            "picks": picks,
            "routed_rmsse": float(per_series_rmsse(nested_r).mean()),
            "global_rmsse": float(per_series_rmsse(nested_g).mean()),
            "routed_minus_global": nested,
        },
        "routing_adopted": bool(use_routing),
        "final": final,
    }


def best_of(models: Mapping[str, Any], names: Sequence[str]) -> str:
    return min(names, key=lambda name: models[name]["overall"]["rmsse"]["value"])


def model_reports(
    frame: pd.DataFrame, classes: pd.Series, names: Sequence[str], fallbacks: Mapping[str, int]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Metric reports of every model (with timings and fallbacks) and the LightGBM feature gains."""
    models: dict[str, Any] = {}
    gains: dict[str, Any] = {}
    for name in names:
        timings = [json.loads(cache_path(name, f).with_suffix(".json").read_text()) for f in VN1_DEV_FOLDS]
        models[name] = full_report(rows_for(frame, single(((name, 1.0),)), classes)) | {
            "fallback_forecasts": fallbacks[name],
            "seconds_per_fold": {t["fold"]: t["seconds"] for t in timings},
            "load_before_per_fold": {t["fold"]: t["load_before"] for t in timings},
        }
        if name in GBM_VARIANTS:
            models[name]["training_examples_per_fold"] = {t["fold"]: t["training_examples"] for t in timings}
            gains[name] = timings[-1].get("feature_gain")
    return models, gains


def seed_variance(panel: pd.DataFrame, variant: str, classes_at: pd.DataFrame, *, force: bool) -> None:
    """Backtest ``variant`` with the other seeds and write how much the metrics move between seeds."""
    for seed in SEEDS[1:]:
        for fold in VN1_DEV_FOLDS:
            forecast_model(panel, f"{variant}@seed{seed}", fold, force=force)
    names = [variant, *(f"{variant}@seed{s}" for s in SEEDS[1:])]
    frame, fallbacks = with_fallback(load_forecasts([*names, *FALLBACK_CHAIN]), names)
    frame = frame.merge(classes_at, on=[ORIGIN, SERIES], how="left", validate="many_to_one")
    rows = {n: rows_for(frame, single(((n, 1.0),)), frame[DEMAND_CLASS]) for n in names}
    summaries = {n: summary(r) for n, r in rows.items()}
    spread = {
        metric: {
            "mean": float(np.mean([s[metric]["value"] for s in summaries.values()])),
            "std": float(np.std([s[metric]["value"] for s in summaries.values()], ddof=1)),
        }
        for metric in REPORTED
    }
    write_result(
        "vn1/dev_seeds",
        {
            "variant": variant,
            "seeds": list(SEEDS),
            "summaries": summaries,
            "fallback_forecasts": fallbacks,
            "across_seeds": spread,
            **{
                f"seed{s}_minus_seed0": compare(rows[n], rows[variant])
                for s, n in zip(SEEDS[1:], names[1:], strict=True)
            },
        },
    )


def class_gains(
    frame: pd.DataFrame,
    classes: pd.Series,
    models: Mapping[str, Any],
    variant: str,
    references: Sequence[str],
) -> dict[str, Any]:
    """Relative RMSSE gain of the LightGBM variant over reference models in each class (H2 evidence)."""
    gains: dict[str, Any] = {}
    for demand_class in CLASSES:
        in_class = (classes == demand_class).to_numpy()
        sub, sub_classes = frame.loc[in_class], classes[in_class]
        lgb_value = models[variant]["by_class"][demand_class]["rmsse"]["value"]
        entry: dict[str, Any] = {}
        for reference in references:
            value = models[reference]["by_class"][demand_class]["rmsse"]["value"]
            entry[f"relative_gain_vs_{reference}"] = 1 - lgb_value / value
            entry[f"{variant}_minus_{reference}"] = compare(
                rows_for(sub, single(((variant, 1.0),)), sub_classes),
                rows_for(sub, single(((reference, 1.0),)), sub_classes),
            )
        gains[demand_class] = entry
    return gains


def select(panel: pd.DataFrame, *, force: bool) -> None:
    classes_at = origin_classes(panel)
    base_models = [*BASELINES, *STATISTICAL, *GBM_VARIANTS]
    frame, fallbacks = with_fallback(load_forecasts(base_models), base_models)
    frame = frame.merge(classes_at, on=[ORIGIN, SERIES], how="left", validate="many_to_one")
    classes = frame[DEMAND_CLASS]

    print("metrics per model", flush=True)
    models, gains = model_reports(frame, classes, base_models, fallbacks)
    write_result(
        "vn1/dev_models",
        {
            "description": "every model on the 4 VN1 development folds, fixed subsample, fallback applied",
            "subsample": f"research.common.vn1_subsample: {VN1_SUBSAMPLE_SIZE} series, seed 0",
            "folds": [{"name": f.name, "origin": f.origin} for f in VN1_DEV_FOLDS],
            "horizon": HORIZON,
            "min_history": MIN_HISTORY,
            "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
            "fallback_chain": list(FALLBACK_CHAIN),
            "gbm_variants": {
                n: {"overrides": dict(v.overrides), "static": v.static} for n, v in GBM_VARIANTS.items()
            },
            "gbm_feature_gain_phase1": gains,
            "class_counts_per_fold": {
                f.name: classes_at.loc[classes_at[ORIGIN] == f.origin, DEMAND_CLASS].value_counts().to_dict()
                for f in VN1_DEV_FOLDS
            },
            "models": models,
        },
    )

    variant = best_of(models, SHIPPABLE_VARIANTS)
    print(f"seed variance of {variant}", flush=True)
    seed_variance(panel, variant, classes_at, force=force)

    print("combinations and recipe", flush=True)
    frame[LIGHTGBM] = frame[variant]
    routes = candidate_routes([*BASELINES, *STATISTICAL, LIGHTGBM])
    route_rows = {name: rows_for(frame, single(route), classes) for name, route in routes.items()}
    route_rows["interim_recipe"] = rows_for(frame, dict(INTERIM_RECIPE.routes), classes)
    decision = choose_recipe(frame, classes, routes)
    recipe = Recipe(routes={c: routes[name] for c, name in decision["final"].items()})
    route_rows["chosen_recipe"] = rows_for(frame, recipe.routes, classes)
    combinations = {
        name: full_report(rows) for name, rows in route_rows.items() if name not in {*models, LIGHTGBM}
    }

    best_stat, best_baseline = best_of(models, STATISTICAL), best_of(models, BASELINES)
    best_intermittent = best_of(models, INTERMITTENT)
    lgb_rows = route_rows[LIGHTGBM]
    comparisons = {
        f"{variant}_minus_{best_stat}": compare(lgb_rows, route_rows[best_stat]),
        f"{variant}_minus_{best_baseline}": compare(lgb_rows, route_rows[best_baseline]),
        f"chosen_recipe_minus_{best_stat}": compare(route_rows["chosen_recipe"], route_rows[best_stat]),
        "chosen_recipe_minus_interim_recipe": compare(
            route_rows["chosen_recipe"], route_rows["interim_recipe"]
        ),
    } | {f"{name}_minus_{variant}": compare(route_rows[name], lgb_rows) for name in combinations}
    variant_series = per_series_rmsse(rows_for(frame, single(((variant, 1.0),)), classes))
    write_result(
        "vn1/dev_selection",
        {
            "chosen_variant": variant,
            "variant_rule": "lowest mean development RMSSE among variants the pipeline can run (no static_*)",
            "variant_minus_chosen": {
                name: paired_difference(
                    per_series_rmsse(rows_for(frame, single(((name, 1.0),)), classes)), variant_series
                )
                for name in GBM_VARIANTS
                if name != variant
            },
            "best_statistical": best_stat,
            "best_baseline": best_baseline,
            "best_intermittent_method": best_intermittent,
            "combinations": combinations,
            "comparisons_rmsse": comparisons,
            "lightgbm_gain_by_class": class_gains(
                frame, classes, models, variant, list(dict.fromkeys([best_intermittent, best_stat]))
            ),
            "recipe_decision": decision,
        },
    )
    recipe_json = {
        "recipe": recipe.to_json(),
        "lightgbm_variant": {"name": variant, "overrides": dict(GBM_VARIANTS[variant].overrides)},
        "chosen_on": "VN1 development folds only (3 phase-0 origins, phase 1), 2,500-series subsample",
        "rules": " ".join((choose_recipe.__doc__ or "").split()),
        "decision": decision,
        "development_rmsse": combinations["chosen_recipe"]["overall"]["rmsse"],
        "development_vn1": combinations["chosen_recipe"]["overall"]["vn1"],
        "justification_rmsse_paired": comparisons,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "recipe.json").write_text(json.dumps(recipe_json, indent=2) + "\n")
    print("recipe:", recipe.to_json(), flush=True)


# --- confirmation, summary, figures -------------------------------------------------------------------


def load_recipe() -> tuple[Recipe, str]:
    body = json.loads((OUT / "recipe.json").read_text())
    routes = {c: tuple((str(n), float(w)) for n, w in route) for c, route in body["recipe"].items()}
    return Recipe(routes=routes), body["lightgbm_variant"]["name"]


def check_registry_matches(variant: str) -> None:
    """The registry's ``lightgbm`` must be the variant that was selected, or the confirmation is void."""
    shipped = build_model(LIGHTGBM, ModelSettings(season_length=SEASON))
    chosen = gbm(variant)
    assert isinstance(shipped, LightGBMForecaster)
    differing = {k for k in vars(chosen) if k != "name" and vars(chosen)[k] != vars(shipped)[k]}
    if differing:
        raise SystemExit(f"registry lightgbm differs from {variant} in {sorted(differing)}: update gbm.py")


def confirm(panel: pd.DataFrame) -> None:
    recipe, variant = load_recipe()
    check_registry_matches(variant)
    data = panel[list(CONTRACT)]
    frames, timings, used = [], {}, {}
    for fold in VN1_DEV_FOLDS:
        end = fold.origin + pd.Timedelta(weeks=HORIZON)
        model = RecipeForecaster(
            recipe, ModelSettings(season_length=SEASON, n_jobs=1), min_history=MIN_HISTORY
        )
        with timed() as clock:
            frames.append(
                run_backtest(data.loc[data[PERIOD] <= end], [model], origins=[fold.origin], horizon=HORIZON)
            )
        assert model.assignments_ is not None
        timings[fold.name] = clock
        used[fold.name] = {
            "models_used": model.assignments_["model"].value_counts().to_dict(),
            "fallbacks": int((model.assignments_["fallback"] != "").sum()),
        }
        print(f"  recipe {fold.name}: {clock['seconds']}s", flush=True)
    rows = pd.concat(frames, ignore_index=True)
    rows = rows.merge(origin_classes(panel), on=[ORIGIN, SERIES], how="left", validate="many_to_one")
    selection = json.loads((OUT / "dev_selection.json").read_text())
    estimate = selection["combinations"]["chosen_recipe"]["overall"]["rmsse"]["value"]
    report = full_report(rows)
    write_result(
        "vn1/dev_recipe_confirm",
        {
            "recipe": recipe.to_json(),
            "description": "chosen recipe run through engine.pipeline.RecipeForecaster on the 4 dev folds",
            "metrics": report,
            "rmsse_estimated_from_cached_members": estimate,
            "timings": timings,
            "assignments": used,
        },
    )
    write_summary(report)


def write_summary(confirmed: Mapping[str, Any]) -> None:
    models = json.loads((OUT / "dev_models.json").read_text())
    selection = json.loads((OUT / "dev_selection.json").read_text())
    seeds = json.loads((OUT / "dev_seeds.json").read_text())
    recipe, variant = load_recipe()
    figure_overall(models["models"], selection, confirmed)
    figure_classes(models["models"], selection, confirmed)

    def cell(m: Mapping[str, Any], metric: str) -> str:
        v = m[metric]
        return f"{v['value']:.3f} [{v['ci_low']:.3f}, {v['ci_high']:.3f}]"

    entries = [(n, m) for n, m in models["models"].items()]
    entries += [(n, m) for n, m in selection["combinations"].items() if n != "chosen_recipe"]
    entries.append(("chosen recipe (pipeline run)", dict(confirmed)))
    entries.sort(key=lambda item: item[1]["overall"]["rmsse"]["value"])
    lines = [
        "# VN1 development results",
        "",
        "Written by `research/experiments/vn1_dev.py` (stages `forecast`, `select`, `confirm`).",
        "Development data only: the four VN1 development folds (origins 2023-01-02, 2023-04-03 and",
        "2023-07-03 inside phase 0, and phase 1 forecast from phase 0), 13-week horizon, on the fixed",
        "class-stratified subsample of"
        f" {VN1_SUBSAMPLE_SIZE:,} series (`research.common.vn1_subsample`, seed 0). Phase 2 was not loaded.",
        "Intervals are 95% bootstrap intervals over series (1,000 resamples); differences are paired",
        "bootstraps over series (`research.common.paired_difference`). Non-finite forecasts fall back along",
        "AutoETS, MA(13), zero for every model, as in the pipeline. Classes are taken at each origin.",
        "",
        "## All models (sorted by RMSSE)",
        "",
        "| Model | RMSSE | MASE | VN1 score | Bias | Fallbacks | Seconds per fold (mean) |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, m in entries:
        o = m["overall"]
        seconds = m.get("seconds_per_fold")
        mean_seconds = f"{np.mean(list(seconds.values())):.1f}" if seconds else "-"
        lines.append(
            f"| {name} | {cell(o, 'rmsse')} | {cell(o, 'mase')} | {cell(o, 'vn1')} "
            f"| {o['bias']['value']:.2f} "
            f"| {m.get('fallback_forecasts', '-')} | {mean_seconds} |"
        )
    lines += ["", "## RMSSE by demand class (class at the origin)", ""]
    shown = [variant, selection["best_statistical"], "tsb", "auto_ets", "ma13", "zero"]
    shown = list(dict.fromkeys(shown))
    lines.append("| Class | " + " | ".join(shown) + " | chosen recipe (pipeline run) |")
    lines.append("|---" * (len(shown) + 2) + "|")
    for demand_class in CLASSES:
        values = [f"{models['models'][n]['by_class'][demand_class]['rmsse']['value']:.3f}" for n in shown]
        recipe_value = confirmed["by_class"][demand_class]["rmsse"]["value"]
        n_series = confirmed["by_class"][demand_class]["n_series"]
        lines.append(f"| {demand_class} (n={n_series}) | " + " | ".join(values) + f" | {recipe_value:.3f} |")

    def diff(d: Mapping[str, float]) -> str:
        return f"{d['mean_difference']:+.4f} [{d['ci_low']:+.4f}, {d['ci_high']:+.4f}]"

    lines += [
        "",
        "## LightGBM variants (RMSSE difference against the chosen variant, paired)",
        "",
        f"Chosen variant: `{variant}` ({selection['variant_rule']}).",
        "",
        "| Variant | RMSSE difference vs chosen |",
        "|---|---|",
    ]
    for name, d in selection["variant_minus_chosen"].items():
        lines.append(f"| {name} | {diff(d)} |")
    s = seeds["across_seeds"]
    lines += [
        "",
        f"Seed variance of `{variant}` (seeds {seeds['seeds']}): RMSSE {s['rmsse']['mean']:.4f} ± "
        f"{s['rmsse']['std']:.4f} (sd), VN1 score {s['vn1']['mean']:.4f} ± {s['vn1']['std']:.4f}.",
        "",
        "## Key paired RMSSE differences (negative favours the first)",
        "",
        "| Comparison | Mean difference [95% CI] | Series |",
        "|---|---|---|",
    ]
    for name, d in selection["comparisons_rmsse"].items():
        lines.append(f"| {name} | {diff(d)} | {d['n_series']} |")
    gain_columns = list(next(iter(selection["lightgbm_gain_by_class"].values())))
    lines += [
        "",
        "## LightGBM gain by class (H2 evidence)",
        "",
        "| Class | " + " | ".join(gain_columns) + " |",
        "|---" * (len(gain_columns) + 1) + "|",
    ]
    for demand_class, g in selection["lightgbm_gain_by_class"].items():
        values = [f"{v:+.3f}" if isinstance(v, float) else diff(v) for v in g.values()]
        lines.append(f"| {demand_class} | " + " | ".join(values) + " |")
    lines += hypotheses(models["models"], selection)
    decision = selection["recipe_decision"]
    nested = decision["leave_one_fold_out"]
    lines += [
        "",
        "## Recipe",
        "",
        " ".join((choose_recipe.__doc__ or "").split()),
        "",
        f"* Best global route: `{decision['global']}`.",
        f"* Per-class candidate routes: {decision['per_class_candidate']}.",
        f"* Leave-one-fold-out RMSSE, routed {nested['routed_rmsse']:.4f} vs global "
        f"{nested['global_rmsse']:.4f}"
        f" (routed minus global {diff(nested['routed_minus_global'])}); routing adopted: "
        f"{decision['routing_adopted']}.",
        f"* Final recipe: `{json.dumps(recipe.to_json())}`, LightGBM = `{variant}`.",
        f"* Pipeline run of the recipe: RMSSE {cell(confirmed['overall'], 'rmsse')}, VN1 score "
        f"{cell(confirmed['overall'], 'vn1')}.",
        "",
        "Figures: `dev_rmsse.png` (all models), `dev_rmsse_by_class.png` (by class).",
        "",
    ]
    (OUT / "DEV_SUMMARY.md").write_text("\n".join(lines))


def hypotheses(models: Mapping[str, Any], selection: Mapping[str, Any]) -> list[str]:
    """Development evidence on H1 and H2 (PROTOCOL.md), computed from the results."""
    variant, best_stat = selection["chosen_variant"], selection["best_statistical"]
    lgb, stat = models[variant]["overall"], models[best_stat]["overall"]
    d = selection["comparisons_rmsse"][f"{variant}_minus_{best_stat}"]
    overlap = lgb["rmsse"]["ci_low"] <= stat["rmsse"]["ci_high"]
    gains = selection["lightgbm_gain_by_class"]
    key = f"relative_gain_vs_{selection['best_intermittent_method']}"
    dense = np.mean([gains[c][key] for c in ("smooth", "erratic")])
    sparse = np.mean([gains[c][key] for c in ("intermittent", "lumpy")])
    return [
        "",
        "## Hypotheses on development data",
        "",
        f"* H1: `{variant}` RMSSE {lgb['rmsse']['value']:.3f} [{lgb['rmsse']['ci_low']:.3f}, "
        f"{lgb['rmsse']['ci_high']:.3f}] against the best statistical model `{best_stat}` "
        f"{stat['rmsse']['value']:.3f} [{stat['rmsse']['ci_low']:.3f}, {stat['rmsse']['ci_high']:.3f}]; "
        f"intervals overlap: {overlap}; paired difference {d['mean_difference']:+.4f} "
        f"[{d['ci_low']:+.4f}, {d['ci_high']:+.4f}]. VN1 score {lgb['vn1']['value']:.3f} against "
        f"{stat['vn1']['value']:.3f}. By the protocol's criterion (an overlapping or higher RMSSE interval) "
        "H1 is "
        f"{'refuted' if overlap or d['mean_difference'] > 0 else 'not refuted'} on development data.",
        f"* H2: mean relative RMSSE gain of `{variant}` over `{selection['best_intermittent_method']}` is "
        f"{dense:+.3f} on smooth and erratic series and {sparse:+.3f} on intermittent and lumpy series "
        f"(per class in the table above); H2 predicts the second to be smaller: "
        f"{'consistent' if sparse < dense else 'refuted'}.",
    ]


FAMILY_COLORS = {
    "baseline": "#9c9c9c",
    "statistical": "#257de0",
    "lightgbm": "#f47230",
    "combination": "#00b894",
}


def family(name: str) -> str:
    if name in BASELINES:
        return "baseline"
    if name in STATISTICAL:
        return "statistical"
    if name in GBM_VARIANTS:
        return "lightgbm"
    return "combination"


def figure_overall(
    models: Mapping[str, Any], selection: Mapping[str, Any], confirmed: Mapping[str, Any]
) -> None:
    entries = {n: m["overall"]["rmsse"] for n, m in models.items()}
    entries |= {
        n: m["overall"]["rmsse"] for n, m in selection["combinations"].items() if n != "chosen_recipe"
    }
    entries["chosen recipe"] = confirmed["overall"]["rmsse"]
    names = sorted(entries, key=lambda n: entries[n]["value"], reverse=True)
    fig, ax = plt.subplots(figsize=(7, 0.32 * len(names) + 1.2))
    for i, name in enumerate(names):
        e = entries[name]
        color = FAMILY_COLORS[family(name)]
        ax.plot([e["ci_low"], e["ci_high"]], [i, i], color=color, linewidth=2, solid_capstyle="round")
        ax.plot(e["value"], i, "o", color=color, markersize=6, markeredgecolor="white", markeredgewidth=1.5)
    ax.set_yticks(range(len(names)), names, fontsize=8)
    ax.set_xlabel("Mean RMSSE, 4 development folds (95% bootstrap CI)", fontsize=9)
    ax.set_title("VN1 development: RMSSE by model (2,500-series subsample)", fontsize=10, loc="left")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.grid(axis="x", color="#e5e5e5", linewidth=0.8)
    ax.set_axisbelow(True)
    handles = [
        plt.Line2D([], [], marker="o", color=c, linestyle="", label=f) for f, c in FAMILY_COLORS.items()
    ]
    ax.legend(handles=handles, frameon=False, fontsize=8, loc="upper right")
    fig.tight_layout()
    fig.savefig(OUT / "dev_rmsse.png", dpi=150)
    plt.close(fig)


def figure_classes(
    models: Mapping[str, Any], selection: Mapping[str, Any], confirmed: Mapping[str, Any]
) -> None:
    variant = selection["chosen_variant"]
    series = {
        f"LightGBM ({variant})": models[variant]["by_class"],
        f"best statistical ({selection['best_statistical']})": models[selection["best_statistical"]][
            "by_class"
        ],
        "chosen recipe": confirmed["by_class"],
    }
    colors = ("#f47230", "#257de0", "#00b894")
    fig, ax = plt.subplots(figsize=(7, 3.4))
    offsets = (-0.2, 0.0, 0.2)
    for (label, by_class), color, offset in zip(series.items(), colors, offsets, strict=True):
        for i, demand_class in enumerate(CLASSES):
            e = by_class[demand_class]["rmsse"]
            ax.plot([i + offset] * 2, [e["ci_low"], e["ci_high"]], color=color, linewidth=2)
            ax.plot(
                i + offset,
                e["value"],
                "o",
                color=color,
                markersize=6,
                markeredgecolor="white",
                markeredgewidth=1.5,
                label=label if i == 0 else None,
            )
    ax.set_xticks(range(len(CLASSES)), CLASSES, fontsize=9)
    ax.set_ylabel("Mean RMSSE (95% CI)", fontsize=9)
    ax.set_title("VN1 development: RMSSE by demand class at the origin", fontsize=10, loc="left")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.grid(axis="y", color="#e5e5e5", linewidth=0.8)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "dev_rmsse_by_class.png", dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("stage", choices=("forecast", "select", "confirm"))
    parser.add_argument("--models", nargs="*", help="forecast stage: models to run (default: all)")
    parser.add_argument("--force", action="store_true", help="recompute cached forecasts")
    args = parser.parse_args()
    panel = development_panel()
    if args.stage == "forecast":
        for name in args.models or [*BASELINES, *STATISTICAL, *GBM_VARIANTS]:
            for fold in VN1_DEV_FOLDS:
                forecast_model(panel, name, fold, force=args.force)
    elif args.stage == "select":
        select(panel, force=args.force)
    else:
        confirm(panel)


if __name__ == "__main__":
    main()
