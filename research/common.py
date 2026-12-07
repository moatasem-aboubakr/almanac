"""Shared pieces of the research code: the fixed evaluation folds from PROTOCOL.md, data loaders, paired
comparisons and the metadata written next to every result file."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from almanac.engine import ENGINE_VERSION
from almanac.engine.types import PERIOD, SERIES

ROOT = Path(__file__).resolve().parent
PROCESSED = ROOT / "data" / "processed"
RESULTS = ROOT / "results"
HORIZON = 13
BOOTSTRAP_RESAMPLES = 1000


@dataclass(frozen=True, slots=True)
class Fold:
    """Fit on weeks up to and including ``origin``; score the ``HORIZON`` weeks after it."""

    name: str
    origin: pd.Timestamp


# VN1 development folds: three origins inside phase 0 (each scored on the 13 phase-0 weeks after it) and the
# official phase 1 (forecast from phase 0, scored on phase 1). Phase 2 is the final test and is not a fold.
VN1_DEV_FOLDS: tuple[Fold, ...] = (
    Fold("p0-2023-01-02", pd.Timestamp("2023-01-02")),
    Fold("p0-2023-04-03", pd.Timestamp("2023-04-03")),
    Fold("p0-2023-07-03", pd.Timestamp("2023-07-03")),
    Fold("phase1", pd.Timestamp("2023-10-02")),
)
VN1_FINAL_ORIGIN = pd.Timestamp("2024-01-01")

# Online Retail II: development origins before June 2011; the final test is the last 13 complete weeks.
ONLINE_RETAIL_DEV_FOLDS: tuple[Fold, ...] = (
    Fold("2011-03-07", pd.Timestamp("2011-03-07")),
    Fold("2011-04-04", pd.Timestamp("2011-04-04")),
    Fold("2011-05-02", pd.Timestamp("2011-05-02")),
    Fold("2011-05-30", pd.Timestamp("2011-05-30")),
)


def load_vn1_development() -> pd.DataFrame:
    """Phases 0 and 1: everything the development folds may see (phase 1 only as the last fold's actuals)."""
    return pd.read_parquet(PROCESSED / "vn1" / "panel_phase01.parquet")


def load_vn1_final() -> tuple[pd.DataFrame, pd.DataFrame]:
    """History for the final forecast (phases 0 and 1) and the phase 2 actuals. Call only after the
    configuration is frozen (PROTOCOL.md rule 3)."""
    history = pd.read_parquet(PROCESSED / "vn1" / "panel_phase01.parquet")
    actuals = pd.read_parquet(PROCESSED / "vn1" / "actuals_phase2.parquet")
    return history, actuals


def load_online_retail(variant: str = "cleaned") -> pd.DataFrame:
    name = {"cleaned": "weekly.parquet", "naive": "weekly_naive.parquet"}[variant]
    return pd.read_parquet(PROCESSED / "online_retail" / name)


def split(panel: pd.DataFrame, fold: Fold, horizon: int = HORIZON) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Training rows up to the origin (series that started by then) and the scored weeks after it."""
    train = panel.loc[panel[PERIOD] <= fold.origin]
    end = fold.origin + pd.Timedelta(weeks=horizon)
    scored = (panel[PERIOD] > fold.origin) & (panel[PERIOD] <= end)
    test = panel.loc[scored & panel[SERIES].isin(train[SERIES])]
    assert train[PERIOD].max() <= fold.origin
    return train, test


def paired_difference(
    a: pd.Series, b: pd.Series, *, resamples: int = BOOTSTRAP_RESAMPLES, seed: int = 0
) -> dict[str, float]:
    """Mean of ``a - b`` over the series both cover, with a 95% paired bootstrap interval over series.

    ``a`` and ``b`` are per-series values of one metric (indexed by series_id). A negative mean with an
    interval below zero means ``a`` is reliably lower (better, for error metrics)."""
    joined = pd.concat({"a": a, "b": b}, axis=1).dropna()
    differences = (joined["a"] - joined["b"]).to_numpy()
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(differences), size=(resamples, len(differences)))
    means = differences[draws].mean(axis=1)
    return {
        "mean_difference": float(differences.mean()),
        "ci_low": float(np.quantile(means, 0.025)),
        "ci_high": float(np.quantile(means, 0.975)),
        "n_series": len(differences),
    }


def environment() -> dict[str, Any]:
    """Hardware, software versions, git commit, engine version and machine load, recorded with every result
    (results written before engine 1.1.0 was frozen carry no engine version)."""
    packages = ("numpy", "pandas", "scipy", "statsforecast", "lightgbm", "torch", "chronos-forecasting")
    versions = {}
    for package in packages:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            continue
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return {
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "packages": versions,
        "git_commit": commit,
        "engine_version": ENGINE_VERSION,
        "load_average": list(os.getloadavg()),
    }


def write_result(name: str, payload: dict[str, Any]) -> Path:
    """Write ``results/<name>.json`` with the environment attached."""
    path = RESULTS / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"environment": environment(), **payload}
    path.write_text(json.dumps(body, indent=2, default=_json_default) + "\n")
    return path


def _json_default(value: Any) -> Any:
    if isinstance(value, pd.Timestamp | datetime):
        return value.isoformat()
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return None if np.isnan(value) else float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


@contextmanager
def timed() -> Iterator[dict[str, float]]:
    """Wall time and load average around a block: ``with timed() as t: ...; t['seconds']``."""
    record: dict[str, float] = {"load_before": os.getloadavg()[0]}
    started = time.perf_counter()
    yield record
    record["seconds"] = round(time.perf_counter() - started, 2)
    record["load_after"] = os.getloadavg()[0]


def per_series(evaluation_frame: pd.DataFrame, metric: str) -> pd.Series:
    """One metric per series from an ``engine.metrics.evaluate(...).per_series`` frame."""
    return evaluation_frame.set_index(SERIES)[metric]


def series_sample(panel: pd.DataFrame, n: int, *, seed: int = 0) -> Sequence[str]:
    """A reproducible random subset of series IDs (for expensive models, stated wherever used)."""
    ids = np.sort(panel[SERIES].unique())
    rng = np.random.default_rng(seed)
    return list(rng.choice(ids, size=min(n, len(ids)), replace=False))


VN1_SUBSAMPLE_SIZE = 2500
LIGHT_ENV = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMBA_NUM_THREADS": "1",
}
"""Thread limits for every research run: this work runs on a shared laptop at low priority (``nice``)."""


def vn1_subsample(panel: pd.DataFrame, n: int = VN1_SUBSAMPLE_SIZE, *, seed: int = 0) -> pd.DataFrame:
    """A fixed, class-stratified subset of VN1 series used by every development experiment.

    Classes are computed only from weeks up to the first development origin, so choosing the subset uses
    no information from any scored week. Each class keeps its share of the full panel."""
    from almanac.engine.classify import classify

    first = VN1_DEV_FOLDS[0].origin
    history = panel.loc[panel[PERIOD] <= first]
    classes = classify(history, min_history=8).set_index(SERIES)["demand_class"].astype(str)
    late = pd.Series("starts_later", index=pd.Index(sorted(set(panel[SERIES]) - set(classes.index))))
    strata = pd.concat([classes, late])
    rng = np.random.default_rng(seed)
    chosen: list[str] = []
    for _, members in strata.groupby(strata, sort=True):
        k = round(n * len(members) / len(strata))
        chosen.extend(rng.choice(np.sort(members.index.to_numpy()), size=min(k, len(members)), replace=False))
    return panel.loc[panel[SERIES].isin(chosen)].reset_index(drop=True)
