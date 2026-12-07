"""What a finished run shows: the stock positions it used (not the catalogue's current ones), how old its
data is, the SKUs it could not size, the purchase-list export and who may export, and monitoring bias."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from almanac.db.models import DemandDaily, ForecastRun, ForecastValue, Sku, Upload
from almanac.services import insights
from tests.api.helpers import Browser, last_email, new_browser, run_jobs, signup, token_from
from tests.api.test_runs import START, WEEKS, _org_with_data

pytestmark = pytest.mark.db


def _run(browser: Browser, slug: str, horizon: int = 6) -> dict[str, object]:
    run_id = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": horizon}).json()["id"]
    run_jobs()
    run: dict[str, object] = browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()
    assert run["status"] == "succeeded", run["error"]
    return run


def test_recommendations_show_the_stock_the_run_used(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    run = _run(browser, slug)
    # A stock-only catalogue upload after the run: the run's numbers must still add up.
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE skus SET on_hand = 999, on_order = 7"))

    rows = browser.get(f"/api/v1/orgs/{slug}/recommendations?filter=all").json()["items"]
    assert len(rows) == 12
    for row in rows:
        index = int(row["sku"].removeprefix("SKU-"))
        assert row["on_hand"] == 5 * (index % 3)  # as seeded, when the run read it
        assert row["on_order"] == 0
        assert row["on_hand"] + row["on_order"] == row["inventory_position"]
        assert row["stock_as_of"] == run["finished_at"]
        assert row["details"]["service_level"] == 0.95
    detail = browser.get(f"/api/v1/orgs/{slug}/skus/SKU-001").json()
    assert detail["on_hand"] == 999  # the catalogue itself shows today's stock
    assert detail["recommendation"]["on_hand"] == 5


def test_rows_of_runs_without_a_stock_snapshot_fall_back_to_the_catalogue(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    _run(browser, slug)
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]  # as stored before migration 0005
        connection.execute(text("UPDATE recommendations SET on_hand = NULL, on_order = NULL"))
        connection.execute(text("UPDATE skus SET on_hand = 3"))
    row = browser.get(f"/api/v1/orgs/{slug}/recommendations?filter=all").json()["items"][0]
    assert (row["on_hand"], row["stock_as_of"]) == (3, None)


def test_recommendations_say_how_old_the_forecast_is_and_what_was_skipped(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE skus SET lead_time_weeks = 30 WHERE code = 'SKU-004'"))
    run = _run(browser, slug)
    data_end = START + timedelta(weeks=WEEKS - 1)
    weeks = insights.weeks_since_data_end(data_end)
    assert weeks is not None
    assert weeks > insights.STALE_FORECAST_WEEKS  # the seeded sales end in 2025

    page = browser.get(f"/api/v1/orgs/{slug}/recommendations?filter=all").json()
    assert page["forecast"] == {
        "run_id": run["id"],
        "data_end": str(data_end),
        "weeks_since_data_end": weeks,
        "demo_data": False,
    }
    assert f"{weeks} weeks ago" in page["warning"]
    assert page["skipped"] == [
        {
            "sku": "SKU-004",
            "reason": "lead time plus review period (31 weeks) is longer than the 6-week forecast horizon "
            "(at most 26 weeks, and no longer than the sales history allows)",
        }
    ]
    assert page["total"] == 11
    overview = browser.get(f"/api/v1/orgs/{slug}/overview").json()
    assert overview["active_run"]["weeks_since_data_end"] == weeks
    assert overview["active_run"]["warning"] == page["warning"]
    assert overview["counts"]["skipped"] == 1


def test_recommendations_without_a_run(app: FastAPI) -> None:
    browser = signup(new_browser(app), "empty@example.com")
    slug = browser.post("/api/v1/orgs", json={"name": "Empty Shop"}).json()["slug"]
    page = browser.get(f"/api/v1/orgs/{slug}/recommendations").json()
    assert (page["skipped"], page["forecast"], page["warning"]) == ([], None, None)


def test_weeks_since_data_end_counts_whole_weeks_after_the_last_sunday() -> None:
    monday = date(2024, 1, 1)
    assert insights.weeks_since_data_end(None) is None
    assert insights.weeks_since_data_end(monday, today=date(2024, 1, 7)) == 0
    assert insights.weeks_since_data_end(monday, today=date(2024, 1, 13)) == 0
    assert insights.weeks_since_data_end(monday, today=date(2024, 1, 14)) == 1
    assert insights.weeks_since_data_end(monday, today=date(2024, 3, 3)) == 8
    assert insights.stale_warning(monday, 8) is None
    assert insights.stale_warning(monday, 9) is not None


def test_the_purchase_list_holds_only_skus_to_order_unless_all_are_asked_for(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org_with_data(app, admin_engine)
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE skus SET on_hand = 100000 WHERE code IN ('SKU-000', 'SKU-001')"))
    _run(browser, slug)

    def export(query: str = "") -> list[dict[str, str]]:
        response = browser.post(f"/api/v1/orgs/{slug}/recommendations/export.csv{query}")
        assert response.status_code == 200, response.text
        return list(csv.DictReader(io.StringIO(response.text)))

    purchase_list = export()
    assert len(purchase_list) == 10
    assert all(float(row["order_qty"]) > 0 for row in purchase_list)
    assert {row["sku"] for row in export("?all=true")} >= {"SKU-000", "SKU-001"}
    assert len(export("?all=true")) == 12


def test_viewers_and_read_only_keys_cannot_export(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = _org_with_data(app, admin_engine)
    _run(owner, slug)
    owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": "viewer@example.com", "role": "viewer"})
    run_jobs()
    token = token_from(last_email("viewer@example.com"))
    viewer = signup(new_browser(app), "viewer@example.com")
    assert viewer.post("/api/v1/invitations/accept", json={"token": token}).status_code == 200
    secret = owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": "bi", "scope": "read"}).json()[
        "secret"
    ]
    machine = new_browser(app).client
    headers = {"Authorization": f"Bearer {secret}"}

    for kind in ("recommendations", "forecasts"):
        url = f"/api/v1/orgs/{slug}/{kind}/export.csv"
        assert viewer.post(url).status_code == 403, kind
        assert machine.post(url, headers=headers).status_code == 403, kind
        assert owner.post(url).status_code == 200, kind
    # They can still read the same data as JSON.
    assert viewer.get(f"/api/v1/orgs/{slug}/recommendations").status_code == 200
    assert machine.get(f"/api/v1/orgs/{slug}/recommendations", headers=headers).status_code == 200


def test_monitoring_bias_is_relative_to_the_forecast(app: FastAPI, admin_engine: Engine) -> None:
    browser = signup(new_browser(app), "owner@example.com")
    slug = browser.post("/api/v1/orgs", json={"name": "Corner Shop"}).json()["slug"]
    org_id = uuid.UUID(browser.get(f"/api/v1/orgs/{slug}").json()["id"])
    origin = date(2024, 3, 25)  # the Monday of the run's last week of data
    weeks = [origin + timedelta(weeks=k) for k in (1, 2)]
    with Session(admin_engine) as db:
        sku = Sku(id=uuid.uuid4(), org_id=org_id, code="A")
        run = ForecastRun(
            id=uuid.uuid4(),
            org_id=org_id,
            status="succeeded",
            config={"quantiles": [0.05, 0.1, 0.5, 0.9, 0.95]},
            is_active=True,
            data_end=origin,
        )
        db.add_all([sku, run])
        db.flush()
        db.add(
            Upload(
                org_id=org_id,
                kind="sales",
                filename="s.csv",
                content_sha256=b"\0" * 32,
                size_bytes=1,
                storage_key="x",
                status="completed",
                date_from=date(2024, 1, 1),
                date_to=weeks[-1] + timedelta(days=6),
            )
        )
        db.add_all(
            ForecastValue(
                run_id=run.id,
                sku_id=sku.id,
                step=step,
                org_id=org_id,
                period=week,
                mean=100.0,
                quantiles=[50.0, 60.0, 100.0, 140.0, 150.0],
            )
            for step, week in enumerate(weeks, start=1)
        )
        db.add_all(
            DemandDaily(org_id=org_id, sku_id=sku.id, day=week, quantity=Decimal(150)) for week in weeks
        )
        db.commit()

    accuracy = browser.get(f"/api/v1/orgs/{slug}/monitoring").json()["accuracy"]
    assert accuracy["bias"] == pytest.approx(0.5)  # sold 300 against a forecast of 200: 50% above
