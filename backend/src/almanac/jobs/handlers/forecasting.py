"""The forecast-run job."""

from __future__ import annotations

import uuid

from almanac.config import Settings
from almanac.jobs.queue import ClaimedJob
from almanac.jobs.worker import Handler, JobContext
from almanac.services import forecasting


def handlers(settings: Settings) -> dict[str, Handler]:
    def forecast_run(job: ClaimedJob, context: JobContext) -> bool:
        assert job.org_id is not None
        forecasting.execute(uuid.UUID(job.payload["run_id"]), job.org_id, settings, context)
        return False

    return {"forecast_run": forecast_run}
