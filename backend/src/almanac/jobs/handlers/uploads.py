"""Upload processing: parse a received file and store its data (see :mod:`almanac.services.uploads`)."""

from __future__ import annotations

import uuid

from almanac.config import Settings
from almanac.db.session import DbContext, session_scope
from almanac.jobs.queue import ClaimedJob
from almanac.jobs.worker import Handler, JobContext, LeaseLost, Shutdown
from almanac.services import ingest, uploads
from almanac.storage import LocalBlobStore


def handlers(settings: Settings) -> dict[str, Handler]:
    store = LocalBlobStore(settings.storage_dir)

    def process(job: ClaimedJob, upload_id: uuid.UUID, context: JobContext) -> None:
        db_context = DbContext(org_id=job.org_id)
        with session_scope(db_context) as db:
            pending = uploads.start_processing(db, upload_id)
        if pending is None:
            return
        context.check()
        with store.open(pending.storage_key) as source:
            data = source.read(settings.max_upload_bytes + 1)
        if pending.kind == "sales":
            sales = ingest.parse_sales(data)
            context.check()
            with session_scope(db_context) as db:
                uploads.store_sales(db, upload_id, sales)
        else:
            catalog = ingest.parse_catalog(data)
            context.check()
            with session_scope(db_context) as db:
                uploads.store_catalog(db, upload_id, catalog)

    def process_upload(job: ClaimedJob, context: JobContext) -> bool:
        upload_id = uuid.UUID(job.payload["upload_id"])
        try:
            process(job, upload_id, context)
        except (Shutdown, LeaseLost):
            raise
        except Exception:
            # On the last attempt the job is buried; the upload must not stay "processing" forever.
            if job.attempts >= job.max_attempts:
                with session_scope(DbContext(org_id=job.org_id)) as db:
                    uploads.fail_unexpectedly(db, upload_id)
            raise
        return False

    return {uploads.PROCESS_JOB: process_upload}
