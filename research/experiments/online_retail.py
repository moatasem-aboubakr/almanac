"""Online Retail II: does netting returns and cancellations improve forecasts (PROTOCOL.md H6)?

The processed panel (``weekly.parquet``) was cleaned once with all lines, so a return made after a backtest
origin already reduces the sale it reverses, before the origin: the netting rule looks ahead. Here every
origin re-cleans the raw order lines with the lines up to that origin only (timestamps before the Monday
after the origin week), as a seller's export at that date would be cleaned. Variants, all as of the origin:

* ``netted``: ``engine.cleaning`` with the UCI non-product codes (``research.data.prepare``), returns and
  cancellations netted against the sales they reverse;
* ``dropped``: the same cleaning with every return and cancellation line removed before it, so nothing is
  netted (differs from ``netted`` in the netting rule only; the comparison H6 states);
* ``naive``: ``prepare.py``'s naive variant (negative and cancellation lines dropped, nothing else);
* ``netted_lookahead``: the full-information cleaned panel cut at the origin (the look-ahead backtest), to
  measure how much the look-ahead flatters netting.

Every variant's forecasts are scored against the same target: demand cleaned with full information
(``weekly.parquet``), the best available estimate of true demand. The scored series are the target's
series that started by the origin and that every variant forecasts; RMSSE and MASE use one normalizer for
every variant (the naive scales of the target panel cut at the origin; a normalizer only, never a model
input). Note that the target is itself netted, which favours the netted definition of demand by
construction; ``dropped`` and ``naive`` forecasts include units that are later returned.

Models: ``ma13``, ``tsb``, ``auto_ets`` and the registry ``lightgbm`` (statsforecast ``n_jobs`` = 1,
LightGBM 2 threads). A forecast that is not finite falls back to MA(13), then zero (counted).

Folds: ``research.common.ONLINE_RETAIL_DEV_FOLDS`` (development, all choices) and, with ``--final``, the
final test: origin 2011-08-29, the last 13 complete weeks (scored once, after the development run;
labelled final; nothing is chosen from it). Metrics: RMSSE (primary), MASE, MAE, bias, VN1 score with 95%
bootstrap intervals over series (1,000 resamples); paired RMSSE differences over series
(``paired_difference``).

H6 rule, fixed before any score was computed: per model, H6 holds on the final test if the paired RMSSE
difference ``netted - dropped`` has a 95% interval entirely below zero, is refuted if the mean difference
is zero or above, and is inconclusive otherwise.

Run from the repo root (``PYTHONPATH=backend/src:.``):
``python research/experiments/online_retail.py [--models ...]`` (development; forecasts cached under
``research/.cache/online_retail``) and once, at the end, ``python research/experiments/online_retail.py
--final``. Writes ``research/results/online_retail/{dev.json, final.json, SUMMARY.md, dev_rmsse.png}``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from almanac.engine.calendar import daily_to_weekly, regularize
from almanac.engine.cleaning import clean_order_lines
from almanac.engine.metrics import ORIGIN, SCALE_MASE, SCALE_RMSSE, evaluate, naive_scales
from almanac.engine.models.base import MEAN, STEP, prediction_matrix
from almanac.engine.models.registry import ModelSettings, build_model
from almanac.engine.types import IN_STOCK, PERIOD, PRICE, SERIES, TARGET, ForecastConfig
from research.common import (
    BOOTSTRAP_RESAMPLES,
    HORIZON,
    ONLINE_RETAIL_DEV_FOLDS,
    RESULTS,
    ROOT,
    Fold,
    load_online_retail,
    paired_difference,
    timed,
    write_result,
)
from research.data.prepare import UCI_NON_PRODUCT_PATTERNS, read_online_retail

CACHE = ROOT / ".cache" / "online_retail"
RAW = ROOT / "data" / "raw" / "online_retail_ii" / "online_retail_II.xlsx"
OUT = RESULTS / "online_retail"
MODELS = ("ma13", "tsb", "auto_ets", "lightgbm")
VARIANTS = ("netted", "dropped", "naive", "netted_lookahead")
FALLBACKS = ("ma13", "zero")
REPORTED = ("rmsse", "mase", "mae", "bias", "vn1")
COMPARISONS = (
    ("netted", "dropped"),
    ("netted", "naive"),
    ("dropped", "naive"),
    ("netted_lookahead", "netted"),
)
SEASON = ForecastConfig().season_length
_WEEK = pd.Timedelta(weeks=1)


def final_fold(target: pd.DataFrame) -> Fold:
    origin = target[PERIOD].max() - HORIZON * _WEEK
    return Fold(f"final-{origin.date().isoformat()}", origin)


# --- data -------------------------------------------------------------------------------------------------


def order_lines() -> pd.DataFrame:
    """All order lines in the cleaning input format, built as ``prepare.py`` does (cached; reading the
    workbook takes over a minute). Customer references stay in the local, ignored cache."""
    path = CACHE / "order_lines.parquet"
    if not path.exists():
        lines, _ = read_online_retail(RAW)
        frame = pd.DataFrame(
            {
                "sku": lines["StockCode"].astype(str),
                "timestamp": lines["InvoiceDate"],
                "quantity": lines["Quantity"],
                "order_id": lines["Invoice"].astype(str),
                "unit_price": lines["Price"],
                "customer_ref": lines["Customer ID"].astype("string"),
                "is_cancellation": lines["Invoice"].astype(str).str.startswith("C"),
            }
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(path, index=False)
    return pd.read_parquet(path)


def weekly(daily: pd.DataFrame, start: pd.Timestamp, origin: pd.Timestamp) -> pd.DataFrame:
    rows, _ = daily_to_weekly(daily, data_start=start, data_end=origin + pd.Timedelta(days=6))
    return regularize(rows, end=origin)


def naive_daily(lines: pd.DataFrame) -> pd.DataFrame:
    """``prepare.py``'s naive variant: negative and cancellation lines dropped, nothing else."""
    kept = lines.loc[(lines["quantity"] >= 0) & ~lines["is_cancellation"]]
    return (
        kept.assign(date=kept["timestamp"].dt.normalize(), revenue=kept["quantity"] * kept["unit_price"])
        .groupby(["sku", "date"], as_index=False)
        .agg(quantity=("quantity", "sum"), revenue=("revenue", "sum"))
        .rename(columns={"sku": SERIES})
        .astype({"quantity": np.float64})
    )


