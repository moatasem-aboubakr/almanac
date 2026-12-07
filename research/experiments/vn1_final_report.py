"""Figures, ``research/results/final/SUMMARY.md`` and ``final_summary.json`` of the final tests.

Called by ``vn1_final.py report`` (or run alone after it). Reads only result files written earlier
(``research/results/final/*.json``, ``research/results/vn1/frozen_confirm.json``,
``research/results/vn2/*.json``, ``research/results/online_retail/final.json``) and the frozen forecasts
cached by ``vn1_final.py`` for the failure-case figure.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from almanac.engine.types import PERIOD, SERIES, TARGET
from research.common import RESULTS, ROOT, VN1_FINAL_ORIGIN, load_vn1_final, write_result

OUT = RESULTS / "final"
CACHE = ROOT / ".cache" / "vn1_final"
TEXT = "#191919"
MUTED = "#666666"
GRID = "#e5e5e5"
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET = (
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
)
GRAY = "#9c9c9c"
TARGETS = ("weeks", "sum4", "sum8", "sum13")
LEVELS = ("50", "80", "90")
CLASSES = ("smooth", "erratic", "intermittent", "lumpy", "short")
LABELS = {
    "FROZEN (pipeline)": "FROZEN recipe (pipeline)",
    "chronos_bolt_small_mean": "Chronos-Bolt Small (mean)",
    "chronos_bolt_small_median": "Chronos-Bolt Small (median)",
    "chronos_2_mean": "Chronos-2 (mean)",
    "chronos_2_median": "Chronos-2 (median)",
}


def load(path: str) -> Any:
    return json.loads((ROOT.parent / path).read_text())


def style(ax: Any) -> None:
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(GRAY)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.set_axisbelow(True)


def family(name: str) -> tuple[str, str]:
    if name == "FROZEN (pipeline)":
        return "frozen", TEXT
    if name.startswith("chronos"):
        return "foundation (zero-shot)", VIOLET
    if name.startswith("lgb"):
        return "LightGBM", ORANGE
    if name in {"naive", "seasonal_naive", "ma13", "zero"}:
        return "baseline", GRAY
    if name in {"auto_ets", "auto_theta", "croston_sba", "tsb", "adida", "imapa"}:
        return "statistical", BLUE
    return "combination / recipe", AQUA


# --- figures ------------------------------------------------------------------------------------------


def figure_models(final: Mapping[str, Any]) -> None:
    models = final["post_freeze"]["models"]
    names = sorted(models, key=lambda n: models[n]["overall"]["rmsse"]["value"], reverse=True)
    fig, axes = plt.subplots(1, 2, figsize=(10, 0.27 * len(names) + 1.4), sharey=True)
    for ax, metric, title in zip(
        axes, ("rmsse", "vn1"), ("RMSSE (mean over series)", "VN1 score (pooled)"), strict=True
    ):
        for i, name in enumerate(names):
            e = models[name]["overall"][metric]
            _, color = family(name)
            ax.plot([e["ci_low"], e["ci_high"]], [i, i], color=color, linewidth=2, solid_capstyle="round")
            ax.plot(
                e["value"], i, "o", color=color, markersize=6, markeredgecolor="white", markeredgewidth=1.5
            )
        ax.set_title(title, fontsize=9, loc="left", color=TEXT)
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        style(ax)
        frozen = models["FROZEN (pipeline)"]["overall"][metric]["value"]
        ax.axvline(frozen, color=TEXT, linewidth=0.8, linestyle=(0, (3, 3)))
    axes[1].set_xlim(right=min(axes[1].get_xlim()[1], 1.6))
    axes[0].set_yticks(range(len(names)), [LABELS.get(n, n) for n in names], fontsize=8)
    handles, seen = [], set()
    for name in names:
        label, color = family(name)
        if label not in seen:
            seen.add(label)
            handles.append(plt.Line2D([], [], marker="o", color=color, linestyle="", label=label))
    fig.legend(handles=handles, frameon=False, fontsize=8, loc="lower center", ncol=len(handles))
    fig.suptitle(
        "VN1 phase 2 (final test), 2,500-series subsample: every candidate, POST-FREEZE (95% bootstrap CI)",
        fontsize=10,
        x=0.01,
        ha="left",
        color=TEXT,
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.97))
    fig.savefig(OUT / "final_model_comparison.png", dpi=150)
    plt.close(fig)


def figure_coverage(sub: Mapping[str, Any], full: Mapping[str, Any] | None, final: Mapping[str, Any]) -> None:
    dev = load("research/results/vn1/frozen_confirm.json")["coverage"]
    series = [
        ("development folds, frozen (frozen_confirm.json)", GRAY, dev["frozen"]),
        ("development folds, engine 1.0.0 calibration", YELLOW, dev["legacy"]),
        ("final test subsample, frozen", BLUE, sub["coverage"]),
    ]
    if full is not None:
        series.append(("final test all 15,053 series, frozen", ORANGE, full["coverage"]))
    series.append(
        (
            "final test subsample, engine 1.0.0 calibration (post-freeze)",
            AQUA,
            final["post_freeze_calibration_subsample"]["legacy"],
        )
    )
    cats = [(t, lv) for t in TARGETS for lv in LEVELS]
    fig, ax = plt.subplots(figsize=(10, 4.4))
    ax.axhspan(-5, 5, color="#f2f2f2", zorder=0)
    ax.axhline(0, color=GRAY, linewidth=0.8)
    width = 0.14
    offsets = np.linspace(-width * (len(series) - 1) / 2, width * (len(series) - 1) / 2, len(series))
    for (label, color, cov), off in zip(series, offsets, strict=True):
        for i, (t, lv) in enumerate(cats):
            e = cov["overall"][t][f"pit_{lv}"]
            nominal = float(lv)
            ax.plot(
                [i + off] * 2,
                [100 * e["ci_low"] - nominal, 100 * e["ci_high"] - nominal],
                color=color,
                linewidth=2,
            )
            ax.plot(
                i + off,
                100 * e["value"] - nominal,
                "o",
                color=color,
                markersize=5,
                markeredgecolor="white",
                markeredgewidth=1.0,
                label=label if i == 0 else None,
            )
    ax.set_xticks(range(len(cats)), [f"{t}\n{lv}%" for t, lv in cats], fontsize=8)
    for boundary in (2.5, 5.5, 8.5):
        ax.axvline(boundary, color=GRID, linewidth=0.8)
    ax.set_ylabel("observed minus nominal coverage (points, PIT)", fontsize=8, color=MUTED)
    ax.set_title(
        "Interval coverage of the frozen configuration (grey band: H4 tolerance of 5 points; 95% bootstrap CI)",
        fontsize=10,
        loc="left",
        color=TEXT,
    )
    style(ax)
    ax.legend(frameon=False, fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=3)
    fig.tight_layout()
    fig.savefig(OUT / "final_coverage.png", dpi=150)
    plt.close(fig)


def figure_coverage_by_class(sub: Mapping[str, Any], full: Mapping[str, Any] | None) -> None:
    sources = [("subsample", BLUE, sub)] + ([("all series", ORANGE, full)] if full else [])
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), sharey=True)
    for ax, lv in zip(axes, ("80", "90"), strict=True):
        ax.axhspan(-5, 5, color="#f2f2f2", zorder=0)
        ax.axhline(0, color=GRAY, linewidth=0.8)
        for k, (label, color, src) in enumerate(sources):
            for i, c in enumerate(CLASSES):
                for j, t in enumerate(("weeks", "sum13")):
                    e = src["coverage"]["by_class"][c][t][f"pit_{lv}"]
                    x = i + (k - 0.5 * (len(sources) - 1)) * 0.3 + (j - 0.5) * 0.12
                    marker = "o" if t == "weeks" else "s"
                    ax.plot(
                        [x, x],
                        [100 * e["ci_low"] - float(lv), 100 * e["ci_high"] - float(lv)],
                        color=color,
                        linewidth=1.5,
                    )
                    ax.plot(
                        x,
                        100 * e["value"] - float(lv),
                        marker,
                        color=color,
                        markersize=5,
                        markeredgecolor="white",
                        label=f"{label}, {'single weeks' if t == 'weeks' else '13-week sum'}"
                        if i == 0
                        else None,
                    )
        ax.set_xticks(range(len(CLASSES)), CLASSES, fontsize=8)
        ax.set_title(f"{lv}% interval: observed minus nominal (points)", fontsize=9, loc="left", color=TEXT)
        style(ax)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, fontsize=7, loc="lower center", ncol=4)
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(OUT / "final_coverage_by_class.png", dpi=150)
    plt.close(fig)


def figure_leaderboard(full: Mapping[str, Any]) -> None:
    official = full["official"]
    rows = [(name, entry["published"]) for name, entry in official["published"].items()]
    rows.append(("Almanac frozen engine 1.1.0", official["score"]))
    rows.sort(key=lambda r: r[1], reverse=True)
    fig, ax = plt.subplots(figsize=(8, 3.2))
    for i, (name, value) in enumerate(rows):
        ours = name.startswith("Almanac")
        color = BLUE if ours else GRAY
        if ours:
            ci = official["score_ci_bootstrap_over_series"]
            ax.plot([100 * ci["ci_low"], 100 * ci["ci_high"]], [i, i], color=BLUE, linewidth=2)
        ax.plot(100 * value, i, "o", color=color, markersize=7, markeredgecolor="white", markeredgewidth=1.5)
        ax.text(
            100 * value + (0 if ours else 0.6),
            i + (0.3 if ours else 0),
            f"{100 * value:.2f}%",
            va="bottom" if ours else "center",
            ha="center" if ours else "left",
            fontsize=8,
            color=TEXT,
        )
    ax.set_yticks(range(len(rows)), [r[0] for r in rows], fontsize=8)
    ax.set_xlabel(
        "VN1 phase 2 score, MAE% + |Bias%| (lower is better; official vn1_score.py)", fontsize=8, color=MUTED
    )
    ax.set_title(
        "VN1 final ranking and the frozen Almanac forecast (all 15,053 series)",
        fontsize=10,
        loc="left",
        color=TEXT,
    )
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    style(ax)
    fig.tight_layout()
    fig.savefig(OUT / "final_vn1_leaderboard.png", dpi=150)
    plt.close(fig)


def figure_failures(failures: Mapping[str, Any]) -> None:
    ids = [e[SERIES] for e in failures["largest_abs_error"][:4]]
    history, actuals = load_vn1_final()
    forecasts = pd.read_parquet(CACHE / "frozen_full_forecasts.parquet")
    fig, axes = plt.subplots(2, 2, figsize=(10, 5.4))
    start = VN1_FINAL_ORIGIN - pd.Timedelta(weeks=78)
    for ax, sid in zip(axes.ravel(), ids, strict=True):
        h = history.loc[(history[SERIES] == sid) & (history[PERIOD] > start)]
        a = actuals.loc[actuals[SERIES] == sid]
        f = forecasts.loc[forecasts[SERIES] == sid]
        ax.plot(h[PERIOD], h[TARGET], color=GRAY, linewidth=1.5, label="history (phases 0-1)")
        ax.plot(a[PERIOD], a[TARGET], color=TEXT, linewidth=2, label="phase 2 actual")
        ax.fill_between(
            f[PERIOD], f["q0.1"], f["q0.9"], color=BLUE, alpha=0.18, linewidth=0, label="80% interval"
        )
        ax.plot(f[PERIOD], f["mean"], color=BLUE, linewidth=2, label="frozen forecast")
        entry = next(e for e in failures["largest_abs_error"] if e[SERIES] == sid)
        ax.set_title(
            f"{sid} ({entry['class']}, {entry['model']}): {100 * entry['share_of_total_abs_error']:.1f}% of all |error|",
            fontsize=8,
            loc="left",
            color=TEXT,
        )
        ax.axvline(VN1_FINAL_ORIGIN, color=GRAY, linewidth=0.8, linestyle=(0, (3, 3)))
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        style(ax)
        ax.tick_params(axis="x", labelsize=7)
    axes[0, 0].legend(frameon=False, fontsize=7, loc="upper left")
    fig.suptitle(
        "VN1 phase 2: the four series with the largest absolute error of the frozen forecast",
        fontsize=10,
        x=0.01,
        ha="left",
        color=TEXT,
    )
    fig.tight_layout()
    fig.savefig(OUT / "final_failure_cases.png", dpi=150)
    plt.close(fig)


# --- summary --------------------------------------------------------------------------------------------


def ci(e: Mapping[str, float], digits: int = 3, scale: float = 1.0) -> str:
    return f"{scale * e['value']:.{digits}f} [{scale * e['ci_low']:.{digits}f}, {scale * e['ci_high']:.{digits}f}]"


def diff(d: Mapping[str, float], digits: int = 4) -> str:
    return f"{d['mean_difference']:+.{digits}f} [{d['ci_low']:+.{digits}f}, {d['ci_high']:+.{digits}f}]"


def point_lines(result: Mapping[str, Any]) -> list[str]:
    p = result["point"]
    lines = [
        "| Scope | n | RMSSE | MASE | VN1 score | Bias (units) | Scaled bias | Relative bias |",
        "|---|---|---|---|---|---|---|---|",
    ]
    rows = [("all classes", p["overall"])] + [(c, p["by_class"][c]) for c in CLASSES]
    for label, o in rows:
        lines.append(
            f"| {label} | {o['n_series']} | {ci(o['rmsse'])} | {ci(o['mase'])} | {ci(o['vn1'])} | "
            f"{ci(o['bias'], 2)} | {ci(o['scaled_bias'])} | {ci(o['relative_bias'])} |"
        )
    return lines


def coverage_lines(result: Mapping[str, Any]) -> list[str]:
    cov = result["coverage"]
    lines = [
        "| Target | 50% | 80% | 90% | Winkler 80% | SQL |",
        "|---|---|---|---|---|---|",
    ]
    for t in TARGETS:
        e = cov["overall"][t]
        lines.append(
            f"| {t} | {ci(e['pit_50'], 1, 100)} | {ci(e['pit_80'], 1, 100)} | {ci(e['pit_90'], 1, 100)} | "
            f"{ci(e['winkler_80'], 2)} | {ci(e['sql'], 3)} |"
        )
    lines += [
        "",
        f"Mean / max absolute coverage error (50/80/90%, four targets): {100 * cov['mean_abs_coverage_error']:.1f} / "
        f"{100 * cov['max_abs_coverage_error']:.1f} points. H4 (80% and 90% within 5 points for weeks and all sums): "
        f"{'holds' if cov['h4']['holds'] else 'refuted'}.",
        "",
        "Per class (PIT coverage, 80% / 90%):",
        "",
        "| Class | n | weeks | sum4 | sum8 | sum13 |",
        "|---|---|---|---|---|---|",
    ]
    for c in CLASSES:
        b = cov["by_class"][c]
        n = b["weeks"]["pit_80"]["n_series"]
        cells = [
            f"{100 * b[t]['pit_80']['value']:.1f} / {100 * b[t]['pit_90']['value']:.1f}" for t in TARGETS
        ]
        lines.append(f"| {c} | {n} | " + " | ".join(cells) + " |")
    hits = cov["quantile_hit_rates"]
    lines += [
        "",
        "Quantile hit rates (PIT, single weeks / 13-week sum; calibrated = the level):",
        "",
        "| " + " | ".join(hits["weeks"]) + " |",
        "|---" * len(hits["weeks"]) + "|",
        "| "
        + " | ".join(
            f"{100 * hits['weeks'][q]['pit']:.1f} / {100 * hits['sum13'][q]['pit']:.1f}"
            for q in hits["weeks"]
        )
        + " |",
    ]
    return lines


def write_summary(
    sub: Mapping[str, Any], full: Mapping[str, Any] | None, final: Mapping[str, Any]
) -> list[str]:
    post = final["post_freeze"]
    lines = [
        "# Final tests",
        "",
        "Written by `research/experiments/vn1_final.py` (stages `frozen`, `candidates`, `chronos`, `report`) and",
        "`research/experiments/vn1_final_report.py`; VN2 robustness check by `research/experiments/vn2_engine110.py`.",
        "Configuration: engine 1.1.0 frozen at git tag `frozen-1.1.0` (`research/results/FROZEN_CONFIG.json`);",
        "the stage checked version, `ForecastConfig` defaults, recipe, registry LightGBM and that `backend/src`",
        "equals the tag before forecasting. VN1 final test: forecast the 13 weeks of phase 2 (2024-01-08 to",
        "2024-04-01) from phases 0 and 1 (origin 2024-01-01), scored once per scope. Intervals: 95% bootstrap over",
        "series (1,000 resamples); differences paired over series. Coverage uses the randomized-PIT convention.",
        "",
        "## VN1 phase 2, frozen configuration",
        "",
        "### (a) Fixed 2,500-series subsample (`research/results/final/vn1_frozen_subsample.json`)",
        "",
        f"Classes at the origin: {sub['class_counts']}; models used: {sub['models_used']}; fallbacks: {sub['fallbacks']}.",
        f"Forecast wall time {sub['cost']['forecast']['seconds']} s (load {sub['cost']['forecast']['load_before']:.1f}), "
        f"peak RSS {sub['cost']['peak_rss_mb']} MB.",
        "",
        *point_lines(sub),
        "",
        *coverage_lines(sub),
        "",
    ]
    if full is not None:
        off = full["official"]
        lines += [
            "### (b) All 15,053 series (`research/results/final/vn1_frozen_full.json`)",
            "",
            f"Forecast wall time {full['cost']['forecast']['seconds']} s (load {full['cost']['forecast']['load_before']:.1f}), "
            f"peak RSS {full['cost']['peak_rss_mb']} MB; models used: {full['models_used']}; fallbacks: {full['fallbacks']}.",
            "",
            f"**Official score** (`vn1_score.py`, submission `{off['submission_file']}`): **{100 * off['score']:.2f}%** "
            f"(MAE% {100 * off['mae_pct']:.2f}%, Bias% {100 * off['bias_pct']:+.2f}%); 95% bootstrap interval over series "
            f"[{100 * off['score_ci_bootstrap_over_series']['ci_low']:.2f}%, {100 * off['score_ci_bootstrap_over_series']['ci_high']:.2f}%].",
            "",
            "| Published forecast | Published score | Recomputed (MAE%, Bias%) | Almanac minus it, paired bootstrap [95% CI] |",
            "|---|---|---|---|",
        ]
        for name, e in off["published"].items():
            r = e["recomputed"]
            d = e["almanac_minus_this"]
            lines.append(
                f"| {name} | {100 * e['published']:.2f}% | {100 * r['score']:.2f}% ({100 * r['mae_pct']:.2f}%, {100 * r['bias_pct']:+.2f}%) | "
                f"{100 * d['mean_difference']:+.2f} [{100 * d['ci_low']:+.2f}, {100 * d['ci_high']:+.2f}] points |"
            )
        lines += [
            "",
            f"Placement: better than {', '.join(off['placement']['better_than']) or 'none'}; behind "
            f"{', '.join(off['placement']['worse_than'])}.",
            "",
            *point_lines(full),
            "",
            *coverage_lines(full),
            "",
        ]
    lines += [
        "## POST-FREEZE table (VN1 phase 2, subsample; never used for any choice)",
        "",
        "Every development candidate at the phase 2 origin on the same 2,500 series, fallback chain applied as in",
        f"development; LightGBM in combinations = `{post['lightgbm_variant']}`. `recipe_from_members` rebuilds the frozen",
        f"recipe from the cached members: largest absolute difference to the pipeline's point forecast "
        f"{post['recipe_from_members_max_abs_difference_vs_pipeline']:.2e}. Differences: candidate minus the frozen",
        "pipeline (negative favours the candidate).",
        "",
        "| Model | RMSSE | MASE | VN1 score | Scaled bias | RMSSE minus frozen | VN1 minus frozen |",
        "|---|---|---|---|---|---|---|",
    ]
    models = post["models"]
    for name in sorted(models, key=lambda n: models[n]["overall"]["rmsse"]["value"]):
        o = models[name]["overall"]
        m = models[name].get("minus_frozen")
        lines.append(
            f"| {LABELS.get(name, name)} | {ci(o['rmsse'])} | {ci(o['mase'])} | {ci(o['vn1'])} | {ci(o['scaled_bias'])} | "
            f"{diff(m['rmsse']) if m else '-'} | {diff(m['vn1']) if m else '-'} |"
        )
    shown = [
        "FROZEN (pipeline)",
        post["lightgbm_variant"],
        "imapa",
        "tsb",
        "interim_recipe",
        "chronos_bolt_small_median",
        "chronos_2_median",
        "chronos_bolt_small_mean",
        "chronos_2_mean",
    ]
    lines += [
        "",
        "RMSSE and scaled bias by class at the origin (post-freeze):",
        "",
        "| Model | " + " | ".join(CLASSES) + " |",
        "|---" * (len(CLASSES) + 1) + "|",
    ]
    for name in shown:
        bc = models[name]["by_class"]
        lines.append(
            f"| {LABELS.get(name, name)} | "
            + " | ".join(
                f"{bc[c]['rmsse']['value']:.3f} / {bc[c]['scaled_bias']['value']:+.3f}" for c in CLASSES
            )
            + " |"
        )
    hyp = post["hypotheses_on_final_test"]
    lines += [
        "",
        "Hypotheses re-read on the final test (post-freeze; the verdicts of record are the development ones):",
        "",
        f"* H1: `{post['lightgbm_variant']}` minus IMAPA RMSSE {diff(hyp['H1']['lightgbm_minus_imapa_rmsse'])}; best statistical "
        f"model on the final test `{hyp['H1']['best_statistical_on_final']}` (difference {diff(hyp['H1']['lightgbm_minus_best_statistical_rmsse'])}).",
        f"* H2: relative RMSSE gain of LightGBM over IMAPA, smooth+erratic {hyp['H2']['dense_mean']:+.3f}, intermittent+lumpy "
        f"{hyp['H2']['sparse_mean']:+.3f} (per class {', '.join(f'{c} {v:+.3f}' for c, v in hyp['H2']['relative_gain_vs_imapa'].items())}).",
    ]
    for name, h in hyp["H3"].items():
        lines.append(
            f"* H3, {LABELS.get(name, name)}: RMSSE minus LightGBM {diff(h['rmsse_minus_lightgbm'])}; scaled bias on "
            f"intermittent {ci(h['scaled_bias_intermittent'])}; refutes H3: {h['refutes']}."
        )
    cal = final["post_freeze_calibration_subsample"]
    lines += [
        "",
        "Calibration on the final test (subsample, post-freeze comparison): PIT coverage 80% / 90%.",
        "",
        "| Configuration | weeks | sum4 | sum8 | sum13 | Coverage error mean / max | SQL weeks |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, label in (
        ("frozen", "frozen (cap99 + lower-tail recalibration)"),
        ("cap99", "cap99, no recalibration"),
        ("legacy", "engine 1.0.0 calibration"),
    ):
        c = cal[name]
        cells = [
            f"{100 * c['overall'][t]['pit_80']['value']:.1f} / {100 * c['overall'][t]['pit_90']['value']:.1f}"
            for t in TARGETS
        ]
        lines.append(
            f"| {label} | "
            + " | ".join(cells)
            + f" | {100 * c['mean_abs_coverage_error']:.1f} / {100 * c['max_abs_coverage_error']:.1f} | {ci(c['overall']['weeks']['sql'])} |"
        )
    failures = final.get("failure_cases_full")
    if failures:
        lines += [
            "",
            "## Failure cases (all series, frozen forecast)",
            "",
            f"The top 1% of series by absolute error carry {100 * failures['share_of_abs_error_top_1pct_series']:.1f}% of the total "
            f"absolute error, the top 10 series {100 * failures['share_of_abs_error_top_10_series']:.1f}%; "
            f"{failures['series_for_half_of_abs_error']} series make half of it. "
            f"{failures['series_with_zero_actual']['count']} series sold nothing in phase 2; the forecast gave them "
            f"{failures['series_with_zero_actual']['forecast_units']:,.0f} units "
            f"({100 * failures['series_with_zero_actual']['share_of_total_abs_error']:.1f}% of the absolute error).",
            "",
            "| Series | Class | Model | Forecast 13 wk | Actual 13 wk | Last 13 wk before origin | Same 13 wk last year | Share of |error| |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for e in failures["largest_abs_error"]:
            lines.append(
                f"| {e[SERIES]} | {e['class']} | {e['model']} | {e['forecast_13w']:,.0f} | {e['actual_13w']:,.0f} | "
                f"{e['sales_last_13w_before_origin']:,.0f} | {e['sales_same_13w_last_year']:,.0f} | {100 * e['share_of_total_abs_error']:.2f}% |"
            )
        lines += ["", "| Class | Σ|e| share | VN1 score of the class |", "|---|---|---|"]
        for r in failures["by_class"]:
            lines.append(f"| {r['demand_class']} | {100 * r['share_abs_e']:.1f}% | {r['vn1']:.3f} |")
        versus = failures["versus_published_by_class"]
        names = list(versus)
        lines += [
            "",
            "Where the points go, against the official naive benchmark and the winner (each cell: Σ|e| / Σe, as a",
            "percentage of all phase 2 sales; the score is the 'all' Σ|e| plus the absolute 'all' Σe):",
            "",
            "| Class | actual units | " + " | ".join(names) + " |",
            "|---" * (len(names) + 2) + "|",
        ]
        for c in [*CLASSES, "all"]:
            actual = failures["actual_units_by_class"].get(c, failures["total_units_phase2"])
            cells = [
                f"{100 * versus[n][c]['abs_e_share_of_total_sales']:.2f} / {100 * versus[n][c]['e_share_of_total_sales']:+.2f}"
                for n in names
            ]
            lines.append(f"| {c} | {actual:,.0f} | " + " | ".join(cells) + " |")
        lumpy = failures["lumpy"]
        lines += [
            "",
            f"Total units: phase 1 (Oct-Dec 2023) {failures['total_units_phase1']:,.0f}; phase 2 {failures['total_units_phase2']:,.0f}; "
            f"the same 13 weeks a year earlier {failures['total_units_same_13w_last_year']:,.0f}. Lumpy series: "
            f"{100 * lumpy['share_with_zero_phase2_sales']:.1f}% sold nothing in phase 2; forecast {lumpy['forecast_units']:,.0f} units "
            f"against {lumpy['actual_units']:,.0f} sold (their last 52 weeks / 4: {lumpy['last_52w_units_scaled_to_13w']:,.0f}); the 20 "
            f"most over-forecast lumpy series carry {100 * lumpy['share_of_class_overforecast_from_top_20_series']:.0f}% of the class's net over-forecast.",
            "",
            "Largest under- and over-forecasts (13-week totals):",
            "",
            "| Series | Class | Model | Forecast | Actual | Last 13 wk before origin | Same 13 wk last year |",
            "|---|---|---|---|---|---|---|",
        ]
        for e in failures["largest_under_forecast"] + failures["largest_over_forecast"]:
            lines.append(
                f"| {e[SERIES]} | {e['class']} | {e['model']} | {e['forecast_13w']:,.0f} | {e['actual_13w']:,.0f} | "
                f"{e['sales_last_13w_before_origin']:,.0f} | {e['sales_same_13w_last_year']:,.0f} |"
            )
    vn2 = RESULTS / "vn2" / "engine_1_1_0_recheck.json"
    if vn2.exists():
        v = json.loads(vn2.read_text())
        d = v["engine_1_1_0_minus_benchmark_paired"]
        d2 = v["engine_1_1_0_minus_engine_1_0_0_paired"]
        lines += [
            "",
            "## VN2: post-hoc robustness check on engine 1.1.0 (`research/results/vn2/engine_1_1_0_recheck.json`)",
            "",
            f"Pre-registered result (engine 1.0.0, frozen policy `{v['frozen_candidate']}`): **{v['pre_registered_engine_1_0_0_score']:,.1f} EUR**; "
            f"it stays the H5 result. Same policy on engine 1.1.0: {v['engine_1_1_0']['official_score']:,.1f} EUR "
            f"(fill rate {v['engine_1_1_0']['fill_rate']:.3f}); minus benchmark {d['total_difference']:+,.1f} "
            f"[{d['ci_low']:+,.1f}, {d['ci_high']:+,.1f}]; minus engine 1.0.0 {d2['total_difference']:+,.1f} "
            f"[{d2['ci_low']:+,.1f}, {d2['ci_high']:+,.1f}] EUR (paired over series). Stored 1.0.0 orders replay to "
            f"{v['engine_1_0_0_stored_orders']['official_score']:,.1f} EUR; benchmark {v['benchmark']['official_score']:,.1f} EUR. "
            f"Series whose order changed, per round: {v['series_with_a_different_order_per_round']}.",
        ]
    lines += [
        "",
        "## Online Retail II",
        "",
        "Scored once before (`research/results/online_retail/final.json`, `research/results/online_retail/SUMMARY.md`);",
        "not re-scored.",
        "",
        "Figures: `final_model_comparison.png`, `final_coverage.png`, `final_coverage_by_class.png`,",
        "`final_vn1_leaderboard.png`, `final_failure_cases.png`.",
        "",
    ]
    (OUT / "SUMMARY.md").write_text("\n".join(lines))
    return lines


def write_compact(sub: Mapping[str, Any], full: Mapping[str, Any] | None, final: Mapping[str, Any]) -> None:
    """``final_summary.json``: the headline numbers of every final test, each with its source file."""

    def keep(e: Mapping[str, float]) -> dict[str, float]:
        return {k: e[k] for k in ("value", "ci_low", "ci_high")}

    body: dict[str, Any] = {
        "vn1_subsample": {
            "source": "research/results/final/vn1_frozen_subsample.json",
            **{
                m: keep(sub["point"]["overall"][m])
                for m in ("rmsse", "mase", "vn1", "bias", "scaled_bias", "relative_bias")
            },
            "coverage_pit": {
                t: {lv: keep(sub["coverage"]["overall"][t][f"pit_{lv}"]) for lv in LEVELS} for t in TARGETS
            },
            "h4_holds": sub["coverage"]["h4"]["holds"],
        },
        "post_freeze_rmsse": {
            "source": "research/results/final/vn1_final.json",
            **{n: keep(m["overall"]["rmsse"]) for n, m in final["post_freeze"]["models"].items()},
        },
    }
    if full is not None:
        off = full["official"]
        body["vn1_full"] = {
            "source": "research/results/final/vn1_frozen_full.json",
            "official_score": off["score"],
            "mae_pct": off["mae_pct"],
            "bias_pct": off["bias_pct"],
            "score_ci": off["score_ci_bootstrap_over_series"],
            "placement": off["placement"],
            **{m: keep(full["point"]["overall"][m]) for m in ("rmsse", "mase", "vn1")},
            "coverage_pit": {
                t: {lv: keep(full["coverage"]["overall"][t][f"pit_{lv}"]) for lv in LEVELS} for t in TARGETS
            },
            "h4_holds": full["coverage"]["h4"]["holds"],
        }
    vn2 = RESULTS / "vn2" / "engine_1_1_0_recheck.json"
    if vn2.exists():
        v = json.loads(vn2.read_text())
        body["vn2"] = {
            "source": "research/results/vn2/final.json (pre-registered); research/results/vn2/engine_1_1_0_recheck.json (post-hoc)",
            "pre_registered_engine_1_0_0": v["pre_registered_engine_1_0_0_score"],
            "post_hoc_engine_1_1_0": v["engine_1_1_0"]["official_score"],
            "benchmark": v["benchmark"]["official_score"],
        }
    body["online_retail"] = {
        "source": "research/results/online_retail/final.json",
        "note": "scored once earlier; not re-scored",
    }
    write_result("final/final_summary", body)


def write_all() -> None:
    sub = json.loads((OUT / "vn1_frozen_subsample.json").read_text())
    full_path = OUT / "vn1_frozen_full.json"
    full = json.loads(full_path.read_text()) if full_path.exists() else None
    final = json.loads((OUT / "vn1_final.json").read_text())
    figure_models(final)
    figure_coverage(sub, full, final)
    figure_coverage_by_class(sub, full)
    if full is not None:
        figure_leaderboard(full)
        if final.get("failure_cases_full"):
            figure_failures(final["failure_cases_full"])
    write_summary(sub, full, final)
    write_compact(sub, full, final)


if __name__ == "__main__":
    write_all()
