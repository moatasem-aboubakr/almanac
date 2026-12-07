"""Export of all of an organization's data as a ZIP archive of formula-safe CSV files.

The archive is produced while it is sent: rows are read with server-side cursors and compressed into the
response chunk by chunk, so memory use does not grow with the size of the organization. All files are read
in one REPEATABLE READ transaction, so they describe the same moment even while uploads or runs change
the data.

``forecasts_active.csv`` and ``recommendations_active.csv`` are included only when the organization has an
active forecast run; ``runs.csv`` shows which run that is.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from collections.abc import Buffer, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from almanac import csvsafe
from almanac.db.models import (
    AuditEvent,
    DemandDaily,
    ForecastRun,
    ForecastValue,
    Membership,
    Organization,
    Recommendation,
    RunSeries,
    Sku,
    Upload,
    User,
)
from almanac.db.session import DbContext, session_scope
from almanac.security import ratelimit
from almanac.services import audit
from almanac.services.access import OrgAccess, Permission

EXPORTS_PER_ORG = ratelimit.Limit("export-org", 10, timedelta(hours=1))
# Also per user, so creating more organizations does not multiply what one account can export.
EXPORTS_PER_USER = ratelimit.Limit("export-user", 20, timedelta(hours=1))
_BATCH = 2_000


@dataclass(frozen=True, slots=True)
class ExportInfo:
    org_id: uuid.UUID
    filename: str


def start(db: Session, access: OrgAccess) -> ExportInfo:
    """Authorize and record an export; the archive itself is produced by :func:`stream_archive`."""
    access.require(Permission.MANAGE_SETTINGS)
    ratelimit.hit(db, EXPORTS_PER_ORG, str(access.org.id))
    caller = access.user.id if access.user is not None else access.actor.api_key_id
    ratelimit.hit(db, EXPORTS_PER_USER, str(caller))
    audit.record(
        db,
        access.actor,
        "org.exported",
        org_id=access.org.id,
        target_type="organization",
        target_id=access.org.id,
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return ExportInfo(org_id=access.org.id, filename=f"almanac-{access.org.slug}-{stamp}.zip")


class _Spool(io.RawIOBase):
    """A write-only, unseekable sink that hands written bytes to the response as they arrive."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, data: Buffer, /) -> int:
        view = memoryview(data)
        self._parts.append(view.tobytes())
        return view.nbytes

    def drain(self) -> bytes:
        out = b"".join(self._parts)
        self._parts.clear()
        return out


def stream_archive(org_id: uuid.UUID) -> Iterator[bytes]:
    """Yield the ZIP archive for ``org_id`` in chunks. Opens its own read-only database transaction."""
    spool = _Spool()
    with session_scope(DbContext(org_id=org_id)) as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True})
        with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name, header, rows in _files(db, org_id):
                with archive.open(name, mode="w", force_zip64=True) as member:
                    for chunk in csvsafe.iter_csv(header, rows):
                        member.write(chunk)
                        if data := spool.drain():
                            yield data
                if data := spool.drain():
                    yield data
    if data := spool.drain():
        yield data


def _stream(db: Session, query: Select[*tuple[Any, ...]]) -> Iterator[Sequence[object]]:
    yield from db.execute(query.execution_options(yield_per=_BATCH))