def training_panels(lines: pd.DataFrame, target: pd.DataFrame, fold: Fold) -> dict[str, pd.DataFrame]:
    """The training panel of every variant at ``fold``, from the lines known at its origin."""
    start = lines["timestamp"].min().normalize()
    known = lines.loc[lines["timestamp"] < fold.origin + _WEEK]
    reversal = (known["quantity"] < 0) | known["is_cancellation"]
    netted, _ = clean_order_lines(known, non_product_patterns=UCI_NON_PRODUCT_PATTERNS)
    dropped, _ = clean_order_lines(known.loc[~reversal], non_product_patterns=UCI_NON_PRODUCT_PATTERNS)
    return {
        "netted": weekly(netted, start, fold.origin),
        "dropped": weekly(dropped, start, fold.origin),
        "naive": weekly(naive_daily(known), start, fold.origin),
        "netted_lookahead": target.loc[target[PERIOD] <= fold.origin].reset_index(drop=True),
    }


# --- forecasts --------------------------------------------------------------------------------------------


def forecast(train: pd.DataFrame, name: str) -> tuple[pd.DataFrame, int]:
    """``name``'s forecast of every training series, with non-finite rows replaced along MA(13), zero."""
    settings = ModelSettings(season_length=SEASON, n_jobs=1)
    columns = [c for c in (SERIES, PERIOD, TARGET, PRICE, IN_STOCK) if c in train.columns]
    data = train[columns]
    ids = pd.Index(np.sort(data[SERIES].unique()), name=SERIES)
    mean = prediction_matrix(build_model(name, settings).fit(data).predict(HORIZON), ids, HORIZON)
    failed = ~np.isfinite(mean).all(axis=1)
    n_failed = int(failed.sum())
    for fallback in FALLBACKS:
        still = ~np.isfinite(mean).all(axis=1)
        if not still.any() or fallback == name:
            continue
        subset = data.loc[data[SERIES].isin(ids[still])]
        mean[still] = prediction_matrix(
            build_model(fallback, settings).fit(subset).predict(HORIZON), ids[still], HORIZON
        )
    frame = pd.DataFrame(
        {
            SERIES: np.repeat(ids.to_numpy(), HORIZON),
            STEP: np.tile(np.arange(1, HORIZON + 1), len(ids)),
            MEAN: np.maximum(mean, 0.0).ravel(),
        }
    )
    return frame, n_failed


