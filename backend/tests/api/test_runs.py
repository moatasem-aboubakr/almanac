"""Forecast runs end to end: start through the API, execute in the worker, read the results."""

from __future__ import annotations

import csv
import io
import threading
import uuid
from datetime import date, timedelta

import numpy as np
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text

from almanac.db.models import User
from almanac.db.session import DbContext, get_sessionmaker, set_context
from almanac.services import access, forecasting, runs
from tests.api.helpers import Browser, create_org, new_browser, run_jobs, signup

pytestmark = pytest.mark.db

START = date(2024, 1, 1)  # a Monday
WEEKS = 80


def seed_demand(admin_engine: Engine, slug: str, n_skus: int = 12, seed: int = 0) -> None:
    """Insert a catalogue, daily demand and a completed sales upload covering it, as the ingestion job would."""
    rng = np.random.default_rng(seed)
    end = START + timedelta(weeks=WEEKS) - timedelta(days=1)
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        org_id = connection.execute(
            text("SELECT id FROM organizations WHERE slug = :s"), {"s": slug}
        ).scalar_one()
        upload_id = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO uploads (id, org_id, kind, filename, content_sha256, size_bytes, storage_key, status,"
                " date_from, date_to) VALUES (:id, :org, 'sales', 'seed.csv', :sha, 1, 'x', 'completed', :f, :t)"
            ),
            {"id": upload_id, "org": org_id, "sha": rng.bytes(32), "f": START, "t": end},
        )
        for i in range(n_skus):
            sku_id = uuid.uuid4()
            connection.execute(
                text(
                    "INSERT INTO skus (id, org_id, code, name, unit_cost, lead_time_weeks, on_hand, on_order, moq,"
                    " pack_size, is_active) VALUES (:id, :org, :code, :name, 4.5, 2, :on_hand, 0, 0, 1, true)"
                ),
                {
                    "id": sku_id,
                    "org": org_id,
                    "code": f"SKU-{i:03d}",
                    "name": f"Item {i}",
                    "on_hand": 5 * (i % 3),
                },
            )
            rate = 0.3 + 3 * (i / n_skus)  # from intermittent to smooth
            days = [START + timedelta(days=d) for d in range(WEEKS * 7) if rng.random() < 0.5]
            quantities = rng.poisson(rate, size=len(days))
            rows = [
                {"org": org_id, "sku": sku_id, "day": day, "q": int(q), "u": upload_id}
                for day, q in zip(days, quantities, strict=True)
                if q > 0
            ]
            connection.execute(
                text(
                    "INSERT INTO demand_daily (org_id, sku_id, day, quantity, stockout, upload_id)"
                    " VALUES (:org, :sku, :day, :q, false, :u)"
                ),
                rows,
            )


def _org_with_data(
    app: FastAPI, admin_engine: Engine, email: str = "planner@example.com"
) -> tuple[Browser, str]:
    browser = signup(new_browser(app), email)
    slug = create_org(browser, "Corner Shop")
    seed_demand(admin_engine, slug)
    return browser, slug


def test_run_requires_sales_history(app: FastAPI) -> None:
    browser = signup(new_browser(app), "empty@example.com")
    slug = create_org(browser, "Empty Shop")
    response = browser.post(f"/api/v1/orgs/{slug}/runs", json={})
    assert response.status_code == 422
    assert "Upload sales history" in response.json()["error"]["message"]


def test_run_end_to_end_produces_forecasts_and_recommendations(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    started = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 8})
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    assert started.json()["status"] == "queued"
    assert browser.post(f"/api/v1/orgs/{slug}/runs", json={}).status_code == 409

    assert run_jobs() >= 1
    run = browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()
    assert run["status"] == "succeeded", run["error"]
    assert run["is_active"] is True
    assert run["n_series"] == 12
    assert run["data_end"] == str(START + timedelta(weeks=WEEKS - 1))
    report = run["report"]
    assert report["data"]["series"] == 12
    assert len(report["data"]["snapshot_sha256"]) == 64
    assert run["summary"]["rmsse"] is not None

    detail = browser.get(f"/api/v1/orgs/{slug}/skus/SKU-011").json()
    points = detail["forecast"]["points"]
    assert len(points) == 8
    levels = detail["forecast"]["quantile_levels"]
    for point in points:
        q = point["quantiles"]
        assert len(q) == len(levels)
        assert q == sorted(q)
        assert min(q) >= 0
    assert detail["model"]["demand_class"] in {"smooth", "erratic", "intermittent", "lumpy", "short"}
    assert detail["recommendation"]["order_qty"] >= 0
    assert detail["history"][-1]["period"] <= run["data_end"]

    recs = browser.get(f"/api/v1/orgs/{slug}/recommendations?filter=all").json()
    assert recs["total"] == 12
    assert recs["run_id"] == run_id
    assert recs["forecast"]["run_id"] == run_id
    assert recs["forecast"]["data_end"] == run["data_end"]
    assert isinstance(recs["forecast"]["weeks_since_data_end"], int)
    assert recs["skipped"] == []
    urgency = [r["stockout_probability_without_order"] for r in recs["items"]]
    assert urgency == sorted(urgency, reverse=True)
    for row in recs["items"]:
        assert row["stockout_probability"] <= row["stockout_probability_without_order"]

    overview = browser.get(f"/api/v1/orgs/{slug}/overview").json()
    assert overview["has_data"] is True
    assert overview["active_run"]["id"] == run_id
    assert len(overview["forecast"]) == 8

    skus = browser.get(f"/api/v1/orgs/{slug}/skus?sort=demand").json()
    assert skus["total"] == 12
    assert skus["items"][0]["weekly_mean_13w"] >= skus["items"][-1]["weekly_mean_13w"]


