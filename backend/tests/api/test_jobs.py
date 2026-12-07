"""The job queue's failure paths: lease expiry and reclaim, retries, burial after the last attempt (with the
kind's dead-job hook) and release on shutdown."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, text

from almanac.db.session import get_engine, session_scope
from almanac.jobs import queue
from almanac.jobs.queue import ClaimedJob
from almanac.jobs.worker import JobContext, LeaseLost, Retryable, Shutdown, Worker
from tests.conftest import Database

pytestmark = pytest.mark.db

KIND = "test_job"


def _enqueue(max_attempts: int = 3) -> int:
    with session_scope() as db:
        job_id = queue.enqueue(db, KIND, {"n": 1}, max_attempts=max_attempts)
    assert job_id is not None
    return job_id


def _expire_lease(admin_engine: Engine, job_id: int) -> None:
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(
            text("UPDATE jobs SET locked_until = now() - interval '1 second' WHERE id = :id"), {"id": job_id}
        )


def _due_now(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))


def _job(admin_engine: Engine, job_id: int) -> dict[str, object]:
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        row = connection.execute(
            text("SELECT status, attempts, locked_by, last_error FROM jobs WHERE id = :id"), {"id": job_id}
        ).mappings()
        return dict(row.one())


def _worker(handler: Callable[[ClaimedJob, JobContext], bool], dead: list[tuple[int, str]]) -> Worker:
    return Worker(
        get_engine(),
        {KIND: handler},
        lease_seconds=60,
        poll_seconds=0.01,
        on_dead={KIND: lambda job, reason: dead.append((job.id, reason))},
    )


def test_an_expired_lease_is_reclaimed_and_the_old_worker_loses_the_job(
    clean_db: Database, admin_engine: Engine
) -> None:
    job_id = _enqueue()
    first = queue.claim(get_engine(), "worker-a", lease_seconds=60)
    assert first is not None
    assert (first.id, first.attempts) == (job_id, 1)
    assert queue.claim(get_engine(), "worker-b", lease_seconds=60) is None  # leased

    _expire_lease(admin_engine, job_id)
    second = queue.claim(get_engine(), "worker-b", lease_seconds=60)
    assert second is not None
    assert (second.id, second.attempts) == (job_id, 2)
    assert queue.heartbeat(get_engine(), first, "worker-a", lease_seconds=60) is False
    assert queue.heartbeat(get_engine(), second, "worker-b", lease_seconds=60) is True
    # The old worker's late failure must not touch the job its successor now runs.
    assert queue.fail(get_engine(), first, "worker-a", "late") == "lost"
    assert _job(admin_engine, job_id)["status"] == "running"
    assert _job(admin_engine, job_id)["locked_by"] == "worker-b"


def test_retryable_failures_back_off_then_bury_the_job_and_call_its_dead_hook(
    clean_db: Database, admin_engine: Engine
) -> None:
    job_id = _enqueue(max_attempts=2)
    dead: list[tuple[int, str]] = []

    def handler(job: ClaimedJob, context: JobContext) -> bool:
        raise Retryable("smtp down")

    worker = _worker(handler, dead)
    assert worker.run_once()
    assert _job(admin_engine, job_id)["status"] == "queued"
    assert not worker.run_once()  # backing off
    assert dead == []
    _due_now(admin_engine)
    assert worker.run_once()
    assert _job(admin_engine, job_id) | {"locked_by": None} == {
        "status": "dead",
        "attempts": 2,
        "locked_by": None,
        "last_error": "smtp down",
    }
    assert dead == [(job_id, "smtp down")]


def test_a_job_whose_worker_died_on_the_last_attempt_is_buried_with_its_dead_hook(
    clean_db: Database, admin_engine: Engine
) -> None:
    job_id = _enqueue(max_attempts=1)
    claimed = queue.claim(get_engine(), "crashed-worker", lease_seconds=60)
    assert claimed is not None
    _expire_lease(admin_engine, job_id)  # the worker was killed: nothing renews or finishes the job
    dead: list[tuple[int, str]] = []
    ran: list[int] = []

    def handler(job: ClaimedJob, context: JobContext) -> bool:
        ran.append(job.id)
        return False

    assert _worker(handler, dead).run_once()
    assert ran == []
    assert _job(admin_engine, job_id)["status"] == "dead"
    assert dead == [(job_id, "lease expired after the last attempt")]


def test_shutdown_releases_the_job_without_counting_the_attempt(
    clean_db: Database, admin_engine: Engine
) -> None:
    job_id = _enqueue()
    dead: list[tuple[int, str]] = []

    def handler(job: ClaimedJob, context: JobContext) -> bool:
        raise Shutdown

    assert _worker(handler, dead).run_once()
    job = _job(admin_engine, job_id)
    assert (job["status"], job["attempts"], job["locked_by"]) == ("queued", 0, None)
    assert dead == []


def test_a_handler_that_lost_its_lease_leaves_the_job_to_its_new_owner(
    clean_db: Database, admin_engine: Engine
) -> None:
    job_id = _enqueue(max_attempts=1)
    dead: list[tuple[int, str]] = []

    def handler(job: ClaimedJob, context: JobContext) -> bool:
        raise LeaseLost

    assert _worker(handler, dead).run_once()
    assert _job(admin_engine, job_id)["status"] == "running"  # not failed, retried or buried
    assert dead == []


def test_a_failing_dead_hook_does_not_stop_the_worker(clean_db: Database, admin_engine: Engine) -> None:
    job_id = _enqueue(max_attempts=1)

    def handler(job: ClaimedJob, context: JobContext) -> bool:
        raise RuntimeError("boom")

    def hook(job: ClaimedJob, reason: str) -> None:
        raise RuntimeError("hook boom")

    worker = Worker(get_engine(), {KIND: handler}, lease_seconds=60, poll_seconds=0.01, on_dead={KIND: hook})
    assert worker.run_once()
    assert _job(admin_engine, job_id)["status"] == "dead"
