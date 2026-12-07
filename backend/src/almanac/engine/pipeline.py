"""The production forecast: validate, classify, backtest, fit, calibrate and report.

The forecasting method is a :class:`Recipe`, data that maps each demand class to weighted registered models,
so research can replace it without code changes. :data:`PRODUCTION_RECIPE` is the default, chosen on the VN1
development folds (research/results/vn1/recipe.json, frozen in research/results/FROZEN_CONFIG.json): IMAPA
for smooth, intermittent and lumpy demand, the equal-weight mean of LightGBM and AutoTheta for erratic
demand and the naive forecast for series too short to classify. :data:`INTERIM_RECIPE` (AutoETS, TSB and a
13-week moving average) was the default before research and is kept for comparison.
"""

from __future__ import annotations

import dataclasses
import hashlib
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Self

import numpy as np
import pandas as pd

from almanac.engine import ENGINE_VERSION
from almanac.engine.backtest import MODEL, rolling_origins, run_backtest
from almanac.engine.calendar import validate_panel
from almanac.engine.calibration import (
    ALL_CLASSES,
    DEMAND_CLASS,
    QuantileMap,
    ScaleFunction,
    build_pools,
    fit_quantile_map,
    holdout_pits,
    level_scale,
    recalibrated_quantiles,
    sample_paths,
    scaled_errors,
    validate_coverage,
)
from almanac.engine.classify import classify
from almanac.engine.metrics import ORIGIN, evaluate
from almanac.engine.models.base import (
    STEP,
    FloatArray,
    check_horizon,
    prediction_frame,
    prediction_matrix,
)
from almanac.engine.models.ensemble import weighted_mean
from almanac.engine.models.registry import ModelSettings, build_model, model_names
from almanac.engine.types import (
    IN_STOCK,
    PERIOD,
    PRICE,
    SERIES,
    TARGET,
    DemandClass,
    ForecastConfig,
    ForecastOutput,
    quantile_column,
)

ProgressCallback = Callable[[str, float], None]
"""``progress(stage, fraction_done)``, called between stages; raising from it cancels the run."""

RECIPE_MODEL = "recipe"
FALLBACK_CHAIN: tuple[str, ...] = ("auto_ets", "ma13", "zero")
BASELINES: tuple[str, ...] = ("naive", "seasonal_naive", "ma13", "zero")
SERIES_METRICS: tuple[str, ...] = ("mase", "rmsse", "mae", "bias")
SUM_LENGTHS: tuple[int, ...] = (4, 8, 13)

_ONE_WEEK = pd.Timedelta(weeks=1)


@dataclass(frozen=True, slots=True)
class Recipe:
    """For each demand class, the registered models to combine and their weights (normalised at use)."""

    routes: Mapping[str, tuple[tuple[str, float], ...]]

    def __post_init__(self) -> None:
        missing = {str(c) for c in DemandClass} - set(self.routes)
        if missing:
            raise ValueError(f"recipe has no route for demand classes {sorted(missing)}")
        if any(not route or any(weight <= 0 for _, weight in route) for route in self.routes.values()):
            raise ValueError("every route needs at least one model, all with positive weights")

    def model_names(self) -> list[str]:
        return sorted({name for route in self.routes.values() for name, _ in route})

    def label(self, demand_class: str) -> str:
        """Name of the forecast a class gets: the model name, or ``w*model+...`` for a combination."""
        route = self.routes[demand_class]
        if len(route) == 1:
            return route[0][0]
        return "+".join(f"{weight:g}*{name}" for name, weight in route)

    def to_json(self) -> dict[str, list[list[str | float]]]:
        return {str(c): [[name, weight] for name, weight in route] for c, route in self.routes.items()}


INTERIM_RECIPE = Recipe(
    routes={
        DemandClass.SMOOTH: (("auto_ets", 1.0),),
        DemandClass.ERRATIC: (("auto_ets", 1.0),),
        DemandClass.INTERMITTENT: (("tsb", 1.0),),
        DemandClass.LUMPY: (("tsb", 1.0),),
        DemandClass.SHORT: (("ma13", 1.0),),
    }
)

