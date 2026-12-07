"""Demo data is historical by design: it must not be flagged as an out-of-date forecast."""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text

from almanac.db.session import DbContext, session_scope
from almanac.services import demo, insights
from tests.api.helpers import create_org, new_browser, signup

pytestmark = pytest.mark.db


def _add_sales_upload(admin_engine: Engine, org_id: uuid.UUID, sha: bytes) -> None:
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(
            text(
                "INSERT INTO uploads (id, org_id, kind, filename, content_sha256, size_bytes, storage_key, status,"
                " date_from, date_to) VALUES (:id, :org, 'sales', 's.csv', :sha, 1, 'x', 'completed', :f, :t)"
            ),
            {"id": uuid.uuid4(), "org": org_id, "sha": sha, "f": date(2010, 1, 4), "t": date(2011, 12, 4)},
        )


def test_only_the_bundled_demo_sales_count_as_demo_data(app: FastAPI, admin_engine: Engine) -> None:
    owner = signup(new_browser(app), "demo@example.com")
    slug = create_org(owner, "Demo Shop")
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        org_id = connection.execute(
            text("SELECT id FROM organizations WHERE slug = :s"), {"s": slug}
        ).scalar_one()

    def check() -> bool:
        with session_scope(DbContext(org_id=org_id)) as db:
            return insights.uses_demo_data(db, org_id)

    assert check() is False
    _add_sales_upload(admin_engine, org_id, demo.sales_sha256())
    assert check() is True
    _add_sales_upload(admin_engine, org_id, b"\x01" * 32)
    assert check() is False


def test_demo_sales_hash_matches_the_uploaded_content() -> None:
    import gzip
    import hashlib

    with gzip.open(demo.SALES_FILE, "rb") as sales:
        assert demo.sales_sha256() == hashlib.sha256(sales.read()).digest()
