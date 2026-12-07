"""Uploads: receiving sales and catalogue files, and loading validated data into the database.

Receiving (API process): the start of the file must be UTF-8 text; the file is streamed to the blob store
while it is hashed and recorded, with a ``process_upload`` job, in the caller's transaction. A file identical
to an earlier upload of the same kind (same SHA-256) returns that upload instead; if it had failed, or is
stuck pending or processing because its job died, it is processed again.

Loading (worker): the job parses the file with :mod:`almanac.services.ingest` outside any transaction, then
stores the outcome in one transaction that holds the organization's ingestion lock: SKUs are created or
updated, stored demand in the file's date range is replaced for every SKU (not only the SKUs in the file),
and the upload gets its status and report. SKU codes are matched without regard to letter case: a code
that differs from a stored one only in case is that SKU, and keeps the stored spelling. A
file with any error-severity issue, or one that would take the catalogue past the plan's SKU limit, stores
nothing. Running the same job twice is harmless: a finished upload is left alone, and a half-done one is
rolled back with its transaction.
"""

from __future__ import annotations

import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, BinaryIO, Literal, cast

import pandas as pd
import psycopg
from sqlalchemy import CursorResult, delete, exists, func, insert, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from almanac.db.models import UPLOAD_KINDS, DemandDaily, Job, Organization, Sku, Upload
from almanac.errors import InvalidInput, NotFound
from almanac.jobs import queue
from almanac.security import ratelimit
from almanac.services import audit, ingest
from almanac.services.access import PLAN_LIMITS, OrgAccess, Permission
from almanac.storage import LocalBlobStore, TooLarge, org_prefix

PROCESS_JOB = "process_upload"
SNIFF_BYTES = 64 * 1024
MAX_FILENAME_CHARS = 255
STORE_TIMEOUT = "300s"
_COPY_CHUNK_CHARS = 1024 * 1024