PRODUCTION_RECIPE = Recipe(
    routes={
        DemandClass.SMOOTH: (("imapa", 1.0),),
        DemandClass.ERRATIC: (("lightgbm", 1.0), ("auto_theta", 1.0)),
        DemandClass.INTERMITTENT: (("imapa", 1.0),),
        DemandClass.LUMPY: (("imapa", 1.0),),
        DemandClass.SHORT: (("naive", 1.0),),
    }
)
"""The recipe chosen on the VN1 development folds (research/results/vn1/recipe.json)."""


class RecipeForecaster:
    """Forecaster that classifies the training panel and forecasts each series with its class's route.

    Each model of the recipe is fitted once, on all series whose class uses it. A series whose forecast
    is not finite falls back along :data:`FALLBACK_CHAIN`; after ``predict``, :attr:`assignments_` lists
    each series' class, the model that produced its forecast and the fallback reasons (empty if none).
    """

    name = RECIPE_MODEL

    def __init__(self, recipe: Recipe, settings: ModelSettings, *, min_history: int) -> None:
        self.recipe = recipe
        self.settings = settings
        self.min_history = min_history
        self.assignments_: pd.DataFrame | None = None
        self._train: pd.DataFrame | None = None
        self._classes: pd.Series | None = None

    def fit(self, train: pd.DataFrame) -> Self:
        self._train = train
        self._classes = classify(train, min_history=self.min_history).set_index(SERIES)[DEMAND_CLASS]
        self.assignments_ = None
        return self

    def predict(self, horizon: int) -> pd.DataFrame:
        check_horizon(horizon)
        if self._classes is None:
            raise RuntimeError("recipe: fit must be called before predict")
        series_ids = pd.Index(self._classes.index, name=SERIES)
        classes = self._classes.to_numpy()
        members = self.recipe.model_names()
        weights = np.zeros((len(series_ids), len(members)))
        for demand_class, route in self.recipe.routes.items():
            for name, weight in route:
                weights[classes == demand_class, members.index(name)] = weight
        stacked = np.full((len(members), len(series_ids), horizon), np.nan)
        for j, name in enumerate(members):
            rows = weights[:, j] > 0
            if rows.any():
                stacked[j, rows] = self._forecast(name, series_ids[rows], horizon)
        mean = weighted_mean(stacked, weights)

        used = np.array([self.recipe.label(c) for c in classes], dtype=object)
        reasons = np.full(len(series_ids), "", dtype=object)
        for name in FALLBACK_CHAIN:
            failed = ~np.isfinite(mean).all(axis=1) & (used != name)
            if failed.any():
                reasons[failed] = [
                    f"{r}; {u}: no finite forecast" if r else f"{u}: no finite forecast"
                    for r, u in zip(reasons[failed], used[failed], strict=True)
                ]
                mean[failed] = self._forecast(name, series_ids[failed], horizon)
                used[failed] = name
        assert np.isfinite(mean).all(), "the last fallback model must always produce a forecast"
        self.assignments_ = pd.DataFrame(
            {SERIES: series_ids, DEMAND_CLASS: classes, "model": used, "fallback": reasons}
        )
        return prediction_frame(series_ids, np.maximum(mean, 0.0))

    def _forecast(self, name: str, series_ids: pd.Index, horizon: int) -> FloatArray:
        assert self._train is not None
        train = self._train.loc[self._train[SERIES].isin(series_ids)]
        model = build_model(name, self.settings).fit(train)
        return prediction_matrix(model.predict(horizon), series_ids, horizon)


def data_fingerprint(panel: pd.DataFrame) -> str:
    """SHA-256 of the panel's canonical bytes: rows sorted by series and period, contract columns only,
    each column as length-prefixed fixed-width little-endian values (ids as UTF-8 joined by U+001F)."""
    frame = panel.sort_values([SERIES, PERIOD], kind="stable")
    digest = hashlib.sha256()
    for column in (SERIES, PERIOD, TARGET, PRICE, IN_STOCK):
        if column not in frame.columns:
            continue
        values = frame[column]
        if column == SERIES:
            data = "\x1f".join(values.astype(str)).encode()
        elif column == PERIOD:
            data = values.to_numpy(dtype="datetime64[ns]").astype("<i8").tobytes()
        elif column == IN_STOCK:
            data = values.to_numpy(dtype=bool).astype(np.uint8).tobytes()
        else:
            data = values.to_numpy(dtype="<f8").tobytes()
        digest.update(f"{column}:{len(data)}:".encode())
        digest.update(data)
    return digest.hexdigest()


