"""Diagnostic behind amendment 1 of ``final_config.py`` (development data only; phase 2 is never loaded).

Rebuilds the pipeline's calibrate step at each VN1 development fold (4 backtest origins 4 weeks apart, cap99,
the recipe backtests cached by ``calibration.py``; the paths equal ``pipeline.forecast``'s) and scores the
published single-week quantiles read at the levels of several quantile maps, per quantile, fold and class.
Amendment 1 rests on what it shows: where the two-sided map's SQL rise comes from (by quantile, fold and
class) and at which path levels each map reads each quantile. Prints the tables and writes them, with the
map levels per fold, class and aggregation, to ``research/results/calibration/recalibration_diagnostic.json``
(the first runs, before amendment 1 was written, only printed them).

Run from the repo root (``PYTHONPATH=backend/src:.``):
``python research/experiments/recalibration_diagnostic.py``.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import numpy as np
import pandas as pd

from almanac.engine.backtest import rolling_origins
from almanac.engine.calibration import (
    QuantileMap,
    build_pools,
    fit_quantile_map,
    holdout_pits,
    level_scale,
    recalibrated_quantiles,
    sample_paths,
    scaled_errors,
)
from almanac.engine.classify import classify
from almanac.engine.metrics import ORIGIN, naive_scales
from almanac.engine.models.base import MEAN, STEP
from almanac.engine.types import PERIOD, SERIES, TARGET, ForecastConfig
from research.common import HORIZON, paired_difference, write_result
from research.experiments import calibration as cal
from research.experiments import final_config as fc

CONFIG = ForecastConfig()


def pinball_rows() -> tuple[pd.DataFrame, dict[str, dict[str, Any]]]:
    """Scaled pinball loss per fold, map, series and quantile; and each map's levels per fold."""
    panel = fc.development_panel()
    recipe = fc.recipe()
    plain = cal.recipe_backtest(panel, recipe, list(fc.DEV_ORIGINS))
    q = np.asarray(CONFIG.quantiles)
    frames = []
    levels: dict[str, dict[str, Any]] = {}
    for origin in fc.DEV_ORIGINS:
        train = panel.loc[panel[PERIOD] <= origin]
        origins = rolling_origins(
            train[PERIOD].max(), horizon=HORIZON, windows=CONFIG.backtest_windows, step=CONFIG.backtest_step
        )
        errors = scaled_errors(
            cal.recipe_backtest(panel, recipe, origins),
            train,
            min_history=CONFIG.min_history,
            scale=level_scale,
        )
        pools = build_pools(errors, horizon=HORIZON, cap_quantile=CONFIG.residual_cap_quantile)
        classes = (
            classify(train, min_history=CONFIG.min_history).set_index(SERIES)["demand_class"].astype(str)
        )
        ids = classes.index
        fold = plain.loc[plain[ORIGIN] == origin]
        mean = fold.pivot(index=SERIES, columns=STEP, values=MEAN).reindex(ids).to_numpy()
        y = fold.pivot(index=SERIES, columns=STEP, values=TARGET).reindex(ids).to_numpy()
        paths = sample_paths(
            np.nan_to_num(mean),
            level_scale(train).reindex(ids).to_numpy(),
            classes.tolist(),
            pools,
            n_paths=CONFIG.n_sample_paths,
            rng=np.random.default_rng(CONFIG.seed),
        )
        pits = holdout_pits(
            errors, n_paths=CONFIG.n_sample_paths, seed=CONFIG.seed, cap_quantile=CONFIG.residual_cap_quantile
        )
        two_sided = fit_quantile_map(pits, before=origin, by_class=True)
        maps: dict[str, QuantileMap] = {
            "identity": QuantileMap.identity(),
            "two_sided": two_sided,
            "pooled": fit_quantile_map(pits, before=origin, by_class=False),
            "lower": dataclasses.replace(two_sided, mapped_below=fc.LOWER_CUT),
        }
        levels[origin.date().isoformat()] = {
            name: qmap.to_json(CONFIG.quantiles) for name, qmap in maps.items() if name != "identity"
        }
        mase = naive_scales(train, power=1.0).reindex(ids).to_numpy()
        keep = np.isfinite(y).all(axis=1) & np.isfinite(mean).all(axis=1)
        for name, qmap in maps.items():
            values, _ = recalibrated_quantiles(paths, CONFIG.quantiles, classes.tolist(), qmap)
            d = y[:, :, None] - values
            pinball = (np.maximum(q * d, (q - 1) * d) / mase[:, None, None])[keep].mean(axis=1)
            frames.append(
                pd.DataFrame(
                    {
                        "fold": origin.date().isoformat(),
                        "map": name,
                        SERIES: ids[keep],
                        "demand_class": classes.to_numpy()[keep],
                        **{f"pin_{level:g}": pinball[:, j] for j, level in enumerate(CONFIG.quantiles)},
                    }
                )
            )
        print(f"  fold {origin.date()} done", flush=True)
    rows = pd.concat(frames, ignore_index=True)
    rows["sql"] = rows[[c for c in rows.columns if c.startswith("pin_")]].mean(axis=1)
    return rows, levels


def main() -> None:
    rows, levels = pinball_rows()
    columns = [c for c in rows.columns if c.startswith("pin_")]
    base = rows.loc[rows["map"] == "identity"].set_index(["fold", SERIES])
    comparisons: dict[str, Any] = {}
    for name in ("two_sided", "pooled", "lower"):
        other = rows.loc[rows["map"] == name].set_index(["fold", SERIES])
        overall = paired_difference(
            other.groupby(level=SERIES)["sql"].mean(), base.groupby(level=SERIES)["sql"].mean()
        )
        delta = other[["sql", *columns]] - base[["sql", *columns]]
        by_fold = delta.groupby(level="fold")
        comparisons[f"{name}_minus_identity"] = {
            "sql_paired": overall,
            "per_quantile": delta[columns].mean().to_dict(),
            "per_fold_sql": by_fold["sql"].mean().to_dict(),
            "per_fold_per_quantile": {fold: group[columns].mean().to_dict() for fold, group in by_fold},
            "per_class_sql": delta["sql"].groupby(other["demand_class"]).mean().to_dict(),
            "per_fold_per_class_per_quantile": {
                fold: {
                    str(c): part[columns].mean().to_dict()
                    for c, part in group.groupby(other.loc[group.index, "demand_class"], sort=True)
                }
                for fold, group in by_fold
            },
        }
        print(f"{name} minus identity, single-week SQL: {overall}")
        print("  per quantile:", delta[columns].mean().round(4).to_dict())
        print("  per fold:", delta["sql"].groupby(level="fold").mean().round(4).to_dict())
        print("  per class:", delta["sql"].groupby(other["demand_class"]).mean().round(4).to_dict())
    write_result(
        "calibration/recalibration_diagnostic",
        {
            "description": (
                "Development folds only. Single-week scaled pinball loss (pinball / MASE scale, mean "
                "over the 13 weeks) of the published quantiles read at each map's levels, minus the same "
                "at nominal levels (identity), on the pipeline's capped sample paths; maps estimated from "
                "the fold's 4 backtest origins (fit_quantile_map before the fold origin, min_rows 500). "
                "Negative is better. 'lower' is the two-sided per-class map applied below 0.5 only (the "
                "shipped variant), designed after these tables had been seen."
            ),
            "comparisons": comparisons,
            "map_levels": levels,
        },
    )


if __name__ == "__main__":
    main()
