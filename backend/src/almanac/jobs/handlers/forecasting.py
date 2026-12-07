"""The forecast-run job."""

from __future__ import annotations

import uuid

from almanac.config import Settings
from almanac.jobs.queue import ClaimedJob
from almanac.jobs.worker import DeadHook, Handler, JobContext
from almanac.services import forecasting


def handlers(settings: Settings) -> dict[str, Handler]:
    def forecast_run(job: ClaimedJob, context: JobContext) -> bool:
        assert job.org_id is not None
        forecasting.execute(
            uuid.UUID(job.payload["run_id"]),
            job.org_id,
            settings,
            context,
            final_attempt=job.attempts >= job.max_attempts,
        )
        return False

    return {"forecast_run": forecast_run}


def dead_hooks(settings: Settings) -> dict[str, DeadHook]:
    def forecast_run_dead(job: ClaimedJob, reason: str) -> None:
        assert job.org_id is not None
        forecasting.fail_abandoned(uuid.UUID(job.payload["run_id"]), job.org_id, reason)

    return {"forecast_run": forecast_run_dead}