def sanitize_filename(raw: str | None) -> str:
    """The display name of an uploaded file: its last path segment without control or invisible
    formatting characters (which could disguise the name), at most 255 characters. Never used in paths."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch) not in ingest.HIDDEN_CATEGORIES).strip()
    return name[:MAX_FILENAME_CHARS] or "upload.csv"


def too_large_message(max_bytes: int) -> str:
    return f"The file is larger than {max_bytes / 1024 / 1024:g} MB. Split it by date and upload the parts."


# --- receiving ------------------------------------------------------------------------------------


def authorize(db: Session, access: OrgAccess) -> None:
    """Check that the caller may upload and count the attempt against the organization's rate limit.
    Called before the request body is read."""
    access.require(Permission.WRITE_DATA)
    ratelimit.hit(db, ratelimit.UPLOADS_PER_ORG, str(access.org.id))


def create(
    db: Session,
    store: LocalBlobStore,
    access: OrgAccess,
    *,
    kind: str,
    filename: str | None,
    source: BinaryIO,
    max_bytes: int,
) -> tuple[Upload, bool]:
    """Store a file and queue its processing. Returns the upload and whether it is new.

    ``source`` must be seekable: its start is checked to be text before the whole file is copied.
    """
    access.require(Permission.WRITE_DATA)
    if kind not in UPLOAD_KINDS:
        raise InvalidInput("The kind must be 'sales' or 'catalog'.", details={"field": "kind"})
    head = source.read(SNIFF_BYTES)
    if not head:
        raise InvalidInput("The file is empty.", details={"field": "file"})
    problem = ingest.text_problem(head, final=len(head) < SNIFF_BYTES)
    if problem is not None:
        raise InvalidInput(problem, details={"field": "file"})
    source.seek(0)

    upload_id = uuid.uuid4()
    key = f"{org_prefix(access.org.id)}/uploads/{upload_id}.csv"
    try:
        digest, size = store.put_stream(key, source, max_bytes=max_bytes)
    except TooLarge as exc:
        raise InvalidInput(
            too_large_message(max_bytes), details={"field": "file", "max_bytes": max_bytes}
        ) from exc
    try:
        upload, outcome = _record(
            db,
            access,
            upload_id=upload_id,
            kind=kind,
            filename=sanitize_filename(filename),
            digest=digest,
            size=size,
            key=key,
        )
    except BaseException:
        store.delete(key)
        raise
    if outcome == "created":
        return upload, True
    store.delete(key)
    if outcome == "retried":
        # The retry reads the stored copy; rewrite it from these identical bytes in case it was lost.
        source.seek(0)
        store.put_stream(upload.storage_key, source, max_bytes=max_bytes)
    return upload, False


def _record(
    db: Session,
    access: OrgAccess,
    *,
    upload_id: uuid.UUID,
    kind: str,
    filename: str,
    digest: bytes,
    size: int,
    key: str,
) -> tuple[Upload, Literal["created", "existing", "retried"]]:
    org_id = access.org.id
    inserted = db.execute(
        pg_insert(Upload)
        .values(
            id=upload_id,
            org_id=org_id,
            kind=kind,
            filename=filename,
            content_sha256=digest,
            size_bytes=size,
            storage_key=key,
            status="pending",
            created_by=access.user.id if access.user else None,
            api_key_id=access.api_key.id if access.api_key else None,
        )
        .on_conflict_do_nothing(constraint="uq_uploads_content")
        .returning(Upload.id)
    ).scalar_one_or_none()
    if inserted is None:
        existing = db.scalars(
            select(Upload).where(
                Upload.org_id == org_id, Upload.kind == kind, Upload.content_sha256 == digest
            )
        ).one()
        if existing.status == "failed" or (
            existing.status in ("pending", "processing") and not _job_is_live(db, existing.id)
        ):
            # Failed, or stuck because its job died (for example a worker killed while processing it).
            _retry(db, access, existing)
            return existing, "retried"
        return existing, "existing"

    upload = db.get(Upload, upload_id)
    assert upload is not None
    queue.enqueue(db, PROCESS_JOB, {"upload_id": str(upload_id)}, org_id=org_id)
    audit.record(
        db,
        access.actor,
        "upload.created",
        org_id=org_id,
        target_type="upload",
        target_id=upload_id,
        details={"kind": kind, "filename": filename, "size_bytes": size, "sha256": digest.hex()},
    )
    return upload, "created"


def _job_is_live(db: Session, upload_id: uuid.UUID) -> bool:
    """Whether a worker is processing the upload's job or will pick it up (see ``runs._job_is_live``)."""
    return bool(
        db.scalar(
            select(
                exists().where(
                    Job.kind == PROCESS_JOB,
                    Job.payload["upload_id"].astext == str(upload_id),
                    or_(
                        Job.status == "queued",
                        (Job.status == "running")
                        & or_(Job.locked_until >= func.now(), Job.attempts < Job.max_attempts),
                    ),
                )
            )
        )
    )


def _retry(db: Session, access: OrgAccess, upload: Upload) -> None:
    """Process a failed upload again when the same file is sent again (for example after a plan upgrade),
    or one whose processing job died."""
    upload.status = "pending"
    upload.layout = None
    upload.row_count = None
    upload.date_from = None
    upload.date_to = None
    upload.report = None
    upload.error = None
    upload.processed_at = None
    queue.enqueue(db, PROCESS_JOB, {"upload_id": str(upload.id)}, org_id=upload.org_id)
    audit.record(
        db, access.actor, "upload.retried", org_id=upload.org_id, target_type="upload", target_id=upload.id
    )


def get(db: Session, access: OrgAccess, upload_id: uuid.UUID) -> Upload:
    access.require(Permission.READ)
    upload = db.get(Upload, upload_id)
    if upload is None or upload.org_id != access.org.id:
        raise NotFound("Upload not found.")
    return upload


