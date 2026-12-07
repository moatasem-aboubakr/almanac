"""SKU codes are matched without regard to letter case across uploads, and a sales upload says what it
replaced: the stored demand of every SKU in its date range."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine

from tests.api.test_uploads import daily_file, owner_with_org, processed, skus, stored_demand, upload

pytestmark = pytest.mark.db


def test_a_code_spelled_in_another_case_in_a_later_upload_is_the_same_sku(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner, slug = owner_with_org(app)
    first = upload(owner, slug, daily_file([("2024-01-01", "abc-1", 2), ("2024-01-02", "abc-1", 3)])).json()
    assert processed(owner, slug, first["id"])["status"] == "completed"
    second = upload(owner, slug, daily_file([("2024-01-08", "ABC-1", 4), ("2024-01-09", "Abc-1", 1)])).json()
    result = processed(owner, slug, second["id"])
    assert result["status"] == "completed"
    assert result["report"]["skus"] >= 1
    assert list(skus(admin_engine, slug)) == ["abc-1"]  # the stored spelling is kept
    assert stored_demand(admin_engine, slug) == {
        ("abc-1", "2024-01-01"): 2.0,
        ("abc-1", "2024-01-02"): 3.0,
        ("abc-1", "2024-01-08"): 4.0,
        ("abc-1", "2024-01-09"): 1.0,
    }


def test_case_variants_of_a_new_code_in_one_totals_file_are_added_up(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner, slug = owner_with_org(app)
    created = upload(
        owner,
        slug,
        daily_file([("2024-01-01", "q-1", 2), ("2024-01-01", "Q-1", 3), ("2024-01-02", "q-1", 1)]),
    ).json()
    assert processed(owner, slug, created["id"])["status"] == "completed"
    assert list(skus(admin_engine, slug)) == ["q-1"]  # the spelling on most rows
    assert stored_demand(admin_engine, slug) == {("q-1", "2024-01-01"): 5.0, ("q-1", "2024-01-02"): 1.0}


def test_a_catalogue_row_in_another_case_updates_the_stored_sku(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    sales = upload(owner, slug, daily_file([("2024-01-01", "abc-1", 2)])).json()
    processed(owner, slug, sales["id"])
    catalog = upload(owner, slug, b"sku,on_hand\nABC-1,12\n", kind="catalog").json()
    result = processed(owner, slug, catalog["id"])
    assert result["status"] == "completed"
    assert (result["report"]["skus_created"], result["report"]["skus_updated"]) == (0, 1)
    stored = skus(admin_engine, slug)
    assert list(stored) == ["abc-1"]
    assert float(stored["abc-1"]["on_hand"]) == 12


def test_a_catalogue_listing_one_sku_twice_in_different_case_fails(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner, slug = owner_with_org(app)
    catalog = upload(owner, slug, b"sku,on_hand\nnew-1,1\nNEW-1,2\n", kind="catalog").json()
    result = processed(owner, slug, catalog["id"])
    assert result["status"] == "failed"
    assert "different letter case" in result["error"]
    assert skus(admin_engine, slug) == {}


def test_a_sales_upload_reports_the_demand_it_replaced_for_skus_not_in_it(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner, slug = owner_with_org(app)
    january = daily_file([(f"2024-01-{d:02d}", sku, 1) for d in range(1, 32) for sku in ("X", "Y")])
    first = processed(owner, slug, upload(owner, slug, january).json()["id"])
    assert first["report"]["replaced"] == {"rows_removed": 0, "skus_not_in_file": 0}

    correction = daily_file([("2024-01-20", "X", 7), ("2024-01-31", "X", 2)])
    second = processed(owner, slug, upload(owner, slug, correction).json()["id"])
    assert second["status"] == "completed"
    assert second["report"]["replaced"] == {"rows_removed": 24, "skus_not_in_file": 1}
    notes = [issue for issue in second["report"]["issues"] if issue["code"] == "replaced_other_skus"]
    assert len(notes) == 1
    assert notes[0]["severity"] == "info"
    assert "every SKU from 2024-01-20 to 2024-01-31" in notes[0]["message"]
    assert ("Y", "2024-01-25") not in stored_demand(admin_engine, slug)
