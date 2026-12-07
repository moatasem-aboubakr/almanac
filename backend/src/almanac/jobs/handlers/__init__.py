"""Job handlers by kind. Each module contributes handlers through a ``handlers(settings)`` function."""

from __future__ import annotations

from almanac.config import Settings
from almanac.jobs.handlers import billing, forecasting, mail, maintenance, uploads
from almanac.jobs.worker import Handler


def build_handlers(settings: Settings) -> dict[str, Handler]:
    registry: dict[str, Handler] = {}
    for module in (mail, maintenance, forecasting, uploads, billing):
        registry.update(module.handlers(settings))
    return registry