def list_page(db: Session, access: OrgAccess, *, page: int, page_size: int) -> tuple[list[Upload], int]:
    """One page of the organization's uploads, newest first, and the total count."""
    access.require(Permission.READ)
    org_id = access.org.id
    total = int(db.scalar(select(func.count()).select_from(Upload).where(Upload.org_id == org_id)) or 0)
    items = db.scalars(
        select(Upload)
        .where(Upload.org_id == org_id)
        .order_by(Upload.created_at.desc(), Upload.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(items), total


# --- loading (worker) -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PendingUpload:
    id: uuid.UUID
    kind: str
    storage_key: str


def start_processing(db: Session, upload_id: uuid.UUID) -> PendingUpload | None:
    """Mark an upload as being processed. None when it no longer exists or is already finished."""
    upload = db.get(Upload, upload_id, with_for_update=True)
    if upload is None or upload.status not in ("pending", "processing"):
        return None
    upload.status = "processing"
    return PendingUpload(id=upload.id, kind=upload.kind, storage_key=upload.storage_key)


def store_sales(db: Session, upload_id: uuid.UUID, result: ingest.SalesResult) -> None:
    """Store parsed sales: create new SKUs, replace demand in the file's date range, finish the upload."""
    target = _lock_for_write(db, upload_id)
    if target is None:
        return
    upload, org = target
    if not result.ok:
        _finish_failed(db, upload, result.report, result.errors, layout=result.layout, rows=result.rows_read)
        return
    assert result.date_from is not None
    assert result.date_to is not None
    existing = _existing_skus(db, upload.org_id)
    daily = _with_stored_spelling(result.daily, existing)
    new_codes = [code for code in daily["sku"].unique().tolist() if code not in existing]
    active_after = sum(active for _, active in existing.values()) + len(new_codes)
    if active_after > PLAN_LIMITS[org.plan].max_skus:
        _fail_over_limit(
            db, upload, org, result.report, active_after, layout=result.layout, rows=result.rows_read
        )
        return

    if new_codes:
        db.execute(insert(Sku), [{"id": uuid.uuid4(), "org_id": upload.org_id, "code": c} for c in new_codes])
    in_range = (
        DemandDaily.org_id == upload.org_id,
        DemandDaily.day >= result.date_from,
        DemandDaily.day <= result.date_to,
    )
    in_file = {existing[code][0] for code in daily["sku"].unique().tolist() if code in existing}
    cleared = set(db.scalars(select(DemandDaily.sku_id).where(*in_range).distinct())) - in_file
    removed = cast(
        "CursorResult[Any]",
        db.execute(delete(DemandDaily).where(*in_range), execution_options={"synchronize_session": False}),
    ).rowcount
    _copy_demand(db, upload, daily)
    report = _with_replacement(result.report, result.date_from, result.date_to, removed, len(cleared))
    _finish(
        db,
        upload,
        status="completed",
        report=report,
        error=None,
        layout=result.layout,
        rows=result.rows_read,
        date_from=result.date_from,
        date_to=result.date_to,
        details={"skus_created": len(new_codes), "demand_rows": len(daily)},
    )


def store_catalog(db: Session, upload_id: uuid.UUID, result: ingest.CatalogResult) -> None:
    """Upsert catalogue rows by SKU code; blank cells and absent columns keep the stored values."""
    target = _lock_for_write(db, upload_id)
    if target is None:
        return
    upload, org = target
    report: dict[str, Any] = {
        "rows_read": result.rows_read,
        "skus_created": 0,
        "skus_updated": 0,
        "issues": result.issues,
    }
    if not result.ok:
        _finish_failed(db, upload, report, result.errors, layout=None, rows=result.rows_read)
        return
    existing = _existing_skus(db, upload.org_id)
    records = result.records.assign(code=_stored_spelling(result.records["code"], existing))
    repeated = records["code"].str.casefold().duplicated(keep=False)
    if repeated.any():
        issue = ingest.Issue(
            "error",
            "duplicate_sku",
            "Some SKUs appear on more than one row, spelled with different letter case. SKU codes are "
            "matched without regard to case, so keep one row per SKU.",
            count=int(repeated.sum()),
            examples=[{"sku": code} for code in records.loc[repeated, "code"].head(5)],
        )
        report["issues"] = [*report["issues"], issue.as_dict()]
        _finish_failed(db, upload, report, (issue.message,), layout=None, rows=result.rows_read)
        return
    known = records["code"].isin(existing.keys())
    stored_active = records["code"].map(lambda code: existing[code][1] if code in existing else True)
    active = (
        records["active"].fillna(stored_active.astype(bool)).astype(bool)
        if "active" in records.columns
        else stored_active.astype(bool)
    )
    listed = set(records["code"])
    untouched_active = sum(1 for code, (_, is_active) in existing.items() if is_active and code not in listed)
    active_after = untouched_active + int(active.sum())
    if active_after > PLAN_LIMITS[org.plan].max_skus:
        _fail_over_limit(db, upload, org, report, active_after, layout=None, rows=result.rows_read)
        return

    stage = pd.DataFrame(
        {
            "id": [None if is_known else str(uuid.uuid4()) for is_known in known],
            "code": records["code"],
        }
    )
    for column in ingest.CATALOG_COLUMNS:
        stage[column] = records[column] if column in records.columns else None
    db.execute(text(_CREATE_CATALOG_STAGE))
    _copy(db, "COPY catalog_stage FROM STDIN WITH (FORMAT csv)", stage)
    params = {"org_id": upload.org_id}
    db.execute(text(_UPDATE_FROM_CATALOG_STAGE), params)
    db.execute(text(_INSERT_FROM_CATALOG_STAGE), params)
    created, updated = int((~known).sum()), int(known.sum())
    report |= {"skus_created": created, "skus_updated": updated}
    _finish(
        db,
        upload,
        status="completed",
        report=report,
        error=None,
        layout=None,
        rows=result.rows_read,
        date_from=None,
        date_to=None,
        details={"skus_created": created, "skus_updated": updated},
    )


def fail_unexpectedly(db: Session, upload_id: uuid.UUID) -> None:
    """Mark an upload failed after its job has used up its attempts on an internal error."""
    upload = db.get(Upload, upload_id, with_for_update=True)
    if upload is None or upload.status not in ("pending", "processing"):
        return
    _finish(
        db,
        upload,
        status="failed",
        report=None,
        error="The file could not be processed because of an internal error. Upload it again to retry.",
        layout=None,
        rows=None,
        date_from=None,
        date_to=None,
        details={},
    )


def _lock_for_write(db: Session, upload_id: uuid.UUID) -> tuple[Upload, Organization] | None:
    """Take the organization's ingestion lock and the upload row. Data uploads of one organization are
    stored one at a time, so the SKU limit check and the date-range replacement see a stable state."""
    db.execute(text(f"SET LOCAL statement_timeout = '{STORE_TIMEOUT}'"))
    upload = db.get(Upload, upload_id)
    if upload is None:
        return None
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('almanac.ingest:' || :org_id, 0))"),
        {"org_id": str(upload.org_id)},
    )
    db.refresh(upload, with_for_update=True)
    if upload.status != "processing":
        return None
    org = db.get(Organization, upload.org_id)
    assert org is not None
    return upload, org