def _clean(value: Any) -> Any:
    """Plain JSON value: numpy scalars to Python numbers, NaN and infinities to None."""
    if isinstance(value, float | np.floating):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def _summary_json(summary: pd.DataFrame) -> dict[str, dict[str, Any]]:
    return {
        row["metric"]: {k: _clean(row[k]) for k in ("value", "ci_low", "ci_high", "n_series")}
        for _, row in summary.iterrows()
    }


def _backtest_metrics(
    backtest: pd.DataFrame, classes: pd.Series, *, seed: int
) -> tuple[dict[str, Any], dict[str, Any], pd.DataFrame]:
    """Metric summaries per model, overall and per demand class (class at the last week), and the
    recipe's per-series metrics."""
    overall: dict[str, Any] = {}
    by_class: dict[str, dict[str, Any]] = {}
    recipe_series = pd.DataFrame(columns=[SERIES, *SERIES_METRICS])
    series_class = backtest[SERIES].map(classes)
    for model, rows in backtest.groupby(MODEL, sort=True):
        evaluation = evaluate(rows, seed=seed)
        overall[str(model)] = _summary_json(evaluation.summary)
        if model == RECIPE_MODEL:
            recipe_series = evaluation.per_series[[SERIES, *SERIES_METRICS]]
        for demand_class, subset in rows.groupby(series_class.loc[rows.index], sort=True):
            summary = evaluate(subset, seed=seed).summary
            by_class.setdefault(str(demand_class), {})[str(model)] = _summary_json(summary)
    return overall, by_class, recipe_series


def _coverage_json(coverage: pd.DataFrame) -> dict[str, Any]:
    """Coverage averaged over single steps and per k-week sum, for all series and per demand class."""

    def key(kind: str, nominal: float) -> str:
        return quantile_column(nominal) if kind == "quantile" else kind

    out: dict[str, Any] = {}
    for demand_class, rows in coverage.groupby(DEMAND_CLASS, sort=True):
        steps = rows.loc[rows["aggregation"] == "step"]
        means = steps.groupby(["kind", "nominal"], sort=False)["observed"].mean().reset_index()
        sums = rows.loc[rows["aggregation"] == "sum"]
        out[str(demand_class)] = {
            "n_series": int(rows["n"].iloc[0]),
            "steps_mean": {
                key(kind, nominal): _clean(v)
                for kind, nominal, v in zip(means["kind"], means["nominal"], means["observed"], strict=True)
            },
            "sums": {
                str(k): {key(r["kind"], r["nominal"]): _clean(r["observed"]) for _, r in group.iterrows()}
                for k, group in sums.groupby("k", sort=True)
            },
        }
    return out


class _Stages:
    """Times the pipeline stages and announces each one to the progress callback as it starts."""

    def __init__(self, progress: ProgressCallback | None) -> None:
        self.progress = progress
        self.timings: dict[str, float] = {}
        self._current: str | None = None
        self._started = time.perf_counter()

    def enter(self, name: str, fraction: float) -> None:
        now = time.perf_counter()
        if self._current is not None:
            self.timings[self._current] = round(now - self._started, 3)
        self._current, self._started = name, now
        if self.progress is not None:
            self.progress(name, fraction)


def _prepare(
    panel: pd.DataFrame, config: ForecastConfig, recipe: Recipe
) -> tuple[pd.DataFrame, list[pd.Timestamp]]:
    """Validated, sorted panel with the contract columns only, and the backtest origins."""
    validate_panel(panel)
    needed = set(recipe.model_names()) | set(FALLBACK_CHAIN) | set(BASELINES) | set(config.candidate_models)
    unknown = needed - set(model_names())
    if unknown:
        raise ValueError(f"unknown models {sorted(unknown)}; registered: {list(model_names())}")
    columns = [c for c in (SERIES, PERIOD, TARGET, PRICE, IN_STOCK) if c in panel.columns]
    panel = panel[columns].sort_values([SERIES, PERIOD], ignore_index=True)
    origins = rolling_origins(
        panel[PERIOD].max(),
        horizon=config.horizon,
        windows=config.backtest_windows,
        step=config.backtest_step,
    )
    if origins[-1] < panel[PERIOD].min():
        raise ValueError(f"the panel needs more than {config.horizon} weeks of history to backtest")
    return panel, origins


