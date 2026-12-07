"""PostgreSQL-backed job queue.

Delivery is at least once. A worker claims a job with ``FOR UPDATE SKIP LOCKED`` and holds a lease that it
renews while working; if the worker dies, the lease expires and another worker claims the job again.
Handlers must therefore be idempotent. Failed jobs are retried with exponential backoff up to
``max_attempts``, then marked ``dead`` and kept for inspection; the worker then runs the kind's dead-job
hook (see :data:`almanac.jobs.worker.DeadHook`), also when the job died with a worker on its last attempt.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

_CLAIM = text(
    """
    WITH next AS (
        SELECT id FROM jobs
        WHERE (status = 'queued' AND run_after <= now())
           OR (status = 'running' AND locked_until < now())
        ORDER BY run_after, id
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    UPDATE jobs SET status = 'running', attempts = jobs.attempts + 1, locked_by = :worker,
                    locked_until = now() + make_interval(secs => :lease)
    FROM next WHERE jobs.id = next.id
    RETURNING jobs.id, jobs.org_id, jobs.kind, jobs.payload, jobs.attempts, jobs.max_attempts
    """
)
_HEARTBEAT = text(
    """
    UPDATE jobs SET locked_until = now() + make_interval(secs => :lease)
    WHERE id = :id AND locked_by = :worker AND status = 'running'
    """
)
_COMPLETE = text(
    """
    UPDATE jobs SET status = 'succeeded', finished_at = now(), locked_by = NULL, locked_until = NULL,
                    payload = CASE WHEN :redact THEN '{}'::jsonb ELSE payload END
    WHERE id = :id AND locked_by = :worker
    """
)
_RETRY = text(
    """
    UPDATE jobs SET status = 'queued', run_after = now() + make_interval(secs => :delay), last_error = :error,
                    locked_by = NULL, locked_until = NULL
    WHERE id = :id AND locked_by = :worker
    """
)
_BURY = text(
    """
    UPDATE jobs SET status = 'dead', finished_at = now(), last_error = :error, locked_by = NULL,
                    locked_until = NULL
    WHERE id = :id AND locked_by = :worker
    """
)
_RELEASE = text(
    """
    UPDATE jobs SET status = 'queued', attempts = GREATEST(attempts - 1, 0),
                    locked_by = NULL, locked_until = NULL
    WHERE id = :id AND locked_by = :worker
    """
)

BACKOFF_BASE_SECONDS = 30
BACKOFF_MAX_SECONDS = 15 * 60


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    id: int
    org_id: uuid.UUID | None
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def enqueue(
    db: Session,
    kind: str,
    payload: dict[str, Any],
    *,
    org_id: uuid.UUID | None = None,
    delay: timedelta | None = None,
    max_attempts: int = 3,
    dedupe_key: str | None = None,
) -> int | None:
    """Add a job inside the caller's transaction, so it exists only if that transaction commits.

    Returns the job ID, or None when ``dedupe_key`` matches an existing job.
    """
    run_after = datetime.now(UTC) + (delay or timedelta(0))
    result = db.execute(
        text(
            """
            INSERT INTO jobs (org_id, kind, payload, status, attempts, max_attempts, run_after, dedupe_key)
            VALUES (:org_id, :kind, CAST(:payload AS jsonb), 'queued', 0, :max_attempts, :run_after,
                    :dedupe_key)
            ON CONFLICT (dedupe_key) DO NOTHING
            RETURNING id
            """
        ),
        {
            "org_id": org_id,
            "kind": kind,
            "payload": _json(payload),
            "max_attempts": max_attempts,
            "run_after": run_after,
            "dedupe_key": dedupe_key,
        },
    )
    job_id = result.scalar_one_or_none()
    return int(job_id) if job_id is not None else None


def claim(engine: Engine, worker: str, *, lease_seconds: int) -> ClaimedJob | None:
    with engine.begin() as connection:
        row = connection.execute(_CLAIM, {"worker": worker, "lease": lease_seconds}).mappings().first()
    if row is None:
        return None
    return ClaimedJob(
        id=int(row["id"]),
        org_id=row["org_id"],
        kind=str(row["kind"]),
        payload=dict(row["payload"]),
        attempts=int(row["attempts"]),
        max_attempts=int(row["max_attempts"]),
    )


def heartbeat(engine: Engine, job: ClaimedJob, worker: str, *, lease_seconds: int) -> bool:
    """Renew the lease. False means another worker has taken the job over and this one must stop."""
    with engine.begin() as connection:
        return (
            connection.execute(_HEARTBEAT, {"id": job.id, "worker": worker, "lease": lease_seconds}).rowcount
            == 1
        )


def complete(engine: Engine, job: ClaimedJob, worker: str, *, redact_payload: bool = False) -> None:
    with engine.begin() as connection:
        connection.execute(_COMPLETE, {"id": job.id, "worker": worker, "redact": redact_payload})


def fail(engine: Engine, job: ClaimedJob, worker: str, error: str, *, retryable: bool = True) -> str:
    """Record a failure; retry with backoff while attempts remain. Returns the job's new status, or
    ``"lost"`` when another worker has taken the job over (its lease expired), which then owns it."""
    error = error[:2000]
    with engine.begin() as connection:
        if retryable and job.attempts < job.max_attempts:
            delay = min(BACKOFF_BASE_SECONDS * 2 ** (job.attempts - 1), BACKOFF_MAX_SECONDS)
            result = connection.execute(
                _RETRY, {"id": job.id, "worker": worker, "delay": delay, "error": error}
            )
            status = "queued"
        else:
            result = connection.execute(_BURY, {"id": job.id, "worker": worker, "error": error})
            status = "dead"
        return status if result.rowcount == 1 else "lost"


def release(engine: Engine, job: ClaimedJob, worker: str) -> None:
    """Give a job back without counting the attempt (used on graceful shutdown)."""
    with engine.begin() as connection:
        connection.execute(_RELEASE, {"id": job.id, "worker": worker})


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"), default=str)
