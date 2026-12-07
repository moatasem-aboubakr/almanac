"""What happens to forecast runs and uploads when their job goes wrong: a worker killed on every attempt,
database errors until the last attempt, a statement timeout, a lost lease, and cancelling a run nothing is
working on any more."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from almanac.config import get_settings
from almanac.db.session import get_engine
from almanac.jobs import queue
from almanac.jobs.worker import LeaseLost
from almanac.services import forecasting
from tests.api.helpers import Browser, run_jobs
from tests.api.test_runs import _org_with_data
from tests.api.test_uploads import SALES, owner_with_org, upload

pytestmark = pytest.mark.db


def _expire_leases(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE jobs SET locked_until = now() - interval '1 second'"))


def _due_now(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))


def _jobs(admin_engine: Engine, kind: str) -> list[dict[str, Any]]:
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        rows = connection.execute(
            text("SELECT status, attempts FROM jobs WHERE kind = :k ORDER BY id"), {"k": kind}
        ).mappings()
        return [dict(r) for r in rows]


def _start(browser: Browser, slug: str) -> str:
    response = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 6})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _run(browser: Browser, slug: str, run_id: str) -> dict[str, Any]:
    return browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()  # type: ignore[no-any-return]


def _killed_worker_claims(run_id: str) -> None:
    """A worker claims the run's job and starts the run, then dies (its lease is left to expire)."""
    job = queue.claim(get_engine(), "killed-worker", lease_seconds=60)
    assert job is not None
    assert job.kind == "forecast_run"
    assert job.org_id is not None
    assert forecasting._start(uuid.UUID(run_id), job.org_id) is not None


def test_a_run_whose_worker_dies_on_every_attempt_fails_and_unblocks_new_runs(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)
    for _ in range(2):  # forecast jobs have two attempts; the worker is killed (OOM, SIGKILL) during both
        _killed_worker_claims(run_id)
        _expire_leases(admin_engine)
    assert _run(browser, slug, run_id)["status"] == "running"

    run_jobs()  # the next claim finds no attempt left and buries the job
    assert _jobs(admin_engine, "forecast_run") == [{"status": "dead", "attempts": 3}]
    run = _run(browser, slug, run_id)
    assert run["status"] == "failed"
    assert run["error"] == forecasting.ABANDONED_MESSAGE
    assert browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 6}).status_code == 201


def test_database_errors_until_the_last_attempt_fail_the_run(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)

    def unavailable(*args: object, **kwargs: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))

    monkeypatch.setattr(forecasting, "_compute", unavailable)
    run_jobs()
    run = _run(browser, slug, run_id)
    assert (run["status"], run["stage"]) == ("queued", "waiting to retry")

    _due_now(admin_engine)
    run_jobs()
    assert _jobs(admin_engine, "forecast_run") == [{"status": "dead", "attempts": 2}]
    run = _run(browser, slug, run_id)
    assert run["status"] == "failed"
    assert run["error"] == forecasting.RETRIES_EXHAUSTED_MESSAGE
    monkeypatch.undo()
    assert browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 6}).status_code == 201


def test_forecast_reads_use_the_worker_timeout_in_one_repeatable_read_snapshot(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)
    seen: dict[str, str] = {}
    original = forecasting.load_data

    def observed(db: Session, org_id: uuid.UUID) -> forecasting.LoadedData:
        for setting in ("statement_timeout", "transaction_isolation", "transaction_read_only"):
            seen[setting] = str(db.execute(text(f"SHOW {setting}")).scalar_one())
        return original(db, org_id)

    monkeypatch.setattr(forecasting, "load_data", observed)
    monkeypatch.setattr(get_settings(), "worker_statement_timeout_ms", 123_000)
    run_jobs()
    assert _run(browser, slug, run_id)["status"] == "succeeded"
    assert seen == {
        "statement_timeout": "123s",
        "transaction_isolation": "repeatable read",
        "transaction_read_only": "on",
    }
    with get_engine().connect() as connection:  # the API keeps its own, short timeout
        assert connection.execute(text("SHOW statement_timeout")).scalar_one() == "15s"


def test_a_statement_timeout_fails_the_run_without_retrying_it(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)

    def slow(db: Session, org_id: uuid.UUID) -> forecasting.LoadedData:
        db.execute(text("SELECT pg_sleep(2)"))
        raise AssertionError("the statement timeout should have stopped the query")

    monkeypatch.setattr(forecasting, "load_data", slow)
    monkeypatch.setattr(get_settings(), "worker_statement_timeout_ms", 1_000)
    run_jobs()
    run = _run(browser, slug, run_id)
    assert run["status"] == "failed"
    assert run["error"] == forecasting.TIMEOUT_MESSAGE
    assert _jobs(admin_engine, "forecast_run") == [{"status": "succeeded", "attempts": 1}]