def test_exports_are_csv_and_require_write_permission(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 6})
    run_jobs()
    # Exports are audited, so they are CSRF-protected POSTs: a link or a forged form does nothing.
    for kind in ("recommendations", "forecasts"):
        assert browser.get(f"/api/v1/orgs/{slug}/{kind}/export.csv").status_code == 405
        forged = browser.client.post(f"/api/v1/orgs/{slug}/{kind}/export.csv")
        assert forged.status_code == 403, kind
    with admin_engine.connect() as connection:
        audited = connection.execute(
            text("SELECT count(*) FROM audit_events WHERE action LIKE 'export.%'")
        ).scalar_one()
    assert audited == 0
    response = browser.post(f"/api/v1/orgs/{slug}/recommendations/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 12
    assert {"sku", "order_qty", "stockout_probability"} <= set(rows[0])
    forecasts = list(csv.reader(io.StringIO(browser.post(f"/api/v1/orgs/{slug}/forecasts/export.csv").text)))
    assert forecasts[0][:4] == ["sku", "week", "step", "mean"]
    assert len(forecasts) == 1 + 12 * 6


def test_activation_and_rollback_between_runs(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    first = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 6}).json()["id"]
    run_jobs()
    second = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 10}).json()["id"]
    run_jobs()
    assert browser.get(f"/api/v1/orgs/{slug}/runs/{second}").json()["is_active"] is True
    assert browser.post(f"/api/v1/orgs/{slug}/runs/{first}/activate").status_code == 200
    listed = browser.get(f"/api/v1/orgs/{slug}/runs").json()["items"]
    assert [r["is_active"] for r in listed] == [False, True]
    assert len(browser.get(f"/api/v1/orgs/{slug}/skus/SKU-000").json()["forecast"]["points"]) == 6


def test_cancel_queued_run(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = browser.post(f"/api/v1/orgs/{slug}/runs", json={}).json()["id"]
    cancelled = browser.post(f"/api/v1/orgs/{slug}/runs/{run_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    run_jobs()
    assert browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()["status"] == "cancelled"
    assert browser.post(f"/api/v1/orgs/{slug}/runs/{run_id}/cancel").status_code == 409


def test_results_are_isolated_between_tenants(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = _org_with_data(app, admin_engine)
    run_id = owner.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 6}).json()["id"]
    run_jobs()
    other = signup(new_browser(app), "other@example.com")
    other_slug = create_org(other, "Other Shop")
    assert other.get(f"/api/v1/orgs/{slug}/runs/{run_id}").status_code == 404
    assert other.get(f"/api/v1/orgs/{other_slug}/runs/{run_id}").status_code == 404
    assert other.get(f"/api/v1/orgs/{other_slug}/recommendations?run={run_id}").status_code == 404
    assert other.get(f"/api/v1/orgs/{other_slug}/skus/SKU-000").status_code == 404


def test_free_plan_limits_runs_per_month(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        org_id = connection.execute(
            text("SELECT id FROM organizations WHERE slug = :s"), {"s": slug}
        ).scalar_one()
        for _ in range(10):
            connection.execute(
                text(
                    "INSERT INTO forecast_runs (id, org_id, status, progress, config, is_active, cancel_requested)"
                    " VALUES (:id, :org, 'failed', 0, '{}', false, false)"
                ),
                {"id": uuid.uuid4(), "org": org_id},
            )
    response = browser.post(f"/api/v1/orgs/{slug}/runs", json={})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "plan_limit"


def test_order_value_of_the_largest_accepted_catalogue_values_is_stored(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    with admin_engine.begin() as connection:  # the largest unit cost and pack size the catalogue can hold
        connection.execute(
            text(
                "UPDATE skus SET pack_size = 9999999999.999, unit_cost = 9999999999.9999"
                " WHERE code IN ('SKU-006', 'SKU-009')"
            )
        )
    started = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 8})
    assert started.status_code == 201, started.text
    run_jobs()
    run = browser.get(f"/api/v1/orgs/{slug}/runs/{started.json()['id']}").json()
    assert run["status"] == "succeeded", run["error"]
    with admin_engine.connect() as connection:
        values = (
            connection.execute(
                text(
                    "SELECT r.order_value FROM recommendations r JOIN skus s ON s.id = r.sku_id"
                    " WHERE s.code IN ('SKU-006', 'SKU-009') AND r.order_qty > 0"
                )
            )
            .scalars()
            .all()
        )
    assert values
    assert all(value > 10**19 for value in values)


def test_cancel_that_lands_while_the_worker_claims_the_run_is_not_lost(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run_id = uuid.UUID(browser.post(f"/api/v1/orgs/{slug}/runs", json={}).json()["id"])
    user_id = uuid.UUID(browser.get("/api/v1/auth/session").json()["user"]["id"])
    db = get_sessionmaker()()
    set_context(db, DbContext(user_id=user_id))
    user = db.get(User, user_id)
    org_access = access.resolve(db, slug, user=user, api_key=None, ip_address=None)
    started: dict[str, object] = {}
    try:
        runs.cancel(db, org_access, run_id)  # cancelled, not yet committed
        db.flush()
        worker = threading.Thread(
            target=lambda: started.update(config=forecasting._start(run_id, org_access.org.id))
        )
        worker.start()  # the worker claims the run meanwhile
        worker.join(timeout=1.0)
        db.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        db.close()
    assert started["config"] is None
    run = browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()
    assert run["status"] == "cancelled"
    # So a new run can start, and the cancelled one never runs next to it.
    assert browser.post(f"/api/v1/orgs/{slug}/runs", json={}).status_code == 201