def cached_forecasts(
    lines: pd.DataFrame, target: pd.DataFrame, fold: Fold, models: Sequence[str]
) -> dict[tuple[str, str], pd.DataFrame]:
    """Forecasts per (variant, model) at ``fold``, computed once and cached with their timing."""
    out: dict[tuple[str, str], pd.DataFrame] = {}
    panels: dict[str, pd.DataFrame] | None = None
    for variant in VARIANTS:
        for name in models:
            path = CACHE / f"{fold.name}__{variant}__{name}.parquet"
            if not path.exists():
                if panels is None:
                    with timed() as clock:
                        panels = training_panels(lines, target, fold)
                    print(f"  {fold.name}: cleaned per origin in {clock['seconds']} s", flush=True)
                with timed() as clock:
                    frame, failed = forecast(panels[variant], name)
                frame.to_parquet(path, index=False)
                meta = {"fallbacks": failed, "series": int(frame[SERIES].nunique()), **clock}
                path.with_suffix(".json").write_text(json.dumps(meta))
                print(f"  {fold.name} {variant:17s} {name:9s} {clock['seconds']:7.1f}s", flush=True)
            out[(variant, name)] = pd.read_parquet(path)
    return out


# --- scoring ----------------------------------------------------------------------------------------------


def scored_rows(target: pd.DataFrame, fold: Fold, forecasts: pd.DataFrame) -> pd.DataFrame:
    """Forecast rows aligned with the full-information target and one normalizer for every variant."""
    history = target.loc[target[PERIOD] <= fold.origin]
    scales = pd.DataFrame(
        {SCALE_MASE: naive_scales(history, power=1.0), SCALE_RMSSE: naive_scales(history, power=2.0)}
    )
    actual = target.loc[(target[PERIOD] > fold.origin) & (target[PERIOD] <= fold.origin + HORIZON * _WEEK)]
    actual = actual.assign(**{STEP: ((actual[PERIOD] - fold.origin) / _WEEK).astype(int)})
    rows = actual[[SERIES, STEP, TARGET]].merge(forecasts, on=[SERIES, STEP], how="inner")
    rows = rows.join(scales, on=SERIES)
    return rows.assign(**{ORIGIN: fold.origin})


def per_series_rmsse(rows: pd.DataFrame) -> pd.Series:
    error = rows[MEAN] - rows[TARGET]
    unit = (error**2).groupby([rows[ORIGIN], rows[SERIES]]).mean()
    scale = rows.groupby([ORIGIN, SERIES])[SCALE_RMSSE].first()
    return np.sqrt(unit / scale).groupby(level=SERIES).mean()


def summary(rows: pd.DataFrame) -> dict[str, Any]:
    table = evaluate(rows, n_boot=BOOTSTRAP_RESAMPLES, seed=0).summary.set_index("metric")
    return {m: {k: float(table.loc[m, k]) for k in ("value", "ci_low", "ci_high")} for m in REPORTED} | {
        "n_series": int(table.loc["rmsse", "n_series"])
    }


