"""Diagnostic behind amendment 1 of ``final_config.py`` (development data only; phase 2 is never loaded).

Rebuilds the pipeline's calibrate step at each VN1 development fold (4 backtest origins 4 weeks apart, cap99,
the recipe backtests cached by ``calibration.py``; the paths equal ``pipeline.forecast``'s) and scores the
published single-week quantiles read at the levels of several quantile maps, per quantile, fold and class.
It showed that the two-sided map's SQL rise came from the upper quantiles at fold 2023-01-02, while q0.05,
q0.1 and q0.25 improved at every fold. Prints the tables; writes nothing.

Run from the repo root (``PYTHONPATH=backend/src:.``):
``python research/experiments/recalibration_diagnostic.py``.
"""

from __future__ import annotations

import dataclasses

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
from research.common import HORIZON, paired_difference
from research.experiments import calibration as cal
from research.experiments import final_config as fc

CONFIG = ForecastConfig()


def pinball_rows() -> pd.DataFrame:
    panel = fc.development_panel()
    recipe = fc.recipe()
    plain = cal.recipe_backtest(panel, recipe, list(fc.DEV_ORIGINS))
    q = np.asarray(CONFIG.quantiles)
    frames = []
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
    return rows


def main() -> None:
    rows = pinball_rows()
    columns = [c for c in rows.columns if c.startswith("pin_")]
    base = rows.loc[rows["map"] == "identity"].set_index(["fold", SERIES])
    for name in ("two_sided", "pooled", "lower"):
        other = rows.loc[rows["map"] == name].set_index(["fold", SERIES])
        overall = paired_difference(
            other.groupby(level=SERIES)["sql"].mean(), base.groupby(level=SERIES)["sql"].mean()
        )
        delta = other[["sql", *columns]] - base[["sql", *columns]]
        print(f"{name} minus identity, single-week SQL: {overall}")
        print("  per quantile:", delta[columns].mean().round(4).to_dict())
        print("  per fold:", delta["sql"].groupby(level="fold").mean().round(4).to_dict())
        print("  per class:", delta["sql"].groupby(other["demand_class"]).mean().round(4).to_dict())


if __name__ == "__main__":
    main()