def _existing_skus(db: Session, org_id: uuid.UUID) -> dict[str, tuple[uuid.UUID, bool]]:
    rows = db.execute(select(Sku.code, Sku.id, Sku.is_active).where(Sku.org_id == org_id))
    return {code: (sku_id, is_active) for code, sku_id, is_active in rows}


def _stored_spelling(codes: pd.Series, existing: dict[str, tuple[uuid.UUID, bool]]) -> pd.Series:
    """Each code as the organization stores it when it matches a stored SKU without regard to letter case
    (an exact match first, then an active SKU); other codes are returned unchanged."""
    by_key: dict[str, str] = {}
    for code in sorted(existing, key=lambda code: (not existing[code][1], code)):
        by_key.setdefault(code.casefold(), code)
    return codes.map(lambda code: code if code in existing else by_key.get(code.casefold(), code))


def _with_stored_spelling(daily: pd.DataFrame, existing: dict[str, tuple[uuid.UUID, bool]]) -> pd.DataFrame:
    """Daily demand with SKU codes in their stored spelling. Codes new to the organization that differ only
    in case take the spelling used on most of the file's rows, and their rows are added up per day."""
    codes = _stored_spelling(daily["sku"], existing)
    keys = codes.str.casefold()
    counts = pd.DataFrame({"key": keys, "code": codes}).value_counts().reset_index(name="rows")
    majority = counts.sort_values(["key", "rows", "code"], ascending=[True, False, True])
    majority = majority.drop_duplicates("key")
    codes = keys.map(majority.set_index("key")["code"])
    if codes.equals(daily["sku"]):
        return daily
    merged = daily.assign(sku=codes)
    if not merged.duplicated(["sku", "day"]).any():
        return merged
    return (
        merged.groupby(["sku", "day"], as_index=False, sort=True)
        .agg(
            quantity=("quantity", "sum"),
            revenue=("revenue", lambda r: r.sum(min_count=1)),
            stockout=("stockout", "any"),
        )
        .reset_index(drop=True)
    )