def score(
    lines: pd.DataFrame, target: pd.DataFrame, folds: Sequence[Fold], models: Sequence[str]
) -> dict[str, Any]:
    """Metrics of every variant and model over ``folds`` on a common set of series per fold."""
    rows: dict[tuple[str, str], list[pd.DataFrame]] = {}
    coverage: dict[str, Any] = {}
    timings: dict[str, Any] = {}
    for fold in folds:
        forecasts = cached_forecasts(lines, target, fold, models)
        started = target.loc[target[PERIOD] <= fold.origin, SERIES].unique()
        common = set(started)
        for frame in forecasts.values():
            common &= set(frame[SERIES])
        coverage[fold.name] = {
            "target_series_started": len(started),
            "scored_series": len(common),
            "missing_by_variant": {
                v: len(set(started) - set(forecasts[(v, models[0])][SERIES])) for v in VARIANTS
            },
            "series_by_variant": {v: int(forecasts[(v, models[0])][SERIES].nunique()) for v in VARIANTS},
        }
        for key, frame in forecasts.items():
            scored = scored_rows(target, fold, frame.loc[frame[SERIES].isin(common)])
            rows.setdefault(key, []).append(scored)
            meta = json.loads(
                (CACHE / f"{fold.name}__{key[0]}__{key[1]}.parquet").with_suffix(".json").read_text()
            )
            timings.setdefault(f"{key[0]}/{key[1]}", {})[fold.name] = meta
    joined = {key: pd.concat(frames, ignore_index=True) for key, frames in rows.items()}
    metrics = {f"{v}/{m}": summary(r) for (v, m), r in joined.items()}
    rmsse = {key: per_series_rmsse(r) for key, r in joined.items()}
    differences = {
        f"{a}_minus_{b}/{m}": paired_difference(rmsse[(a, m)], rmsse[(b, m)])
        for m in models
        for a, b in COMPARISONS
    }
    return {
        "folds": [{"name": f.name, "origin": f.origin} for f in folds],
        "models": list(models),
        "variants": list(VARIANTS),
        "series": coverage,
        "metrics": metrics,
        "rmsse_differences": differences,
        "forecast_timings": timings,
    }


def h6(result: Mapping[str, Any]) -> dict[str, str]:
    verdict = {}
    for model in result["models"]:
        d = result["rmsse_differences"][f"netted_minus_dropped/{model}"]
        if d["ci_high"] < 0:
            verdict[model] = "holds"
        elif d["mean_difference"] >= 0:
            verdict[model] = "refuted"
        else:
            verdict[model] = "inconclusive"
    return verdict


# --- report -----------------------------------------------------------------------------------------------


def cell(entry: Mapping[str, float], digits: int = 3) -> str:
    return f"{entry['value']:.{digits}f} [{entry['ci_low']:.{digits}f}, {entry['ci_high']:.{digits}f}]"


def difference(d: Mapping[str, float]) -> str:
    return f"{d['mean_difference']:+.4f} [{d['ci_low']:+.4f}, {d['ci_high']:+.4f}]"


def tables(result: Mapping[str, Any]) -> list[str]:
    lines = [
        "| Variant | Model | RMSSE | MASE | VN1 score | Bias |",
        "|---|---|---|---|---|---|",
    ]
    for model in result["models"]:
        for variant in VARIANTS:
            m = result["metrics"][f"{variant}/{model}"]
            lines.append(
                f"| {variant} | {model} | {cell(m['rmsse'])} | {cell(m['mase'])} | {cell(m['vn1'])} "
                f"| {m['bias']['value']:+.3f} |"
            )
    lines += [
        "",
        "Paired RMSSE differences over series (negative favours the first variant):",
        "",
        "| Model | " + " | ".join(f"{a} - {b}" for a, b in COMPARISONS) + " |",
        "|" + "---|" * (1 + len(COMPARISONS)),
    ]
    for model in result["models"]:
        cells = [difference(result["rmsse_differences"][f"{a}_minus_{b}/{model}"]) for a, b in COMPARISONS]
        lines.append(f"| {model} | " + " | ".join(cells) + " |")
    series = result["series"]
    lines += [
        "",
        "| Fold | Target series started | Scored (common) | Series per variant |",
        "|---|---|---|---|",
    ]
    for fold, s in series.items():
        per_variant = ", ".join(f"{v} {n}" for v, n in s["series_by_variant"].items())
        lines.append(f"| {fold} | {s['target_series_started']} | {s['scored_series']} | {per_variant} |")
    return lines