def test_cancel_finishes_a_running_run_whose_job_is_dead(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)
    _killed_worker_claims(run_id)
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE jobs SET status = 'dead', locked_by = NULL, locked_until = NULL"))
    assert browser.post(f"/api/v1/orgs/{slug}/runs", json={}).status_code == 409

    cancelled = browser.post(f"/api/v1/orgs/{slug}/runs/{run_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 6}).status_code == 201


def test_cancel_of_a_run_a_worker_holds_is_left_to_that_worker(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)
    _killed_worker_claims(run_id)  # its lease is still valid: as far as anyone knows, it is working
    cancelled = browser.post(f"/api/v1/orgs/{slug}/runs/{run_id}/cancel")
    assert cancelled.json()["status"] == "running"

    _expire_leases(admin_engine)
    run_jobs()  # the job is claimed again (attempt 2 of 2) and the flag stops the run
    assert _run(browser, slug, run_id)["status"] == "cancelled"


@pytest.mark.parametrize("step", ["_compute", "_save"])
def test_a_worker_never_overwrites_a_run_that_is_no_longer_running(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)
    original = getattr(forecasting, step)

    def cancel() -> None:
        # Cancelled while it looked queued (for example after another worker's lost lease) without the
        # cancel_requested flag that only a running run used to get.
        with admin_engine.begin() as connection:  # type: ignore[attr-defined]
            connection.execute(
                text(
                    "UPDATE forecast_runs SET status = 'cancelled', cancel_requested = false WHERE id = :id"
                ),
                {"id": run_id},
            )

    def cancelled_meanwhile(*args: Any, **kwargs: Any) -> Any:
        if step == "_save":  # after the last progress check, just before the results are written
            cancel()
            return original(*args, **kwargs)
        results = original(*args, **kwargs)
        cancel()
        return results

    monkeypatch.setattr(forecasting, step, cancelled_meanwhile)
    run_jobs()
    run = _run(browser, slug, run_id)
    assert (run["status"], run["is_active"]) == ("cancelled", False)
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        assert connection.execute(text("SELECT count(*) FROM recommendations")).scalar_one() == 0


def test_a_worker_that_lost_its_lease_leaves_the_run_to_the_new_owner(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)

    def lease_lost(*args: object, **kwargs: object) -> None:
        raise LeaseLost

    monkeypatch.setattr(forecasting, "_compute", lease_lost)
    run_jobs()
    # Not put back to "queued / waiting to retry" under the worker that took the job over.
    run = _run(browser, slug, run_id)
    assert (run["status"], run["stage"]) == ("running", "loading data")


def test_cancelling_a_queued_run_also_flags_it(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)
    assert browser.post(f"/api/v1/orgs/{slug}/runs/{run_id}/cancel").json()["status"] == "cancelled"
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        flagged = connection.execute(
            text("SELECT cancel_requested FROM forecast_runs WHERE id = :id"), {"id": run_id}
        ).scalar_one()
    assert flagged is True


# --- uploads --------------------------------------------------------------------------------------


def test_an_upload_whose_worker_dies_on_every_attempt_is_failed_and_can_be_sent_again(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner, slug = owner_with_org(app)
    created = upload(owner, slug, SALES).json()
    for _ in range(3):  # upload jobs have three attempts; the worker is killed while parsing each time
        assert queue.claim(get_engine(), "killed-worker", lease_seconds=60) is not None
        with admin_engine.begin() as connection:  # type: ignore[attr-defined]
            connection.execute(text("UPDATE uploads SET status = 'processing'"))
        _expire_leases(admin_engine)

    run_jobs()
    result = owner.get(f"/api/v1/orgs/{slug}/uploads/{created['id']}").json()
    assert result["status"] == "failed"
    assert "internal error" in result["error"]
    assert upload(owner, slug, SALES).status_code == 200
    run_jobs()
    assert owner.get(f"/api/v1/orgs/{slug}/uploads/{created['id']}").json()["status"] == "completed"


def test_an_upload_stuck_processing_without_a_live_job_is_processed_when_sent_again(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner, slug = owner_with_org(app)
    created = upload(owner, slug, SALES).json()
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE uploads SET status = 'processing'"))
        connection.execute(text("UPDATE jobs SET status = 'dead', attempts = max_attempts"))
    again = upload(owner, slug, SALES)
    assert again.status_code == 200
    assert again.json()["id"] == created["id"]
    run_jobs()
    assert owner.get(f"/api/v1/orgs/{slug}/uploads/{created['id']}").json()["status"] == "completed"


def test_an_upload_being_processed_is_not_queued_twice(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    upload(owner, slug, SALES)
    assert upload(owner, slug, SALES).status_code == 200
    assert _jobs(admin_engine, "process_upload") == [{"status": "queued", "attempts": 0}]


def test_an_internal_error_gives_a_reference_and_promises_nothing(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = _start(browser, slug)

    def bug(*args: object, **kwargs: object) -> None:
        raise RuntimeError("a bug")

    monkeypatch.setattr(forecasting, "_compute", bug)
    run_jobs()
    run = _run(browser, slug, run_id)
    assert run["status"] == "failed"
    assert run["error"] == f"Internal error while forecasting (reference {run_id})."
