"""Billing jobs: cancel the Stripe subscription of a deleted organization."""

from __future__ import annotations

from almanac.config import Settings
from almanac.jobs.queue import ClaimedJob
from almanac.jobs.worker import Handler, JobContext, Retryable
from almanac.services import billing


def handlers(settings: Settings) -> dict[str, Handler]:
    def cancel_subscription(job: ClaimedJob, context: JobContext) -> bool:
        try:
            billing.cancel_subscription(settings, str(job.payload["subscription_id"]))
        except billing.CancellationFailed as exc:
            raise Retryable(str(exc)) from exc
        return False

    return {"cancel_subscription": cancel_subscription}