def write_summary() -> None:
    dev = json.loads((OUT / "dev.json").read_text())
    final_path = OUT / "final.json"
    final = json.loads(final_path.read_text()) if final_path.exists() else None
    lines = [
        "# Online Retail II: netting per origin (H6)",
        "",
        "Written by `research/experiments/online_retail.py`. Each origin re-cleans the raw order lines",
        "known at that origin; forecasts of every variant are scored against demand cleaned with full",
        "information (`weekly.parquet`). Variants: `netted` (engine cleaning as of the origin), `dropped`",
        "(same, returns and cancellations removed instead of netted), `naive` (prepare.py's naive rule as",
        "of the origin), `netted_lookahead` (full-information panel cut at the origin: the look-ahead",
        "backtest). The target is itself netted, which favours netted demand by construction. RMSSE and",
        "MASE share one normalizer across variants. Brackets: 95% bootstrap intervals over series (1,000",
        "resamples); differences are paired over series. Models: ma13, tsb, auto_ets, lightgbm.",
        "",
        "## Development folds (origins " + ", ".join(f["origin"][:10] for f in dev["folds"]) + ")",
        "",
        *tables(dev),
        "",
    ]
    if final is None:
        lines += ["## Final test", "", "Not scored yet.", ""]
    else:
        lines += [
            f"## FINAL TEST (origin {final['folds'][0]['origin'][:10]}, last 13 complete weeks; scored once)",
            "",
            "Scored after the development run; nothing was chosen from these numbers.",
            "",
            *tables(final),
            "",
            "H6 per model (rule fixed in advance: a netted - dropped RMSSE interval below zero holds,",
            "a mean at or above zero refutes, otherwise inconclusive): "
            + ", ".join(f"{m}: {v}" for m, v in final["h6"].items())
            + ".",
            "",
        ]
    lines += ["Figure: `dev_rmsse.png` (development RMSSE by variant and model).", ""]
    (OUT / "SUMMARY.md").write_text("\n".join(lines))


def figure(result: Mapping[str, Any]) -> None:
    colors = {"netted": "#257de0", "dropped": "#f47230", "naive": "#00b894", "netted_lookahead": "#999999"}
    fig, ax = plt.subplots(figsize=(7, 3.2))
    models = result["models"]
    offsets = np.linspace(-0.27, 0.27, len(VARIANTS))
    for offset, variant in zip(offsets, VARIANTS, strict=True):
        for i, model in enumerate(models):
            e = result["metrics"][f"{variant}/{model}"]["rmsse"]
            ax.plot([i + offset] * 2, [e["ci_low"], e["ci_high"]], color=colors[variant], linewidth=2)
            ax.plot(
                i + offset,
                e["value"],
                "o",
                color=colors[variant],
                markersize=6,
                markeredgecolor="white",
                markeredgewidth=1.5,
                label=variant if i == 0 else None,
            )
    ax.set_xticks(range(len(models)), models, fontsize=9)
    ax.set_ylabel("Mean RMSSE (95% CI)", fontsize=9)
    ax.set_title(
        "Online Retail II development: RMSSE against full-information demand", fontsize=10, loc="left"
    )
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.grid(axis="y", color="#e5e5e5", linewidth=0.8)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(OUT / "dev_rmsse.png", dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--models", nargs="*", choices=MODELS, help="forecast only these models (cached)")
    parser.add_argument("--final", action="store_true", help="score the final test once (after development)")
    args = parser.parse_args()
    lines = order_lines()
    target = load_online_retail("cleaned")
    if args.final:
        with timed() as clock:
            result = score(lines, target, [final_fold(target)], MODELS)
        result |= {"label": "FINAL TEST: scored once after development", "h6": h6(result), "run": clock}
        write_result("online_retail/final", result)
    elif args.models:
        for fold in ONLINE_RETAIL_DEV_FOLDS:
            cached_forecasts(lines, target, fold, args.models)
        return
    else:
        with timed() as clock:
            result = score(lines, target, ONLINE_RETAIL_DEV_FOLDS, MODELS)
        result |= {"label": "development folds", "run": clock}
        write_result("online_retail/dev", result)
        figure(result)
    write_summary()


if __name__ == "__main__":
    main()