def _with_replacement(
    report: dict[str, Any], date_from: date, date_to: date, removed: int, other_skus: int
) -> dict[str, Any]:
    """The sales report with what the upload replaced: stored demand of every SKU in its date range."""
    replaced = {"rows_removed": removed, "skus_not_in_file": other_skus}
    if not other_skus:
        return report | {"replaced": replaced}
    issue = ingest.Issue(
        "info",
        "replaced_other_skus",
        f"This file replaced the stored sales of every SKU from {date_from.isoformat()} to "
        f"{date_to.isoformat()}: {other_skus:,} SKUs that are not in it now have no sales on those dates. To "
        "correct some SKUs only, upload a file with every SKU's sales for those dates.",
        count=other_skus,
    )
    return report | {"replaced": replaced, "issues": [*report.get("issues", []), issue.as_dict()]}


def _fail_over_limit(
    db: Session,
    upload: Upload,
    org: Organization,
    report: dict[str, Any],
    active_after: int,
    *,
    layout: str | None,
    rows: int,
) -> None:
    issue = ingest.Issue(
        "error",
        "plan_limit",
        f"This file would bring the catalogue to {active_after:,} active SKUs; the {org.plan} plan allows "
        f"{PLAN_LIMITS[org.plan].max_skus:,}. Upgrade the plan, or mark SKUs inactive in a catalogue upload, "
        "then upload the file again.",
    )
    report = report | {"issues": [*report["issues"], issue.as_dict()]}
    _finish_failed(db, upload, report, (issue.message,), layout=layout, rows=rows)


def _finish_failed(
    db: Session,
    upload: Upload,
    report: dict[str, Any],
    errors: tuple[str, ...],
    *,
    layout: str | None,
    rows: int,
) -> None:
    error = errors[0] if errors else "The file could not be loaded."
    if len(errors) > 1:
        error += f" ({len(errors) - 1} more {'problem' if len(errors) == 2 else 'problems'} in the report.)"
    _finish(
        db,
        upload,
        status="failed",
        report=report,
        error=error,
        layout=layout,
        rows=rows,
        date_from=None,
        date_to=None,
        details={"errors": len(errors)},
    )


def _finish(
    db: Session,
    upload: Upload,
    *,
    status: str,
    report: dict[str, Any] | None,
    error: str | None,
    layout: str | None,
    rows: int | None,
    date_from: date | None,
    date_to: date | None,
    details: dict[str, Any],
) -> None:
    upload.status = status
    upload.report = report
    upload.error = error
    upload.layout = layout
    upload.row_count = rows
    upload.date_from = date_from
    upload.date_to = date_to
    upload.processed_at = datetime.now(UTC)
    audit_details: dict[str, Any] = {"kind": upload.kind, **details}
    if date_from is not None and date_to is not None:
        audit_details |= {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()}
    audit.record(
        db,
        audit.SYSTEM,
        f"upload.{status}",
        org_id=upload.org_id,
        target_type="upload",
        target_id=upload.id,
        details=audit_details,
    )


# --- bulk writes ----------------------------------------------------------------------------------

