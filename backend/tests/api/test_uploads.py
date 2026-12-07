"""Uploads end to end: the HTTP endpoints, the processing job and what ends up in the database."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text

from almanac.config import get_settings
from almanac.security import ratelimit
from almanac.services import uploads
from almanac.storage import LocalBlobStore
from tests.api.helpers import Browser, create_org, last_email, new_browser, run_jobs, signup, token_from

pytestmark = pytest.mark.db

SALES = (
    b"order_id,sku,date,quantity,unit_price,customer_email\n"
    b"1,A,2024-01-01,5,2.00,ann@example.com\n"
    b"1,A,2024-01-01,5,2.00,ann@example.com\n"
    b"2,B,2024-01-02,3,1.50,bob@example.com\n"
    b"C3,A,2024-01-03,-2,2.00,ann@example.com\n"
    b"4,POSTAGE,2024-01-03,1,5.00,bob@example.com\n"
    b"5,B,2024-01-10,4,1.50,cy@example.com\n"
)


def upload(
    client: Browser, slug: str, content: bytes, *, kind: str = "sales", filename: str = "sales.csv"
) -> httpx.Response:
    return client.post(  # type: ignore[no-any-return]
        f"/api/v1/orgs/{slug}/uploads", files={"file": (filename, content, "text/csv")}, data={"kind": kind}
    )


def owner_with_org(
    app: FastAPI, email: str = "owner@example.com", name: str = "Corner Shop"
) -> tuple[Browser, str]:
    owner = signup(new_browser(app), email)
    return owner, create_org(owner, name)


def set_plan(admin_engine: Engine, slug: str, plan: str) -> None:
    with admin_engine.begin() as connection:
        connection.execute(text("UPDATE organizations SET plan = :p WHERE slug = :s"), {"p": plan, "s": slug})


def stored_demand(admin_engine: Engine, slug: str) -> dict[tuple[str, str], float]:
    with admin_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT s.code, d.day, d.quantity FROM demand_daily d JOIN skus s ON s.id = d.sku_id "
                "JOIN organizations o ON o.id = d.org_id WHERE o.slug = :s"
            ),
            {"s": slug},
        )
        return {(code, day.isoformat()): float(quantity) for code, day, quantity in rows}


def skus(admin_engine: Engine, slug: str) -> dict[str, dict[str, Any]]:
    with admin_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT s.* FROM skus s JOIN organizations o ON o.id = s.org_id WHERE o.slug = :s"),
            {"s": slug},
        ).mappings()
        return {row["code"]: dict(row) for row in rows}


def org_files(admin_engine: Engine, slug: str) -> list[str]:
    with admin_engine.connect() as connection:
        org_id = connection.execute(
            text("SELECT id FROM organizations WHERE slug = :s"), {"s": slug}
        ).scalar_one()
    folder = get_settings().storage_dir / "orgs" / str(org_id)
    return sorted(path.name for path in folder.rglob("*") if path.is_file())


def processed(client: Browser, slug: str, upload_id: str) -> dict[str, Any]:
    run_jobs()
    response = client.get(f"/api/v1/orgs/{slug}/uploads/{upload_id}")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def daily_file(rows: list[tuple[str, str, float]]) -> bytes:
    return ("date,sku,qty\n" + "".join(f"{day},{sku},{qty:g}\n" for day, sku, qty in rows)).encode()


# --- processing -----------------------------------------------------------------------------------


def test_sales_upload_is_validated_cleaned_and_stored(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    response = upload(owner, slug, SALES)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["status"] == "pending"
    assert created["size_bytes"] == len(SALES)

    result = processed(owner, slug, created["id"])
    assert result["status"] == "completed", result
    assert result["layout"] == "order_lines"
    assert (result["date_from"], result["date_to"]) == ("2024-01-01", "2024-01-10")
    assert result["row_count"] == 6
    report = result["report"]
    assert report["skus"] == 2
    assert report["cleaning"]["duplicate_lines"] == 1
    assert report["cleaning"]["negative_lines_netted"] == 1
    assert report["cleaning"]["non_product_codes"] == 1
    assert "customer_data_dropped" in {issue["code"] for issue in report["issues"]}
    assert stored_demand(admin_engine, slug) == {
        ("A", "2024-01-01"): 3.0,
        ("B", "2024-01-02"): 3.0,
        ("B", "2024-01-10"): 4.0,
    }
    assert set(skus(admin_engine, slug)) == {"A", "B"}
    with admin_engine.connect() as connection:
        dumped = " ".join(
            str(value)
            for table in ("demand_daily", "skus", "uploads", "audit_events")
            for row in connection.execute(text(f"SELECT * FROM {table}"))  # noqa: S608 - fixed table names
            for value in row
        )
        actions = (
            connection.execute(text("SELECT action FROM audit_events ORDER BY created_at")).scalars().all()
        )
    assert "example.com" not in dumped.replace("owner@example.com", "")
    assert "upload.created" in actions
    assert "upload.completed" in actions


def test_reupload_replaces_demand_only_in_its_date_range(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    january = daily_file([(f"2024-01-{d:02d}", sku, 1) for d in range(1, 32) for sku in ("X", "Y")])
    first = upload(owner, slug, january).json()
    assert processed(owner, slug, first["id"])["status"] == "completed"

    correction = daily_file([("2024-01-20", "X", 7), ("2024-02-03", "X", 2)])
    second = upload(owner, slug, correction).json()
    assert processed(owner, slug, second["id"])["status"] == "completed"

    stored = stored_demand(admin_engine, slug)
    assert stored[("X", "2024-01-20")] == 7.0
    assert stored[("X", "2024-02-03")] == 2.0
    assert ("Y", "2024-01-25") not in stored
    assert ("X", "2024-01-21") not in stored
    assert stored[("Y", "2024-01-19")] == 1.0
    assert stored[("X", "2024-01-19")] == 1.0
    assert len(stored) == 2 * 19 + 2


def test_the_same_file_twice_returns_the_existing_upload(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    first = upload(owner, slug, SALES)
    again = upload(owner, slug, SALES, filename="renamed.csv")
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["filename"] == "sales.csv"
    as_catalog = upload(owner, slug, b"sku,name\nA,Apple\n", kind="catalog")
    assert as_catalog.status_code == 201
    with admin_engine.connect() as connection:
        jobs = connection.execute(text("SELECT count(*) FROM jobs WHERE kind = 'process_upload'")).scalar()
    assert jobs == 2
    assert len(org_files(admin_engine, slug)) == 2
    assert run_jobs() >= 2
    assert upload(owner, slug, SALES).json()["status"] == "completed"


def test_catalog_upload_upserts_only_the_given_values(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    sales = upload(owner, slug, SALES).json()
    processed(owner, slug, sales["id"])

    catalog = (
        b"sku,name,unit_cost,lead_time_weeks,on_hand,moq,pack_size\n"
        b"A,Apple crate,1.25,3,40,10,6\n"
        b"C,Cherry box,2.50,1,0,0,1\n"
    )
    first = processed(owner, slug, upload(owner, slug, catalog, kind="catalog").json()["id"])
    assert first["status"] == "completed", first
    assert (first["report"]["skus_created"], first["report"]["skus_updated"]) == (1, 1)

    update = b"sku,on_hand,name,active\nA,12,,\nB,5,Banana,false\n"
    second = processed(owner, slug, upload(owner, slug, update, kind="catalog").json()["id"])
    assert (second["report"]["skus_created"], second["report"]["skus_updated"]) == (0, 2)

    stored = skus(admin_engine, slug)
    assert stored["A"]["name"] == "Apple crate"
    assert float(stored["A"]["on_hand"]) == 12
    assert float(stored["A"]["unit_cost"]) == 1.25
    assert stored["A"]["lead_time_weeks"] == 3
    assert (float(stored["A"]["moq"]), float(stored["A"]["pack_size"])) == (10, 6)
    assert stored["A"]["is_active"] is True
    assert (stored["B"]["name"], stored["B"]["is_active"]) == ("Banana", False)
    assert (float(stored["C"]["pack_size"]), stored["C"]["is_active"]) == (1, True)


def test_a_file_with_errors_fails_with_its_report_and_stores_nothing(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner, slug = owner_with_org(app)
    bad = b"date,sku,qty\n2024-01-01,A,1\n2024-13-01,A,2\n2024-01-03,B,1,5\n"
    result = processed(owner, slug, upload(owner, slug, bad).json()["id"])
    assert result["status"] == "failed"
    assert "fields like the header" in result["error"]
    assert result["report"]["issues"][0]["examples"] == [{"row": 4, "message": "4 fields"}]
    bad_dates = b"date,sku,qty\n2024-01-01,A,1\n2024-13-01,A,2\n"
    failed = processed(owner, slug, upload(owner, slug, bad_dates).json()["id"])
    assert failed["status"] == "failed"
    assert failed["report"]["issues"][0]["examples"][0]["row"] == 3
    assert stored_demand(admin_engine, slug) == {}
    assert skus(admin_engine, slug) == {}


def test_plan_sku_limit_fails_the_upload_until_the_plan_allows_it(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    many = daily_file([("2024-01-01", f"SKU{i:03d}", 1) for i in range(201)])
    created = upload(owner, slug, many).json()
    result = processed(owner, slug, created["id"])
    assert result["status"] == "failed"
    limit_issue = result["report"]["issues"][-1]
    assert limit_issue["code"] == "plan_limit"
    assert "201 active SKUs" in limit_issue["message"]
    assert skus(admin_engine, slug) == {}

    set_plan(admin_engine, slug, "team")
    again = upload(owner, slug, many)
    assert again.status_code == 200
    assert again.json()["id"] == created["id"]
    assert again.json()["status"] == "pending"
    assert processed(owner, slug, created["id"])["status"] == "completed"
    assert len(skus(admin_engine, slug)) == 201


def test_inactive_skus_do_not_count_towards_the_limit(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    first = daily_file([("2024-01-01", f"OLD{i:03d}", 1) for i in range(150)])
    processed(owner, slug, upload(owner, slug, first).json()["id"])
    newer = daily_file([("2024-02-01", f"NEW{i:03d}", 1) for i in range(60)])
    assert processed(owner, slug, upload(owner, slug, newer).json()["id"])["status"] == "failed"
    retire = ("sku,active\n" + "".join(f"OLD{i:03d},false\n" for i in range(20))).encode()
    assert (
        processed(owner, slug, upload(owner, slug, retire, kind="catalog").json()["id"])["status"]
        == "completed"
    )
    retried = upload(owner, slug, newer).json()
    assert processed(owner, slug, retried["id"])["status"] == "completed"


# --- receiving ------------------------------------------------------------------------------------


def test_binary_empty_and_mistyped_uploads_are_rejected(app: FastAPI) -> None:
    owner, slug = owner_with_org(app)
    binary = upload(owner, slug, b"PK\x03\x04\x14\x00\x00\x00\x08\x00", filename="sales.xlsx")
    assert binary.status_code == 422
    assert "binary data" in binary.json()["error"]["message"]
    empty = upload(owner, slug, b"")
    assert empty.status_code == 422
    assert empty.json()["error"]["message"] == "The file is empty."
    wrong_kind = upload(owner, slug, SALES, kind="inventory")
    assert wrong_kind.status_code == 422
    no_file = owner.post(f"/api/v1/orgs/{slug}/uploads", data={"kind": "sales"})
    assert no_file.status_code == 422
    assert owner.get(f"/api/v1/orgs/{slug}/uploads").json()["total"] == 0


def test_oversize_files_are_rejected_without_keeping_anything(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, slug = owner_with_org(app)
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 4096)
    just_over = b"date,sku,qty\n" + b"2024-01-01,A,1\n" * 300
    response = upload(owner, slug, just_over)
    assert response.status_code == 422
    error = response.json()["error"]
    assert "larger than" in error["message"]
    assert error["details"]["max_bytes"] == 4096
    far_over = b"date,sku,qty\n" + b"2024-01-01,A,1\n" * 10_000
    assert upload(owner, slug, far_over).status_code == 422
    assert owner.get(f"/api/v1/orgs/{slug}/uploads").json()["total"] == 0
    assert org_files(admin_engine, slug) == []


def test_a_streamed_body_without_length_is_cut_off_at_the_limit(
    app: FastAPI, admin_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, slug = owner_with_org(app)
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 4096)
    boundary = "almanacboundary"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="kind"\r\n\r\nsales\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="big.csv"\r\n'
        "Content-Type: text/csv\r\n\r\ndate,sku,qty\r\n"
    ).encode()
    chunks = [head, *(b"2024-01-01,A,1\n" * 1000 for _ in range(20)), f"\r\n--{boundary}--\r\n".encode()]

    def refuse(*args: object, **kwargs: object) -> None:
        pytest.fail("an oversized body must be refused before the file is stored")

    monkeypatch.setattr(LocalBlobStore, "put_stream", refuse)
    response = owner.client.post(
        f"/api/v1/orgs/{slug}/uploads",
        content=iter(chunks),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "X-CSRF-Token": owner.csrf},
    )
    assert "content-length" not in {key.lower() for key in response.request.headers}
    assert response.status_code == 422
    assert "larger than" in response.json()["error"]["message"]
    assert org_files(admin_engine, slug) == []


def test_filename_is_display_only(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    response = upload(owner, slug, SALES, filename="../../etc/passwd.csv")
    assert response.status_code == 201
    assert response.json()["filename"] == "passwd.csv"
    with admin_engine.connect() as connection:
        key = connection.execute(text("SELECT storage_key FROM uploads")).scalar_one()
    assert key == f"orgs/{key.split('/')[1]}/uploads/{response.json()['id']}.csv"
    assert LocalBlobStore(get_settings().storage_dir).exists(key)


def test_uploads_are_listed_newest_first(app: FastAPI) -> None:
    owner, slug = owner_with_org(app)
    ids = [upload(owner, slug, daily_file([(f"2024-01-0{d}", "A", 1)])).json()["id"] for d in range(1, 4)]
    page = owner.get(f"/api/v1/orgs/{slug}/uploads", params={"page": 1, "page_size": 2}).json()
    assert page["total"] == 3
    assert [item["id"] for item in page["items"]] == ids[::-1][:2]
    rest = owner.get(f"/api/v1/orgs/{slug}/uploads", params={"page": 2, "page_size": 2}).json()
    assert [item["id"] for item in rest["items"]] == [ids[0]]


def test_upload_rate_limit(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, slug = owner_with_org(app)
    monkeypatch.setattr(ratelimit, "UPLOADS_PER_ORG", ratelimit.Limit("uploads-org", 2, timedelta(hours=1)))
    assert upload(owner, slug, daily_file([("2024-01-01", "A", 1)])).status_code == 201
    assert upload(owner, slug, daily_file([("2024-01-02", "A", 1)])).status_code == 201
    limited = upload(owner, slug, daily_file([("2024-01-03", "A", 1)]))
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0


def test_a_job_that_keeps_failing_marks_the_upload_failed(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    created = upload(owner, slug, SALES).json()
    with admin_engine.connect() as connection:
        key = connection.execute(text("SELECT storage_key FROM uploads")).scalar_one()
    store = LocalBlobStore(get_settings().storage_dir)
    store.delete(key)
    for _ in range(3):
        with admin_engine.begin() as connection:
            connection.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
        run_jobs()
    result = owner.get(f"/api/v1/orgs/{slug}/uploads/{created['id']}").json()
    assert result["status"] == "failed"
    assert "internal error" in result["error"]

    again = upload(owner, slug, SALES)
    assert again.status_code == 200
    assert store.exists(key)
    assert processed(owner, slug, created["id"])["status"] == "completed"


def test_filenames_are_sanitized() -> None:
    right_to_left = chr(0x202E)
    assert uploads.sanitize_filename(f"C:\\exports\\{right_to_left}sales\x07.csv") == "sales.csv"
    assert uploads.sanitize_filename("../../etc/passwd") == "passwd"
    assert uploads.sanitize_filename("  \x00\x1f ") == "upload.csv"
    assert uploads.sanitize_filename(None) == "upload.csv"
    assert len(uploads.sanitize_filename("a" * 1000 + ".csv")) == 255


# --- access ---------------------------------------------------------------------------------------


def test_viewer_can_read_but_not_upload(app: FastAPI) -> None:
    owner, slug = owner_with_org(app)
    created = upload(owner, slug, SALES).json()
    owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": "viewer@example.com", "role": "viewer"})
    run_jobs()
    token = token_from(last_email("viewer@example.com"))
    viewer = signup(new_browser(app), "viewer@example.com")
    assert viewer.post("/api/v1/invitations/accept", json={"token": token}).status_code == 200

    denied = upload(viewer, slug, daily_file([("2024-01-01", "A", 1)]))
    assert denied.status_code == 403
    assert viewer.post(f"/api/v1/orgs/{slug}/demo").status_code == 403
    assert viewer.get(f"/api/v1/orgs/{slug}/uploads/{created['id']}").status_code == 200
    assert viewer.get(f"/api/v1/orgs/{slug}/uploads").json()["total"] == 1


def test_uploads_of_other_organizations_are_not_found(app: FastAPI) -> None:
    alice, alpha = owner_with_org(app, "alice@example.com", "Alpha Goods")
    mallory, mallory_org = owner_with_org(app, "mallory@example.com", "Mallory Ltd")
    upload_id = upload(alice, alpha, SALES).json()["id"]
    assert mallory.get(f"/api/v1/orgs/{mallory_org}/uploads/{upload_id}").status_code == 404
    assert mallory.get(f"/api/v1/orgs/{alpha}/uploads/{upload_id}").status_code == 404
    assert mallory.get(f"/api/v1/orgs/{alpha}/uploads").status_code == 404
    assert upload(mallory, alpha, SALES).status_code == 404
    assert mallory.post(f"/api/v1/orgs/{alpha}/demo").status_code == 404
    assert mallory.get(f"/api/v1/orgs/{mallory_org}/uploads").json()["total"] == 0
    same_file = upload(mallory, mallory_org, SALES)
    assert same_file.status_code == 201
    assert same_file.json()["id"] != upload_id


def test_uploads_need_the_csrf_token_in_a_browser(app: FastAPI) -> None:
    owner, slug = owner_with_org(app)
    response = owner.client.post(
        f"/api/v1/orgs/{slug}/uploads", files={"file": ("s.csv", SALES, "text/csv")}, data={"kind": "sales"}
    )
    assert response.status_code == 403


def test_api_keys_upload_with_write_scope_only(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    set_plan(admin_engine, slug, "team")
    keys = {
        scope: owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": scope, "scope": scope}).json()[
            "secret"
        ]
        for scope in ("read", "write")
    }
    machine = new_browser(app).client
    files = {"file": ("nightly.csv", SALES, "text/csv")}
    written = machine.post(
        f"/api/v1/orgs/{slug}/uploads",
        files=files,
        data={"kind": "sales"},
        headers={"Authorization": f"Bearer {keys['write']}"},
    )
    assert written.status_code == 201, written.text
    refused = machine.post(
        f"/api/v1/orgs/{slug}/uploads",
        files=files,
        data={"kind": "sales"},
        headers={"Authorization": f"Bearer {keys['read']}"},
    )
    assert refused.status_code == 403
    read = machine.get(f"/api/v1/orgs/{slug}/uploads", headers={"Authorization": f"Bearer {keys['read']}"})
    assert read.json()["total"] == 1
    with admin_engine.connect() as connection:
        row = connection.execute(text("SELECT created_by, api_key_id FROM uploads")).one()
    assert row.created_by is None
    assert row.api_key_id is not None


# --- demo -----------------------------------------------------------------------------------------


def test_demo_dataset_loads_through_the_upload_path(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    response = owner.post(f"/api/v1/orgs/{slug}/demo")
    assert response.status_code == 201, response.text
    loaded = response.json()["uploads"]
    assert [item["kind"] for item in loaded] == ["catalog", "sales"]

    run_jobs()
    results = {item["kind"]: owner.get(f"/api/v1/orgs/{slug}/uploads/{item['id']}").json() for item in loaded}
    assert results["catalog"]["status"] == "completed", results["catalog"]
    assert results["sales"]["status"] == "completed", results["sales"]
    report = results["sales"]["report"]
    assert report["layout"] == "order_lines"
    assert report["skus"] == 150
    assert (report["date_from"], report["date_to"]) == ("2009-12-01", "2011-12-09")
    assert report["cleaning"]["negative_lines_netted"] > 0
    assert report["cleaning"]["duplicate_lines"] > 0
    assert report["cleaning"]["non_product_codes"] > 0

    catalogue = skus(admin_engine, slug)
    assert len(catalogue) == 150
    assert all(row["name"] and row["lead_time_weeks"] is not None for row in catalogue.values())
    assert len(stored_demand(admin_engine, slug)) > 10_000

    again = owner.post(f"/api/v1/orgs/{slug}/demo")
    assert again.status_code == 200
    assert [item["id"] for item in again.json()["uploads"]] == [item["id"] for item in loaded]


# --- hostile files ---------------------------------------------------------------------------------


def test_long_headers_do_not_inflate_the_stored_report(app: FastAPI, admin_engine: Engine) -> None:
    owner, slug = owner_with_org(app)
    long_header = "sku" + "\U0001f600" * 200  # matched as 'sku'; the row stays under the header limit
    created = upload(owner, slug, (",".join([long_header] * 64) + "\n").encode(), kind="catalog").json()
    huge = "sku" + "\U0001f600" * 131_000
    rejected = upload(owner, slug, (",".join([huge] * 2) + "\n").encode(), kind="catalog").json()
    run_jobs()
    for upload_id, code in ((created["id"], "ambiguous_columns"), (rejected["id"], "header_too_long")):
        result = owner.get(f"/api/v1/orgs/{slug}/uploads/{upload_id}").json()
        assert result["status"] == "failed"
        assert [item["code"] for item in result["report"]["issues"]] == [code]
    listed = owner.get(f"/api/v1/orgs/{slug}/uploads")
    assert listed.json()["total"] == 2
    assert len(listed.content) < 5_000
    with admin_engine.connect() as connection:
        stored = connection.execute(text("SELECT max(length(error) + length(report::text)) FROM uploads"))
        assert stored.scalar_one() < 2_000


@pytest.mark.parametrize(
    ("kind", "content"),
    [
        ("catalog", b"sku,unit_cost\nA,99999999999\n"),
        ("catalog", b"sku,pack_size\nA,9999999999\n"),
        ("sales", b"date,sku,quantity,unit_price\n2024-01-01,A,1000000,999999999999\n2024-01-02,A,1,1\n"),
    ],
)
def test_values_too_large_for_the_database_fail_with_a_report(
    app: FastAPI, admin_engine: Engine, kind: str, content: bytes
) -> None:
    owner, slug = owner_with_org(app)
    result = processed(owner, slug, upload(owner, slug, content, kind=kind).json()["id"])
    assert result["status"] == "failed"
    assert "internal error" not in result["error"]
    assert "out_of_range" in [item["code"] for item in result["report"]["issues"]]
    with admin_engine.connect() as connection:
        jobs = connection.execute(
            text("SELECT status, attempts FROM jobs WHERE kind = 'process_upload'")
        ).all()
    assert [tuple(job) for job in jobs] == [("succeeded", 1)]