def _forecast_frame(
    series_index: pd.Index,
    mean: FloatArray,
    quantiles: FloatArray,
    last_period: pd.Timestamp,
    config: ForecastConfig,
) -> pd.DataFrame:
    frame = prediction_frame(series_index, mean)
    frame.insert(2, PERIOD, last_period + frame[STEP].to_numpy() * _ONE_WEEK)
    for j, q in enumerate(config.quantiles):
        frame[quantile_column(q)] = quantiles[:, :, j].ravel()
    return frame


def _quantile_maps(
    errors: pd.DataFrame, origins: list[pd.Timestamp], last_period: pd.Timestamp, config: ForecastConfig
) -> tuple[QuantileMap, QuantileMap]:
    """Quantile maps for the production forecast (PIT rows whose weeks end by ``last_period``) and for the
    coverage check at the last backtest origin (rows whose weeks end by that origin): identity maps when
    ``config.recalibrate`` is off or there are fewer than two backtest origins.

    The coverage map has the production map's structure (``fit_quantile_map(like=...)``): the same class
    curves and pooled fallbacks, each estimated from the fewer rows that end by the last origin. Choosing
    the curves by ``recalibration_min_rows`` again would validate a different map whenever a class (or the
    whole catalogue) has enough rows for the production map but not for the coverage map."""
    if not config.recalibrate or len(origins) < 2:
        return QuantileMap.identity(), QuantileMap.identity()
    pits = holdout_pits(
        errors,
        n_paths=config.n_sample_paths,
        sum_lengths=SUM_LENGTHS,
        seed=config.seed,
        cap_quantile=config.residual_cap_quantile,
    )

    def fit(before: pd.Timestamp, like: QuantileMap | None = None) -> QuantileMap:
        return fit_quantile_map(
            pits,
            before=before,
            by_class=config.recalibration_by_class,
            min_rows=config.recalibration_min_rows,
            mapped_below=config.recalibrate_below,
            like=like,
        )

    production = fit(last_period)
    return production, fit(origins[-1], like=production)