# COPY cannot write to a table with row-level security, so rows are copied into a temporary table first
# and moved with one INSERT ... SELECT, which the policies check.
_CREATE_DEMAND_STAGE = """
    CREATE TEMPORARY TABLE demand_stage (
        code text NOT NULL, day date NOT NULL, quantity numeric(14, 3) NOT NULL,
        revenue numeric(16, 2), stockout boolean NOT NULL
    ) ON COMMIT DROP
"""
_INSERT_FROM_DEMAND_STAGE = """
    INSERT INTO demand_daily (org_id, sku_id, day, quantity, revenue, stockout, upload_id)
    SELECT :org_id, s.id, st.day, st.quantity, st.revenue, st.stockout, :upload_id
    FROM demand_stage st JOIN skus s ON s.org_id = :org_id AND s.code = st.code
"""
_CREATE_CATALOG_STAGE = """
    CREATE TEMPORARY TABLE catalog_stage (
        id uuid, code text NOT NULL, name text, unit_cost numeric(14, 4), lead_time_weeks smallint,
        review_period_weeks smallint, service_level numeric(4, 3), on_hand numeric(14, 3),
        on_order numeric(14, 3), on_order_eta date, moq numeric(14, 3), pack_size numeric(14, 3),
        active boolean
    ) ON COMMIT DROP
"""
_UPDATE_FROM_CATALOG_STAGE = """
    UPDATE skus AS s SET
        name = COALESCE(st.name, s.name),
        unit_cost = COALESCE(st.unit_cost, s.unit_cost),
        lead_time_weeks = COALESCE(st.lead_time_weeks, s.lead_time_weeks),
        review_period_weeks = COALESCE(st.review_period_weeks, s.review_period_weeks),
        service_level = COALESCE(st.service_level, s.service_level),
        on_hand = COALESCE(st.on_hand, s.on_hand),
        on_order = COALESCE(st.on_order, s.on_order),
        on_order_eta = COALESCE(st.on_order_eta, s.on_order_eta),
        moq = COALESCE(st.moq, s.moq),
        pack_size = COALESCE(st.pack_size, s.pack_size),
        is_active = COALESCE(st.active, s.is_active),
        updated_at = now()
    FROM catalog_stage st
    WHERE st.id IS NULL AND s.org_id = :org_id AND s.code = st.code
"""
_INSERT_FROM_CATALOG_STAGE = """
    INSERT INTO skus (id, org_id, code, name, unit_cost, lead_time_weeks, review_period_weeks, service_level,
                      on_hand, on_order, on_order_eta, moq, pack_size, is_active)
    SELECT st.id, :org_id, st.code, st.name, st.unit_cost, st.lead_time_weeks, st.review_period_weeks,
           st.service_level, COALESCE(st.on_hand, 0), COALESCE(st.on_order, 0), st.on_order_eta,
           COALESCE(st.moq, 0), COALESCE(st.pack_size, 1), COALESCE(st.active, true)
    FROM catalog_stage st
    WHERE st.id IS NOT NULL
"""


def _copy_demand(db: Session, upload: Upload, daily: pd.DataFrame) -> None:
    stage = daily[["sku", "day", "quantity", "revenue", "stockout"]].assign(
        quantity=daily["quantity"].round(3), revenue=daily["revenue"].round(2)
    )
    db.execute(text(_CREATE_DEMAND_STAGE))
    _copy(
        db, "COPY demand_stage (code, day, quantity, revenue, stockout) FROM STDIN WITH (FORMAT csv)", stage
    )
    result = db.execute(text(_INSERT_FROM_DEMAND_STAGE), {"org_id": upload.org_id, "upload_id": upload.id})
    inserted = cast("CursorResult[Any]", result).rowcount
    if inserted != len(stage):
        raise RuntimeError(f"stored {inserted} of {len(stage)} demand rows for upload {upload.id}")


def _copy(db: Session, statement: str, frame: pd.DataFrame) -> None:
    """Stream ``frame`` as CSV into ``COPY ... FROM STDIN`` on the session's own connection and transaction.
    Missing values become empty unquoted fields, which COPY reads as NULL."""
    connection = db.connection().connection.driver_connection
    if not isinstance(connection, psycopg.Connection):
        raise TypeError("bulk loading needs a psycopg connection")
    payload = frame.to_csv(index=False, header=False, date_format="%Y-%m-%d")
    with connection.cursor() as cursor, cursor.copy(statement) as copy:
        for start in range(0, len(payload), _COPY_CHUNK_CHARS):
            copy.write(payload[start : start + _COPY_CHUNK_CHARS])
