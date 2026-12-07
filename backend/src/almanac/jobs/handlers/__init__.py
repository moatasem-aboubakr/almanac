"""Job handlers by kind. Each module contributes handlers through a ``handlers(settings)`` function."""

from __future__ import annotations

from almanac.config import Settings
from almanac.jobs.handlers import billing, forecasting, mail, maintenance, uploads
from almanac.jobs.worker import DeadHook, Handler


def build_handlers(settings: Settings) -> dict[str, Handler]:
    registry: dict[str, Handler] = {}
    for module in (mail, maintenance, forecasting, uploads, billing):
        registry.update(module.handlers(settings))
    return registry


def build_dead_hooks(settings: Settings) -> dict[str, DeadHook]:
    """What to record when a job of each kind is marked dead (see :data:`almanac.jobs.worker.DeadHook`)."""
    return {**forecasting.dead_hooks(settings), **uploads.dead_hooks(settings)}
