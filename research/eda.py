"""Exploratory statistics and figures of the research datasets.

Usage (after ``python research/data/prepare.py``, with the backend environment active)::

    python research/eda.py

Writes ``research/results/eda/summary.json`` and three figures next to it. Every panel is the regular weekly
panel produced by prepare.py: VN1 phases 0 and 1 (the history of the phase 2 forecast), VN2 before round 1,
and Online Retail II after cleaning and after the naive variant.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.ticker import FuncFormatter

from almanac.engine.classify import classify
from almanac.engine.types import IN_STOCK, PERIOD, PRICE, SERIES, TARGET, DemandClass, ForecastConfig

HERE = Path(__file__).resolve().parent
PROCESSED = HERE / "data" / "processed"
RESULTS = HERE / "results" / "eda"
SEASON = 52
CLASS_ORDER = [
    DemandClass.SMOOTH,
    DemandClass.ERRATIC,
    DemandClass.INTERMITTENT,
    DemandClass.LUMPY,
    DemandClass.SHORT,
]
SERIES_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
INK, SECONDARY_INK, GRID, BASELINE = "#191919", "#666666", "#e7e7e7", "#c2c2c2"


@dataclass(frozen=True, slots=True)
class Dataset:
    key: str
    label: str
    path: str
    records_stock: bool


DATASETS = (
    Dataset("vn1", "VN1", "vn1/panel_phase01.parquet", records_stock=False),
    Dataset("vn2", "VN2", "vn2/panel_week_0.parquet", records_stock=True),
    Dataset("online_retail", "Online Retail II", "online_retail/weekly.parquet", records_stock=False),
    Dataset(
        "online_retail_naive",
        "Online Retail II, naive",
        "online_retail/weekly_naive.parquet",
        records_stock=False,
    ),
)


def quantiles(
    values: pd.Series, levels: tuple[float, ...] = (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0)
) -> dict[str, float]:
    return {f"p{round(q * 100)}": round(float(values.quantile(q)), 3) for q in levels}


def concentration(totals: pd.Series) -> dict[str, float]:
    """Share of all units sold by the top series, and the share of series that sells 80% of the units."""
    ordered = np.sort(totals.to_numpy())[::-1]
    cumulative = np.cumsum(ordered) / ordered.sum()
    top = {
        f"top_{p}pct_series_unit_share": float(cumulative[max(1, int(len(ordered) * p / 100)) - 1])
        for p in (1, 10, 20)
    }
    series_for_80 = int(np.searchsorted(cumulative, 0.8)) + 1
    return {k: round(v, 3) for k, v in top.items()} | {
        "series_share_for_80pct_units": round(series_for_80 / len(ordered), 3)
    }


def yearly_correlation(weeks: np.ndarray) -> np.ndarray:
    """Row-wise Pearson correlation between the last 52 columns and the 52 before them; NaN for flat rows."""
    previous = weeks[:, :SEASON] - weeks[:, :SEASON].mean(axis=1, keepdims=True)
    recent = weeks[:, SEASON:] - weeks[:, SEASON:].mean(axis=1, keepdims=True)
    scale = np.sqrt((previous**2).sum(axis=1) * (recent**2).sum(axis=1))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(scale > 0, (previous * recent).sum(axis=1) / scale, np.nan)


def seasonality(panel: pd.DataFrame) -> dict[str, Any]:
    """Year-over-year correlation of the total and of every series with two full years of history."""
    first = panel[PERIOD].max() - pd.Timedelta(weeks=2 * SEASON - 1)
    window = panel.loc[panel[PERIOD] >= first]
    weeks = window.pivot(index=SERIES, columns=PERIOD, values=TARGET).dropna()
    per_series = pd.Series(yearly_correlation(weeks.to_numpy())).dropna()
    total = yearly_correlation(window.groupby(PERIOD)[TARGET].sum().to_numpy()[None, :])[0]
    return {
        "aggregate_yearly_correlation": round(float(total), 3),
        "series_with_two_years": len(weeks),
        "series_yearly_correlation": quantiles(per_series, (0.25, 0.5, 0.75)),
    }


def describe(panel: pd.DataFrame, classes: pd.DataFrame, dataset: Dataset) -> dict[str, Any]:
    y = panel[TARGET]
    totals = panel.groupby(SERIES)[TARGET].sum()
    zero_share = (y == 0).groupby(panel[SERIES]).mean()
    history = classes["history_weeks"]
    summary: dict[str, Any] = {
        "label": dataset.label,
        "file": dataset.path,
        "series": int(panel[SERIES].nunique()),
        "rows": len(panel),
        "weeks": int(panel[PERIOD].nunique()),
        "first_week": str(panel[PERIOD].min().date()),
        "last_week": str(panel[PERIOD].max().date()),
        "total_units": float(y.sum()),
        "zero_week_share": round(float((y == 0).mean()), 3),
        "series_zero_week_share": quantiles(zero_share, (0.25, 0.5, 0.75)),
        "demand_classes": {c.value: int((classes["demand_class"] == c).sum()) for c in CLASS_ORDER},
        "history_weeks": quantiles(history),
        "series_with_52_weeks": int((history >= SEASON).sum()),
        "series_with_104_weeks": int((history >= 2 * SEASON).sum()),
        "volume_concentration": concentration(totals),
        "seasonality": seasonality(panel),
    }
    if PRICE in panel.columns:
        summary["selling_weeks_with_price"] = round(float(panel.loc[y > 0, PRICE].notna().mean()), 3)
    if dataset.records_stock:
        out = ~panel[IN_STOCK]
        summary["out_of_stock_week_share"] = round(float(out.mean()), 3)
        summary["zero_weeks_out_of_stock_share"] = round(float(out[y == 0].mean()), 3)
        summary["series_ever_out_of_stock"] = int(out.groupby(panel[SERIES]).any().sum())
    return summary


def style(ax: Axes) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(BASELINE)
    ax.tick_params(colors=SECONDARY_INK, labelsize=8, length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def thousands(value: float, _: int) -> str:
    return f"{value / 1000:,.0f}K" if abs(value) >= 1000 else f"{value:,.0f}"


def plot_weekly_totals(panels: dict[str, pd.DataFrame], path: Path) -> None:
    figure, axes = plt.subplots(3, 1, figsize=(8, 7.5), layout="constrained")
    for ax, key in zip(axes, ("vn1", "vn2", "online_retail"), strict=True):
        totals = panels[key].groupby(PERIOD)[TARGET].sum()
        ax.plot(totals.index, totals.to_numpy(), color=SERIES_COLORS[0], linewidth=1.6, label="Cleaned")
        if key == "online_retail":
            naive = panels["online_retail_naive"].groupby(PERIOD)[TARGET].sum()
            ax.plot(naive.index, naive.to_numpy(), color=SERIES_COLORS[1], linewidth=1.6, label="Naive")
            ax.legend(frameon=False, fontsize=8, labelcolor=SECONDARY_INK, loc="upper left")
        ax.set_title(next(d.label for d in DATASETS if d.key == key), loc="left", fontsize=10, color=INK)
        ax.yaxis.set_major_formatter(FuncFormatter(thousands))
        ax.set_ylim(bottom=0)
        style(ax)
    axes[0].set_ylabel("Units per week", color=SECONDARY_INK, fontsize=8)
    figure.suptitle("Total weekly demand", x=0.01, ha="left", fontsize=12, color=INK)
    figure.savefig(path, dpi=150)
    plt.close(figure)


def plot_class_mix(summaries: dict[str, dict[str, Any]], path: Path) -> None:
    figure, ax = plt.subplots(figsize=(8, 3.2), layout="constrained")
    keys = [d.key for d in DATASETS][::-1]
    left = np.zeros(len(keys))
    for color, demand_class in zip(SERIES_COLORS, CLASS_ORDER, strict=True):
        shares = np.array(
            [summaries[k]["demand_classes"][demand_class.value] / summaries[k]["series"] for k in keys]
        )
        ax.barh(
            keys,
            shares,
            left=left,
            height=0.55,
            color=color,
            edgecolor="white",
            linewidth=2,
            label=demand_class.value,
        )
        for row, (start, share) in enumerate(zip(left, shares, strict=True)):
            if share >= 0.06:
                ink = "#0b0b0b" if color == "#f2a600" else "white"
                ax.text(
                    start + share / 2, row, f"{share:.0%}", ha="center", va="center", fontsize=8, color=ink
                )
        left += shares
    ax.set_yticks(
        range(len(keys)), [f"{summaries[k]['label']}  (n = {summaries[k]['series']:,})" for k in keys]
    )
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0%}"))
    style(ax)
    ax.grid(False)
    ax.spines["left"].set_visible(False)
    ax.legend(
        ncols=5,
        loc="lower left",
        bbox_to_anchor=(0, 1.02),
        frameon=False,
        fontsize=8,
        labelcolor=SECONDARY_INK,
    )
    ax.set_title(
        "Demand classes (Syntetos-Boylan-Croston), share of series",
        loc="left",
        fontsize=11,
        color=INK,
        pad=24,
    )
    figure.savefig(path, dpi=150)
    plt.close(figure)


def plot_history_lengths(classes: dict[str, pd.DataFrame], path: Path) -> None:
    figure, axes = plt.subplots(1, 3, figsize=(9, 3), layout="constrained")
    for ax, key in zip(axes, ("vn1", "vn2", "online_retail"), strict=True):
        history = classes[key]["history_weeks"]
        ax.hist(
            history,
            bins=np.arange(0, history.max() + 9, 8),
            color=SERIES_COLORS[0],
            edgecolor="white",
            linewidth=1,
        )
        ax.set_title(next(d.label for d in DATASETS if d.key == key), loc="left", fontsize=10, color=INK)
        ax.set_xlabel("Weeks from first sale to the last week", color=SECONDARY_INK, fontsize=8)
        style(ax)
    axes[0].set_ylabel("Series", color=SECONDARY_INK, fontsize=8)
    figure.suptitle("History length", x=0.01, ha="left", fontsize=12, color=INK)
    figure.savefig(path, dpi=150)
    plt.close(figure)


def online_retail_cleaning() -> dict[str, Any]:
    folder = PROCESSED / "online_retail"
    report = json.loads((folder / "cleaning_report.json").read_text())
    loading = json.loads((folder / "summary.json").read_text())
    return {"loading": loading, "cleaning_report": report}


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    min_history = ForecastConfig().min_history
    panels = {d.key: pd.read_parquet(PROCESSED / d.path) for d in DATASETS}
    classes = {key: classify(panel, min_history=min_history) for key, panel in panels.items()}
    summaries = {d.key: describe(panels[d.key], classes[d.key], d) for d in DATASETS}
    summaries["online_retail"]["cleaning"] = online_retail_cleaning()
    document = {
        "definitions": {
            "demand_classes": f"engine.classify with min_history={min_history} weeks, ADI 1.32 and CV2 0.49",
            "zero_week_share": "zero-demand share of the weeks in the regular panel (from each first sale)",
            "volume_concentration": "series ranked by total units over the panel",
            "seasonality": "Pearson correlation of the last 52 weekly values with the 52 before them, for "
            "the total of all series and for each series with at least 104 weeks of history",
        },
        "datasets": summaries,
    }
    (RESULTS / "summary.json").write_text(json.dumps(document, indent=2) + "\n")
    plot_weekly_totals(panels, RESULTS / "weekly_total_demand.png")
    plot_class_mix(summaries, RESULTS / "class_mix.png")
    plot_history_lengths(classes, RESULTS / "history_length.png")
    print(json.dumps(summaries, indent=2))


if __name__ == "__main__":
    main()