def forecast(
    panel: pd.DataFrame,
    config: ForecastConfig,
    *,
    progress: ProgressCallback | None = None,
    recipe: Recipe = PRODUCTION_RECIPE,
    scale: ScaleFunction = level_scale,
    n_jobs: int = 1,
) -> ForecastOutput:
    """Forecast every series of a regular weekly panel ``config.horizon`` weeks ahead, with uncertainty.

    1. Validate the panel. 2. Classify series at the last week. 3. Backtest the recipe, the baselines
    (:data:`BASELINES`) and ``config.candidate_models`` on ``config.backtest_windows`` rolling origins.
    4. Fit the recipe on all data and forecast. 5. Build sample paths from the recipe's scaled backtest
    errors (``scale`` gives ``s_i(o)``, capped at ``config.residual_cap_quantile``), read quantiles from
    them (at recalibrated levels when ``config.recalibrate``) and check their coverage out of sample.
    6. Assemble forecasts, paths, the series report and the run report. ``n_jobs`` is the number of worker
    processes the slow statistical models may use; it does not change the result. Forecasts and paths are
    byte-identical for the same input and ``config.seed``; only the report's timings vary.
    """
    stages = _Stages(progress)
    stages.enter("validate", 0.0)
    panel, origins = _prepare(panel, config, recipe)
    last_period = panel[PERIOD].max()

    stages.enter("classify", 0.05)
    classes = classify(panel, min_history=config.min_history)

    stages.enter("backtest", 0.1)
    settings = ModelSettings(season_length=config.season_length, n_jobs=n_jobs)
    recipe_model = RecipeForecaster(recipe, settings, min_history=config.min_history)
    others = [build_model(name, settings) for name in dict.fromkeys((*BASELINES, *config.candidate_models))]
    backtest = run_backtest(panel, [recipe_model, *others], origins=origins, horizon=config.horizon)

    stages.enter("fit", 0.6)
    predictions = recipe_model.fit(panel).predict(config.horizon)
    assert recipe_model.assignments_ is not None
    assignments = recipe_model.assignments_
    series_index = pd.Index(assignments[SERIES], name=SERIES)
    mean = prediction_matrix(predictions, series_index, config.horizon)

    stages.enter("calibrate", 0.75)
    errors = scaled_errors(
        backtest.loc[backtest[MODEL] == RECIPE_MODEL], panel, min_history=config.min_history, scale=scale
    )
    cap = config.residual_cap_quantile
    pools = build_pools(errors, horizon=config.horizon, cap_quantile=cap)
    paths = sample_paths(
        mean,
        scale(panel).reindex(series_index).to_numpy(),
        assignments[DEMAND_CLASS].tolist(),
        pools,
        n_paths=config.n_sample_paths,
        rng=np.random.default_rng(config.seed),
    )
    validation_origins = sorted(pd.Timestamp(o) for o in errors[ORIGIN].unique())
    production_map, validation_map = _quantile_maps(errors, validation_origins, last_period, config)
    quantiles, _ = recalibrated_quantiles(
        paths, config.quantiles, assignments[DEMAND_CLASS].tolist(), production_map
    )
    coverage = (
        validate_coverage(
            errors,
            quantiles=config.quantiles,
            n_paths=config.n_sample_paths,
            seed=config.seed,
            cap_quantile=cap,
            quantile_map=validation_map if config.recalibrate else None,
        )
        if len(validation_origins) >= 2
        else None
    )

    stages.enter("report", 0.9)
    class_of = classes.set_index(SERIES)[DEMAND_CLASS]
    overall, by_class, recipe_series = _backtest_metrics(backtest, class_of, seed=config.seed)
    series_report = classes.merge(assignments[[SERIES, "model", "fallback"]], on=SERIES, how="left").merge(
        recipe_series.rename(columns={m: f"backtest_{m}" for m in SERIES_METRICS}), on=SERIES, how="left"
    )
    report: dict[str, Any] = {
        "engine_version": ENGINE_VERSION,
        "config": {k: list(v) if isinstance(v, tuple) else v for k, v in dataclasses.asdict(config).items()},
        "recipe": recipe.to_json(),
        "fallback_chain": list(FALLBACK_CHAIN),
        "data": {
            "fingerprint": data_fingerprint(panel),
            "series": len(series_index),
            "rows": len(panel),
            "first_period": panel[PERIOD].min().date().isoformat(),
            "last_period": last_period.date().isoformat(),
        },
        "class_counts": {str(k): int(v) for k, v in class_of.value_counts().sort_index().items()},
        "models_used": {str(k): int(v) for k, v in assignments["model"].value_counts().sort_index().items()},
        "fallbacks": int((assignments["fallback"] != "").sum()),
        "backtest": {
            "origins": [o.date().isoformat() for o in origins],
            "models": [RECIPE_MODEL, *(m.name for m in others)],
            "metrics": overall,
            "metrics_by_class": by_class,
        },
        "calibration": {
            "scale": getattr(scale, "__name__", repr(scale)),
            "pool_sizes": {name: len(v) for name, v in pools.by_class.items()}
            | {ALL_CLASSES: len(pools.pooled)},
            "min_pool_size": pools.min_pool_size,
            "residual_cap_quantile": cap,
            "residual_cap": pools.cap,
            "recalibration": production_map.to_json(config.quantiles) if config.recalibrate else None,
            "coverage_recalibration": (
                validation_map.to_json(config.quantiles) if config.recalibrate else None
            ),
            "coverage_map_matches_production": (
                validation_map.structure() == production_map.structure() if config.recalibrate else None
            ),
            "coverage": _coverage_json(coverage) if coverage is not None else None,
            "coverage_test_origin": validation_origins[-1].date().isoformat(),
            "coverage_pool_origins": [o.date().isoformat() for o in validation_origins[:-1]],
        },
    }
    stages.enter("done", 1.0)
    report["timings_seconds"] = stages.timings
    return ForecastOutput(
        forecasts=_forecast_frame(series_index, mean, quantiles, last_period, config),
        sample_paths=paths,
        series_index=series_index,
        series_report=series_report,
        report=report,
    )
