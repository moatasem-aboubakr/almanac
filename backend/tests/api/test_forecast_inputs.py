"""The forecast's inputs: the weeks it is fitted on (up to the last complete week the uploads cover, gaps
between uploads), the horizon, and the stock positions orders are sized from."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pandas as pd
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text

from almanac.db.session import DbContext, session_scope
from almanac.engine.calendar import complete_weeks, coverage_gaps
from almanac.engine.types import PERIOD, SERIES, TARGET
from almanac.services import forecasting
from tests.api.helpers import Browser, create_org, new_browser, run_jobs, signup

pytestmark = pytest.mark.db


def _org(app: FastAPI) -> tuple[Browser, str]:
    browser = signup(new_browser(app), "planner@example.com")
    return browser, create_org(browser, "Corner Shop")


def _org_id(admin_engine: Engine, slug: str) -> uuid.UUID:
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        return uuid.UUID(
            str(
                connection.execute(
                    text("SELECT id FROM organizations WHERE slug = :s"), {"s": slug}
                ).scalar_one()
            )
        )


def _seed(
    admin_engine: Engine,
    slug: str,
    *,
    uploads: list[tuple[date, date]],
    skus: dict[str, dict[str, Any]],
    demand: list[tuple[str, date, float]],
) -> uuid.UUID:
    """Completed sales uploads with the given ranges, a catalogue and daily demand, as ingestion stores them."""
    org_id = _org_id(admin_engine, slug)
    ids = {code: uuid.uuid4() for code in skus}
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        for start, end in uploads:
            connection.execute(
                text(
                    "INSERT INTO uploads (id, org_id, kind, filename, content_sha256, size_bytes, storage_key,"
                    " status, date_from, date_to) VALUES (:id, :org, 'sales', 's.csv', :sha, 1, 'x', 'completed',"
                    " :f, :t)"
                ),
                {"id": uuid.uuid4(), "org": org_id, "sha": uuid.uuid4().bytes * 2, "f": start, "t": end},
            )
        for code, values in skus.items():
            row = {
                "lead_time_weeks": None,
                "review_period_weeks": None,
                "on_hand": 0,
                "on_order": 0,
                **values,
            }
            connection.execute(
                text(
                    "INSERT INTO skus (id, org_id, code, lead_time_weeks, review_period_weeks, on_hand, on_order,"
                    " moq, pack_size, is_active) VALUES (:id, :org, :code, :lead_time_weeks, :review_period_weeks,"
                    " :on_hand, :on_order, 0, 1, true)"
                ),
                {"id": ids[code], "org": org_id, "code": code, **row},
            )
        if demand:
            connection.execute(
                text(
                    "INSERT INTO demand_daily (org_id, sku_id, day, quantity, stockout)"
                    " VALUES (:org, :sku, :day, :q, false)"
                ),
                [{"org": org_id, "sku": ids[code], "day": day, "q": q} for code, day, q in demand],
            )
    return org_id


def _load(org_id: uuid.UUID) -> forecasting.LoadedData:
    with session_scope(DbContext(org_id=org_id)) as db:
        return forecasting.load_data(db, org_id)


def _weekly(code: str, first: date, weeks: int, quantity: float = 3.0) -> list[tuple[str, date, float]]:
    """One sale every Wednesday for ``weeks`` weeks from the week of ``first`` (a Monday)."""
    return [(code, first + timedelta(weeks=k, days=2), quantity) for k in range(weeks)]


# --- the weeks the forecast is fitted on ----------------------------------------------------------


def test_the_panel_ends_at_the_last_week_the_uploads_cover_even_without_sales(
    app: FastAPI, admin_engine: Engine
) -> None:
    _, slug = _org(app)
    org_id = _seed(
        admin_engine,
        slug,
        uploads=[(date(2025, 1, 6), date(2025, 3, 30))],  # Monday to Sunday, 12 complete weeks
        skus={"A": {}},
        demand=[("A", date(2025, 1, 6), 5), ("A", date(2025, 1, 20), 5), ("A", date(2025, 2, 3), 5)],
    )
    data = _load(org_id)
    assert data.panel[PERIOD].max() == pd.Timestamp("2025-03-24")
    assert len(data.panel) == 12
    trailing = data.panel.loc[data.panel[PERIOD] > pd.Timestamp("2025-02-03"), TARGET]
    assert len(trailing) == 7
    assert (trailing == 0).all()


def test_a_long_gap_between_uploads_blocks_the_forecast(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org(app)
    org_id = _seed(
        admin_engine,
        slug,
        uploads=[(date(2024, 1, 1), date(2024, 3, 31)), (date(2024, 7, 1), date(2024, 9, 29))],
        skus={"A": {}},
        demand=_weekly("A", date(2024, 1, 1), 13) + _weekly("A", date(2024, 7, 1), 13),
    )
    response = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 4})
    assert response.status_code == 422
    assert "No sales upload covers 2024-04-01 to 2024-06-30" in response.json()["error"]["message"]
    with pytest.raises(forecasting.CoverageGaps) as raised:
        _load(org_id)
    assert raised.value.gaps == [(date(2024, 4, 1), date(2024, 6, 30))]


def test_a_gap_that_appears_after_the_run_was_queued_fails_it_with_the_gap_in_its_report(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org(app)
    _seed(
        admin_engine,
        slug,
        uploads=[(date(2024, 1, 1), date(2024, 3, 31))],
        skus={"A": {}},
        demand=_weekly("A", date(2024, 1, 1), 13),
    )
    run_id = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 4}).json()["id"]
    _seed(admin_engine, slug, uploads=[(date(2024, 7, 1), date(2024, 9, 29))], skus={}, demand=[])
    run_jobs()
    run = browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()
    assert run["status"] == "failed"
    assert "2024-04-01 to 2024-06-30" in run["error"]
    assert run["report"]["data"]["coverage_gaps"] == [{"from": "2024-04-01", "to": "2024-06-30"}]


def test_a_short_gap_is_counted_as_days_without_sales_and_recorded(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org(app)
    _seed(
        admin_engine,
        slug,
        # The first file ends on a Saturday (a shop closed on Sundays), the second starts on Monday.
        uploads=[(date(2024, 1, 1), date(2024, 3, 30)), (date(2024, 4, 1), date(2024, 6, 30))],
        skus={"A": {"lead_time_weeks": 1, "review_period_weeks": 1}},
        demand=_weekly("A", date(2024, 1, 1), 26),
    )
    run_id = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 4}).json()["id"]
    run_jobs()
    run = browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()
    assert run["status"] == "succeeded", run["error"]
    assert run["report"]["data"]["coverage_gaps"] == [{"from": "2024-03-31", "to": "2024-03-31"}]


def test_coverage_helpers() -> None:
    assert coverage_gaps([]) == []
    assert coverage_gaps([(date(2024, 1, 1), date(2024, 1, 31)), (date(2024, 2, 1), date(2024, 2, 29))]) == []
    assert coverage_gaps(
        [
            (date(2024, 3, 1), date(2024, 3, 31)),
            (date(2024, 1, 1), date(2024, 2, 10)),
            (date(2024, 1, 5), date(2024, 1, 9)),
        ]
    ) == [(date(2024, 2, 11), date(2024, 2, 29))]
    assert complete_weeks(pd.Timestamp("2024-01-03"), pd.Timestamp("2024-02-03")) == (
        pd.Timestamp("2024-01-08"),
        pd.Timestamp("2024-01-22"),
    )


# --- the horizon ----------------------------------------------------------------------------------


def test_a_sku_with_a_long_lead_time_is_skipped_instead_of_raising_everyones_horizon(
    app: FastAPI, admin_engine: Engine
) -> None:
    browser, slug = _org(app)
    first = date(2024, 1, 1)
    _seed(
        admin_engine,
        slug,
        uploads=[(first, first + timedelta(weeks=20, days=-1))],  # 20 complete weeks
        skus={
            "OVERSEAS": {"lead_time_weeks": 52, "review_period_weeks": 1},  # more than any horizon
            "SLOW": {"lead_time_weeks": 24, "review_period_weeks": 4},  # more than the history allows
            "LOCAL": {"lead_time_weeks": 10, "review_period_weeks": 1},  # raises the horizon to 11
            "NEAR": {"lead_time_weeks": 1, "review_period_weeks": 1},
        },
        demand=[row for code in ("OVERSEAS", "SLOW", "LOCAL", "NEAR") for row in _weekly(code, first, 20)],
    )
    run_id = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 8}).json()["id"]
    run_jobs()
    run = browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()
    assert run["status"] == "succeeded", run["error"]
    assert run["config"]["horizon"] == 11
    assert run["report"]["recommendations"]["computed"] == 2
    skipped = browser.get(f"/api/v1/orgs/{slug}/recommendations?filter=all").json()["skipped"]
    assert [s["sku"] for s in skipped] == ["OVERSEAS", "SLOW"]
    assert "(53 weeks) is longer than the 11-week forecast horizon" in skipped[0]["reason"]


def test_a_horizon_longer_than_the_history_is_refused_up_front(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org(app)
    first = date(2024, 1, 1)
    _seed(
        admin_engine,
        slug,
        uploads=[(first, first + timedelta(weeks=12, days=-1))],
        skus={"A": {}},
        demand=_weekly("A", first, 12),
    )
    response = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 12})
    assert response.status_code == 422
    assert response.json()["error"]["message"].startswith("The sales history covers 12 complete weeks")
    assert browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 11}).status_code == 201


# --- stock positions ------------------------------------------------------------------------------

FIRST_WEEK = date(2024, 6, 3)  # a Monday


@pytest.mark.parametrize(
    ("eta", "lead_time", "week"),
    [
        (None, 0, 1),  # no date: with an order placed now, at the start of week lead_time + 1
        (None, 3, 4),
        (date(2024, 5, 20), 3, 1),  # overdue
        (FIRST_WEEK, 3, 1),
        (FIRST_WEEK + timedelta(days=1), 3, 2),  # during week 1: counted from the start of week 2
        (FIRST_WEEK + timedelta(days=7), 3, 2),
        (FIRST_WEEK + timedelta(weeks=40), 3, 41),  # past any horizon: not moved into it
    ],
)
def test_arrival_week_of_stock_on_order(eta: date | None, lead_time: int, week: int) -> None:
    assert forecasting._arrival_week(eta, FIRST_WEEK, lead_time) == week


def test_build_positions_uses_the_recorded_defaults_and_skips_what_does_not_fit() -> None:
    panel = pd.DataFrame(
        {
            SERIES: ["a"] * 4 + ["b"] * 4 + ["c"] * 4,
            PERIOD: list(pd.date_range("2024-05-06", periods=4, freq="7D")) * 3,
            TARGET: [1.0] * 12,
        }
    )
    skus = pd.DataFrame(
        {
            "id": ["a", "b", "c"],
            "code": ["A", "B", "C"],
            "unit_cost": [2.0, None, None],
            "lead_time_weeks": pd.array([None, 5, 1], dtype="Float64"),
            "review_period_weeks": pd.array([None, None, 1], dtype="Float64"),
            "service_level": [None, None, 0.9],
            "on_hand": [4.0, 0.0, 1.0],
            "on_order": [10.0, 0.0, 7.0],
            "on_order_eta": [None, None, date(2025, 1, 6)],
            "moq": [0.0, 0.0, 5.0],
            "pack_size": [1.0, 1.0, 5.0],
        }
    )
    data = forecasting.LoadedData(panel, skus, date(2024, 5, 6), date(2024, 6, 2), 0)
    config = {
        "lead_time_weeks_default": 3,
        "review_period_weeks_default": 2,
        "service_level": 0.95,
        "lost_sales": True,
    }
    positions, skipped = forecasting.build_positions(data, config, pd.Index(["a", "b", "c"]), horizon=6)
    assert list(skipped) == ["b"]  # 5 + 2 weeks
    a, c = positions
    assert (a.lead_time, a.review_period, a.service_level, a.on_hand) == (3, 2, 0.95, 4.0)
    assert a.on_order == ((4, 10.0),)  # no expected date: week lead_time + 1
    assert (c.lead_time, c.review_period, c.service_level, c.moq, c.pack_size) == (1, 1, 0.9, 5.0, 5.0)
    assert c.on_order == ((32, 7.0),)  # far past the horizon, kept where it is


def test_planning_defaults_are_recorded_as_used(app: FastAPI, admin_engine: Engine) -> None:
    browser, slug = _org(app)
    first = date(2024, 1, 1)
    _seed(
        admin_engine,
        slug,
        uploads=[(first, first + timedelta(weeks=30, days=-1))],
        skus={"A": {"lead_time_weeks": 2}},
        demand=_weekly("A", first, 30),
    )
    run_id = browser.post(f"/api/v1/orgs/{slug}/runs", json={"horizon_weeks": 8}).json()["id"]
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]  # changed while the run is queued
        connection.execute(text("UPDATE organizations SET default_review_period_weeks = 3"))
    run_jobs()
    run = browser.get(f"/api/v1/orgs/{slug}/runs/{run_id}").json()
    assert run["status"] == "succeeded", run["error"]
    assert run["config"]["review_period_weeks_default"] == 3
    row = browser.get(f"/api/v1/orgs/{slug}/recommendations?filter=all").json()["items"][0]
    assert row["review_period_weeks"] == 3
