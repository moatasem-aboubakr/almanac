"""SKU search matches the typed text literally: LIKE wildcards and the escape character have no effect."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from almanac.db.models import ForecastRun, Recommendation, Sku
from tests.api.helpers import create_org, new_browser, signup

pytestmark = pytest.mark.db

CODES = ["A\\B", "AB", "C\\%D", "C\\XD", "50%OFF", "50XOFF", "a_b", "axb"]


def _seed(admin_engine: Engine, org_id: uuid.UUID) -> None:
    with Session(admin_engine) as db:
        skus = [Sku(id=uuid.uuid4(), org_id=org_id, code=code, name=f"Item {code}") for code in CODES]
        run = ForecastRun(id=uuid.uuid4(), org_id=org_id, status="succeeded", config={}, is_active=True)
        db.add_all([*skus, run])
        db.flush()
        db.add_all(
            Recommendation(
                run_id=run.id,
                sku_id=sku.id,
                org_id=org_id,
                order_qty=Decimal(1),
                target_quantile=0.95,
                inventory_position=Decimal(0),
                projected_on_hand_at_arrival=0.0,
                cover_demand_mean=1.0,
                cover_demand_target=1.0,
                stockout_probability=0.5,
                stockout_probability_without_order=0.6,
                stockout_probability_before_arrival=0.1,
                expected_fill_rate=0.9,
                lead_time_weeks=1,
                review_period_weeks=1,
                details={},
            )
            for sku in skus
        )
        db.commit()


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("A\\B", ["A\\B"]),
        ("\\%", ["C\\%D"]),
        ("\\", ["A\\B", "C\\%D", "C\\XD"]),
        ("50%", ["50%OFF"]),
        ("a_b", ["a_b"]),
    ],
)
def test_search_treats_backslash_percent_and_underscore_literally(
    app: FastAPI, admin_engine: Engine, search: str, expected: list[str]
) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    _seed(admin_engine, uuid.UUID(owner.get(f"/api/v1/orgs/{slug}").json()["id"]))

    skus = owner.get(f"/api/v1/orgs/{slug}/skus", params={"search": search}).json()
    assert sorted(item["code"] for item in skus["items"]) == sorted(expected)
    recommendations = owner.get(
        f"/api/v1/orgs/{slug}/recommendations", params={"search": search, "filter": "all"}
    ).json()
    assert sorted(item["sku"] for item in recommendations["items"]) == sorted(expected)
