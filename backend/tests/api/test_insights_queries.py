"""Read-model queries: weekly buckets are Monday-based whatever the session time zone, and the overview does
no work it does not show (no count of all recommendations for its top five)."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session

from almanac.db.models import DemandDaily, ForecastRun, Recommendation, Sku, Upload
from almanac.db.session import DbContext, get_engine, get_sessionmaker, set_context
from almanac.services import insights
from tests.api.helpers import Browser, create_org, new_browser, signup

pytestmark = pytest.mark.db

END = date(2024, 3, 31)  # a Sunday: the last week is complete
DAYS = 70


def _quantity(index: int, day: date) -> Decimal:
    return Decimal(1 + (day.toordinal() * (index + 3)) % 7)


def _seed(admin_engine: Engine, org_id: uuid.UUID) -> list[uuid.UUID]:
    with Session(admin_engine) as db:
        skus = [Sku(id=uuid.uuid4(), org_id=org_id, code=f"SKU-{i}", name=f"Item {i}") for i in range(6)]
        run = ForecastRun(
            id=uuid.uuid4(),
            org_id=org_id,
            status="succeeded",
            config={"quantiles": [0.05, 0.1, 0.5, 0.9, 0.95]},
            is_active=True,
            data_end=END - timedelta(days=6),
        )
        upload = Upload(
            org_id=org_id,
            kind="sales",
            filename="sales.csv",
            content_sha256=b"\0" * 32,
            size_bytes=1,
            storage_key="x",
            status="completed",
            date_from=END - timedelta(days=DAYS - 1),
            date_to=END,
        )
        db.add_all([*skus, run, upload])
        db.flush()
        db.add_all(
            DemandDaily(org_id=org_id, sku_id=sku.id, day=day, quantity=_quantity(i, day))
            for i, sku in enumerate(skus)
            for day in (END - timedelta(days=k) for k in range(DAYS))
        )
        db.add_all(
            Recommendation(
                run_id=run.id,
                sku_id=sku.id,
                org_id=org_id,
                order_qty=Decimal(i % 3),  # two of every three SKUs need an order
                target_quantile=0.95,
                inventory_position=Decimal(0),
                projected_on_hand_at_arrival=0.0,
                cover_demand_mean=1.0,
                cover_demand_target=1.0,
                stockout_probability=0.05,
                stockout_probability_without_order=i / 10,
                stockout_probability_before_arrival=0.1,
                expected_fill_rate=0.9,
                lead_time_weeks=1,
                review_period_weeks=1,
                details={},
            )
            for i, sku in enumerate(skus)
        )
        db.commit()
        return [sku.id for sku in skus]


@dataclass
class Seeded:
    owner: Browser
    slug: str
    org_id: uuid.UUID
    sku_ids: list[uuid.UUID]


@pytest.fixture
def seeded(app: FastAPI, admin_engine: Engine) -> Seeded:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    org_id = uuid.UUID(owner.get(f"/api/v1/orgs/{slug}").json()["id"])
    return Seeded(owner, slug, org_id, _seed(admin_engine, org_id))


@pytest.fixture
def statements() -> Iterator[list[str]]:
    captured: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        captured.append(" ".join(statement.split()))

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", record)
    yield captured
    event.remove(engine, "before_cursor_execute", record)


@pytest.mark.parametrize("zone", ["UTC", "Pacific/Kiritimati", "Pacific/Pago_Pago", "America/Sao_Paulo"])
def test_weekly_demand_buckets_by_monday_in_any_session_time_zone(seeded: Seeded, zone: str) -> None:
    org_id, sku_ids = seeded.org_id, seeded.sku_ids
    expected_all: dict[date, float] = defaultdict(float)
    expected_one: dict[date, float] = defaultdict(float)
    for i, _sku in enumerate(sku_ids):
        for k in range(DAYS):
            day = END - timedelta(days=k)
            monday = day - timedelta(days=day.weekday())
            expected_all[monday] += float(_quantity(i, day))
            if i == 2:
                expected_one[monday] += float(_quantity(i, day))

    db = get_sessionmaker()()
    set_context(db, DbContext(org_id=org_id))
    try:
        db.execute(text("SELECT set_config('TimeZone', :zone, true)"), {"zone": zone})
        since = END - timedelta(days=DAYS - 1)
        all_skus = insights._weekly_demand(db, org_id, None, since)
        one_sku = insights._weekly_demand(db, org_id, sku_ids[2], since)
    finally:
        db.rollback()
        db.close()

    assert all(row["period"].weekday() == 0 for row in all_skus)
    assert {row["period"]: row["y"] for row in all_skus} == pytest.approx(dict(expected_all))
    assert {row["period"]: row["y"] for row in one_sku} == pytest.approx(dict(expected_one))


def test_overview_top_recommendations_skip_the_count(seeded: Seeded, statements: list[str]) -> None:
    owner, slug = seeded.owner, seeded.slug
    statements.clear()
    overview = owner.get(f"/api/v1/orgs/{slug}/overview").json()
    overview_sql = list(statements)
    listed = owner.get(
        f"/api/v1/orgs/{slug}/recommendations", params={"filter": "reorder", "page_size": 5}
    ).json()

    assert [r["sku"] for r in overview["top_recommendations"]] == [r["sku"] for r in listed["items"]]
    assert overview["top_recommendations"] == listed["items"]
    assert overview["counts"]["reorder_now"] == listed["total"] == 4
    assert [r["sku"] for r in listed["items"]] == ["SKU-5", "SKU-4", "SKU-2", "SKU-1"]
    # The headline counts are one aggregate; the top five need no count of every matching row.
    paged_counts = [s for s in overview_sql if "count(*) AS count_1 FROM (SELECT recommendations." in s]
    assert paged_counts == []
    assert sum(1 for s in overview_sql if "FROM forecast_runs" in s) == 1
    assert overview["history"], "complete weeks of history are shown"
    assert all(date.fromisoformat(h["period"]).weekday() == 0 for h in overview["history"])
