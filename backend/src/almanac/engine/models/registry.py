"""Forecasters by name, so recipes, the pipeline and research code can refer to models as data."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from almanac.engine.models import statistical
from almanac.engine.models.base import Forecaster
from almanac.engine.models.baselines import MovingAverage, Naive, SeasonalNaive, Zero
from almanac.engine.models.gbm import LightGBMForecaster


@dataclass(frozen=True, slots=True)
class ModelSettings:
    """Run-wide settings a factory may use: the season length and the worker processes it may start."""

    season_length: int = 52
    n_jobs: int = 1


ModelFactory = Callable[[ModelSettings], Forecaster]

_FACTORIES: dict[str, ModelFactory] = {
    "naive": lambda settings: Naive(),
    "seasonal_naive": lambda settings: SeasonalNaive(settings.season_length),
    "ma13": lambda settings: MovingAverage(13),
    "zero": lambda settings: Zero(),
    "auto_ets": lambda settings: statistical.auto_ets(
        season_length=settings.season_length, n_jobs=settings.n_jobs
    ),
    "auto_theta": lambda settings: statistical.auto_theta(
        season_length=settings.season_length, n_jobs=settings.n_jobs
    ),
    "croston_sba": lambda settings: statistical.croston_sba(),
    "tsb": lambda settings: statistical.tsb(),
    "adida": lambda settings: statistical.adida(),
    "imapa": lambda settings: statistical.imapa(),
    "lightgbm": lambda settings: LightGBMForecaster(season_length=settings.season_length),
}


def register(name: str, factory: ModelFactory) -> None:
    """Add a model under a new name; the forecaster it builds must report that name."""
    if name in _FACTORIES:
        raise ValueError(f"model {name!r} is already registered")
    _FACTORIES[name] = factory


def model_names() -> tuple[str, ...]:
    return tuple(_FACTORIES)


def build_model(name: str, settings: ModelSettings | None = None) -> Forecaster:
    """A new, unfitted forecaster for ``name``."""
    try:
        factory = _FACTORIES[name]
    except KeyError:
        raise ValueError(f"unknown model {name!r}; registered: {', '.join(_FACTORIES)}") from None
    model = factory(settings or ModelSettings())
    if model.name != name:
        raise ValueError(f"factory for {name!r} built a model named {model.name!r}")
    return model