def _files(db: Session, org_id: uuid.UUID) -> Iterator[tuple[str, Sequence[str], Iterable[Sequence[object]]]]:
    yield (
        "organization.csv",
        (
            "id",
            "slug",
            "name",
            "plan",
            "billing_status",
            "plan_renews_at",
            "default_service_level",
            "default_lead_time_weeks",
            "default_review_period_weeks",
            "forecast_horizon_weeks",
            "currency",
            "created_at",
        ),
        _stream(
            db,
            select(
                Organization.id,
                Organization.slug,
                Organization.name,
                Organization.plan,
                Organization.billing_status,
                Organization.plan_renews_at,
                Organization.default_service_level,
                Organization.default_lead_time_weeks,
                Organization.default_review_period_weeks,
                Organization.forecast_horizon_weeks,
                Organization.currency,
                Organization.created_at,
            ).where(Organization.id == org_id),
        ),
    )
    yield (
        "members.csv",
        ("email", "name", "role", "joined"),
        _stream(
            db,
            select(User.email, User.display_name, Membership.role, Membership.created_at)
            .join(User, User.id == Membership.user_id)
            .where(Membership.org_id == org_id)
            .order_by(Membership.created_at, User.email),
        ),
    )
    yield (
        "skus.csv",
        (
            "sku",
            "name",
            "unit_cost",
            "lead_time_weeks",
            "review_period_weeks",
            "service_level",
            "on_hand",
            "on_order",
            "on_order_eta",
            "moq",
            "pack_size",
            "active",
            "created_at",
            "updated_at",
        ),
        _stream(
            db,
            select(
                Sku.code,
                Sku.name,
                Sku.unit_cost,
                Sku.lead_time_weeks,
                Sku.review_period_weeks,
                Sku.service_level,
                Sku.on_hand,
                Sku.on_order,
                Sku.on_order_eta,
                Sku.moq,
                Sku.pack_size,
                Sku.is_active,
                Sku.created_at,
                Sku.updated_at,
            )
            .where(Sku.org_id == org_id)
            .order_by(Sku.code),
        ),
    )
    yield (
        "demand_daily.csv",
        ("date", "sku", "quantity", "revenue", "stockout", "upload_id"),
        _stream(
            db,
            select(
                DemandDaily.day,
                Sku.code,
                DemandDaily.quantity,
                DemandDaily.revenue,
                DemandDaily.stockout,
                DemandDaily.upload_id,
            )
            .join(Sku, Sku.id == DemandDaily.sku_id)
            .where(DemandDaily.org_id == org_id)
            .order_by(Sku.code, DemandDaily.day),
        ),
    )
    yield (
        "uploads.csv",
        (
            "id",
            "kind",
            "filename",
            "status",
            "layout",
            "row_count",
            "size_bytes",
            "sha256",
            "date_from",
            "date_to",
            "error",
            "report",
            "uploaded_by",
            "created_at",
            "processed_at",
        ),
        _stream(
            db,
            select(
                Upload.id,
                Upload.kind,
                Upload.filename,
                Upload.status,
                Upload.layout,
                Upload.row_count,
                Upload.size_bytes,
                func.encode(Upload.content_sha256, "hex"),
                Upload.date_from,
                Upload.date_to,
                Upload.error,
                Upload.report,
                User.email,
                Upload.created_at,
                Upload.processed_at,
            )
            .outerjoin(User, User.id == Upload.created_by)
            .where(Upload.org_id == org_id)
            .order_by(Upload.created_at, Upload.id),
        ),
    )
    yield (
        "runs.csv",
        (
            "id",
            "status",
            "is_active",
            "stage",
            "n_series",
            "data_end",
            "engine_version",
            "data_fingerprint",
            "config",
            "report",
            "error",
            "requested_by",
            "created_at",
            "started_at",
            "finished_at",
        ),
        _stream(
            db,
            select(
                ForecastRun.id,
                ForecastRun.status,
                ForecastRun.is_active,
                ForecastRun.stage,
                ForecastRun.n_series,
                ForecastRun.data_end,
                ForecastRun.engine_version,
                ForecastRun.data_fingerprint,
                ForecastRun.config,
                ForecastRun.report,
                ForecastRun.error,
                User.email,
                ForecastRun.created_at,
                ForecastRun.started_at,
                ForecastRun.finished_at,
            )
            .outerjoin(User, User.id == ForecastRun.requested_by)
            .where(ForecastRun.org_id == org_id)
            .order_by(ForecastRun.created_at, ForecastRun.id),
        ),
    )
    active_run = db.scalar(
        select(ForecastRun.id).where(ForecastRun.org_id == org_id, ForecastRun.is_active.is_(True))
    )
    if active_run is not None:
        yield (
            "forecasts_active.csv",
            ("run_id", "sku", "step", "period", "mean", "quantiles"),
            _stream(
                db,
                select(
                    ForecastValue.run_id,
                    Sku.code,
                    ForecastValue.step,
                    ForecastValue.period,
                    ForecastValue.mean,
                    ForecastValue.quantiles,
                )
                .join(Sku, Sku.id == ForecastValue.sku_id)
                .where(ForecastValue.org_id == org_id, ForecastValue.run_id == active_run)
                .order_by(Sku.code, ForecastValue.step),
            ),
        )
        yield (
            "recommendations_active.csv",
            (
                "run_id",
                "sku",
                "name",
                "demand_class",
                "model",
                "order_qty",
                "order_value",
                "inventory_position",
                "projected_on_hand_at_arrival",
                "cover_demand_mean",
                "cover_demand_target",
                "stockout_probability",
                "stockout_probability_without_order",
                "stockout_probability_before_arrival",
                "expected_fill_rate",
                "target_quantile",
                "lead_time_weeks",
                "review_period_weeks",
                "details",
            ),
            _stream(
                db,
                select(
                    Recommendation.run_id,
                    Sku.code,
                    Sku.name,
                    RunSeries.demand_class,
                    RunSeries.model,
                    Recommendation.order_qty,
                    Recommendation.order_value,
                    Recommendation.inventory_position,
                    Recommendation.projected_on_hand_at_arrival,
                    Recommendation.cover_demand_mean,
                    Recommendation.cover_demand_target,
                    Recommendation.stockout_probability,
                    Recommendation.stockout_probability_without_order,
                    Recommendation.stockout_probability_before_arrival,
                    Recommendation.expected_fill_rate,
                    Recommendation.target_quantile,
                    Recommendation.lead_time_weeks,
                    Recommendation.review_period_weeks,
                    Recommendation.details,
                )
                .join(Sku, Sku.id == Recommendation.sku_id)
                .outerjoin(
                    RunSeries,
                    (RunSeries.run_id == Recommendation.run_id) & (RunSeries.sku_id == Recommendation.sku_id),
                )
                .where(Recommendation.org_id == org_id, Recommendation.run_id == active_run)
                .order_by(Sku.code),
            ),
        )
    yield (
        "audit_events.csv",
        (
            "created_at",
            "action",
            "actor_email",
            "actor_api_key_id",
            "target_type",
            "target_id",
            "ip_address",
            "details",
        ),
        _stream(
            db,
            select(
                AuditEvent.created_at,
                AuditEvent.action,
                User.email,
                AuditEvent.actor_api_key_id,
                AuditEvent.target_type,
                AuditEvent.target_id,
                AuditEvent.ip_address,
                AuditEvent.details,
            )
            .outerjoin(User, User.id == AuditEvent.actor_user_id)
            .where(AuditEvent.org_id == org_id)
            .order_by(AuditEvent.created_at, AuditEvent.id),
        ),
    )
