"""Housekeeping: delete expired credentials, old counters and finished jobs, and the files of deleted
organizations."""

from __future__ import annotations

from sqlalchemy import text

from almanac.config import Settings
from almanac.db.session import session_scope
from almanac.jobs.queue import ClaimedJob
from almanac.jobs.worker import Handler, JobContext
from almanac.storage import LocalBlobStore, org_prefix

CLEANUP_STATEMENTS = (
    "DELETE FROM sessions WHERE expires_at < now()"
    " OR last_seen_at < now() - make_interval(mins => :idle_minutes)",
    "DELETE FROM email_tokens"
    " WHERE expires_at < now() - interval '1 day' OR used_at < now() - interval '1 day'",
    "DELETE FROM rate_limit_counters WHERE window_start < now() - interval '1 day'",
    "DELETE FROM jobs WHERE status = 'succeeded' AND finished_at < now() - interval '14 days'",
)


def handlers(settings: Settings) -> dict[str, Handler]:
    store = LocalBlobStore(settings.storage_dir)

    def maintenance(job: ClaimedJob, context: JobContext) -> bool:
        with session_scope() as db:
            for statement in CLEANUP_STATEMENTS:
                db.execute(text(statement), {"idle_minutes": settings.session_idle_minutes})
        return False

    def purge_org_files(job: ClaimedJob, context: JobContext) -> bool:
        store.delete_prefix(org_prefix(job.payload["org_id"]))
        return False

    return {"maintenance": maintenance, "purge_org_files": purge_org_files}
