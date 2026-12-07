"""Forecast runs: starting, listing, cancelling and activating them. The work itself happens in
:mod:`almanac.services.forecasting`, called by the worker."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pandas as pd
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.orm import Session

from almanac.db.models import DemandDaily, ForecastRun, Job, Sku, Upload
from almanac.engine.calendar import complete_weeks, coverage_gaps
from almanac.engine.types import DEFAULT_QUANTILES
from almanac.errors import Conflict, InvalidInput, NotFound
from almanac.jobs import queue
from almanac.services import audit
from almanac.services.access import OrgAccess, Permission, check_limit, lock_org, month_start

BACKTEST_WINDOWS = 4
BACKTEST_STEP = 4
SAMPLE_PATHS = 1000
SEED = 20261207
FORECAST_JOB = "forecast_run"
TOLERATED_GAP_DAYS = 6
"""Days between sales uploads that no upload covers are counted as days without sales. A longer gap could
hide whole weeks of real demand, so it blocks forecasting until it is uploaded (see
:func:`sales_coverage`)."""


@dataclass(frozen=True, slots=True)
class SalesCoverage:
    """The calendar days the organization's completed sales uploads cover."""

    start: date
    end: date
    gaps: list[tuple[date, date]]
    """Days between ``start`` and ``end`` that no upload covers, as inclusive spans, oldest first."""

    @property
    def blocking_gaps(self) -> list[tuple[date, date]]:
        return [(a, b) for a, b in self.gaps if (b - a).days + 1 > TOLERATED_GAP_DAYS]


def sales_coverage(db: Session, org_id: uuid.UUID) -> SalesCoverage | None:
    """Union of the date ranges of the organization's completed sales uploads; None without any."""
    rows = db.execute(
        select(Upload.date_from, Upload.date_to).where(
            Upload.org_id == org_id, Upload.kind == "sales", Upload.status == "completed"
        )
    )
    ranges = [(start, end) for start, end in rows if start is not None and end is not None]
    if not ranges:
        return None
    return SalesCoverage(
        start=min(a for a, _ in ranges), end=max(b for _, b in ranges), gaps=coverage_gaps(ranges)
    )


def describe_gaps(gaps: Sequence[tuple[date, date]]) -> str:
    spans = [a.isoformat() if a == b else f"{a.isoformat()} to {b.isoformat()}" for a, b in gaps[:5]]
    more = f" and {len(gaps) - 5} more" if len(gaps) > 5 else ""
    return "; ".join(spans) + more


def gap_message(gaps: Sequence[tuple[date, date]]) -> str:
    return (
        f"No sales upload covers {describe_gaps(gaps)}. Upload the sales for those dates (a file with zero "
        "quantities if nothing sold) so the gap is not read as weeks without demand, then start the forecast."
    )


def complete_week_count(coverage: SalesCoverage) -> int:
    """Complete Monday-to-Sunday weeks between the first and last covered day (0 when there are none)."""
    try:
        first, last = complete_weeks(pd.Timestamp(coverage.start), pd.Timestamp(coverage.end))
    except ValueError:
        return 0
    return (last - first).days // 7 + 1


def start(
    db: Session, access: OrgAccess, *, horizon_weeks: int | None = None, service_level: Decimal | None = None
) -> ForecastRun:
    access.require(Permission.WRITE_DATA)
    org = access.org
    horizon = horizon_weeks or org.forecast_horizon_weeks
    if not 4 <= horizon <= 26:
        raise InvalidInput("The horizon must be 4 to 26 weeks.", details={"field": "horizon_weeks"})
    level = service_level if service_level is not None else org.default_service_level
    if not Decimal("0.5") <= level <= Decimal("0.999"):
        raise InvalidInput(
            "The service level must be between 50% and 99.9%.", details={"field": "service_level"}
        )
    coverage = sales_coverage(db, org.id)
    if coverage is None or not db.scalar(select(exists().where(DemandDaily.org_id == org.id))):
        raise InvalidInput("Upload sales history before starting a forecast.")
    if coverage.blocking_gaps:
        raise InvalidInput(gap_message(coverage.blocking_gaps))
    weeks = complete_week_count(coverage)
    if weeks <= horizon:
        raise InvalidInput(
            f"The sales history covers {weeks} complete weeks; a {horizon}-week forecast needs at least "
            f"{horizon + 1} to be tested. Choose a shorter horizon or upload more history.",
            details={"field": "horizon_weeks"},
        )
    lock_org(db, org.id)
    busy = db.scalar(
        select(func.count())
        .select_from(ForecastRun)
        .where(ForecastRun.org_id == org.id, ForecastRun.status.in_(("queued", "running")))
    )
    if busy:
        raise Conflict("A forecast is already queued or running. Wait for it to finish or cancel it.")
    runs_this_month = db.scalar(
        select(func.count())
        .select_from(ForecastRun)
        .where(ForecastRun.org_id == org.id, ForecastRun.created_at >= month_start())
    )
    check_limit(
        access, int(runs_this_month or 0), 1, limit=access.limits.runs_per_month, what="forecast runs a month"
    )
    skus_with_demand = db.scalar(
        select(func.count(func.distinct(DemandDaily.sku_id)))
        .join(Sku, Sku.id == DemandDaily.sku_id)
        .where(DemandDaily.org_id == org.id, Sku.is_active)
    )
    check_limit(access, 0, int(skus_with_demand or 0), limit=access.limits.max_skus, what="SKUs")

    config: dict[str, Any] = {
        "horizon": horizon,
        "quantiles": list(DEFAULT_QUANTILES),
        "service_level": float(level),
        "lead_time_weeks_default": org.default_lead_time_weeks,
        "review_period_weeks_default": org.default_review_period_weeks,
        "lost_sales": True,
        "backtest_windows": BACKTEST_WINDOWS,
        "backtest_step": BACKTEST_STEP,
        "n_sample_paths": SAMPLE_PATHS,
        "seed": SEED,
    }
    run = ForecastRun(
        id=uuid.uuid4(),
        org_id=org.id,
        status="queued",
        progress=0.0,
        stage="queued",
        config=config,
        requested_by=access.user.id if access.user else None,
        api_key_id=access.api_key.id if access.api_key else None,
    )
    db.add(run)
    db.flush()
    queue.enqueue(
        db, FORECAST_JOB, {"run_id": str(run.id)}, org_id=org.id, max_attempts=2, dedupe_key=_job_key(run.id)
    )
    audit.record(db, access.actor, "run.created", org_id=org.id, target_type="forecast_run", target_id=run.id)
    return run


def list_runs(db: Session, access: OrgAccess, *, page: int, page_size: int) -> tuple[list[ForecastRun], int]:
    access.require(Permission.READ)
    base = select(ForecastRun).where(ForecastRun.org_id == access.org.id)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = db.scalars(
        base.order_by(ForecastRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return list(rows), total


def get(db: Session, access: OrgAccess, run_id: uuid.UUID) -> ForecastRun:
    access.require(Permission.READ)
    run = db.get(ForecastRun, run_id)
    if run is None or run.org_id != access.org.id:
        raise NotFound("Forecast run not found.")
    return run


def active(db: Session, access: OrgAccess) -> ForecastRun | None:
    return db.scalar(select(ForecastRun).where(ForecastRun.org_id == access.org.id, ForecastRun.is_active))


def cancel(db: Session, access: OrgAccess, run_id: uuid.UUID) -> ForecastRun:
    access.require(Permission.WRITE_DATA)
    run = db.scalar(
        select(ForecastRun)
        .where(ForecastRun.id == run_id, ForecastRun.org_id == access.org.id)
        .with_for_update()
    )
    if run is None:
        raise NotFound("Forecast run not found.")
    if run.status in ("queued", "running"):
        # The flag also stops a worker that claims the run later, or one whose save is in flight.
        run.cancel_requested = True
        if run.status == "queued" or not _job_is_live(db, run.id):
            # Nothing is working on it (a running run whose job died stays running otherwise).
            run.status = "cancelled"
            run.stage = "cancelled"
            run.finished_at = datetime.now(UTC)
    else:
        raise Conflict(f"A {run.status} run cannot be cancelled.")
    audit.record(
        db,
        access.actor,
        "run.cancel_requested",
        org_id=access.org.id,
        target_type="forecast_run",
        target_id=run.id,
    )
    return run


def activate(db: Session, access: OrgAccess, run_id: uuid.UUID) -> ForecastRun:
    """Make a succeeded run the one whose forecasts and recommendations the product shows."""
    access.require(Permission.WRITE_DATA)
    run = get(db, access, run_id)
    if run.status != "succeeded":
        raise Conflict("Only a succeeded run can be made active.")
    if not run.is_active:
        set_active(db, access.org.id, run.id)
        audit.record(
            db,
            access.actor,
            "run.activated",
            org_id=access.org.id,
            target_type="forecast_run",
            target_id=run.id,
        )
    db.refresh(run)
    return run


def set_active(db: Session, org_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """Switch the active run inside the caller's transaction (the partial unique index allows one)."""
    db.execute(
        update(ForecastRun).where(ForecastRun.org_id == org_id, ForecastRun.is_active).values(is_active=False)
    )
    db.flush()
    db.execute(update(ForecastRun).where(ForecastRun.id == run_id).values(is_active=True))


def _job_key(run_id: uuid.UUID) -> str:
    return f"run:{run_id}"


def _job_is_live(db: Session, run_id: uuid.UUID) -> bool:
    """Whether a worker is working on the run's job or will pick it up: the job is queued, or running with
    a valid lease, or running with an expired lease but attempts left (it is then claimed again)."""
    return bool(
        db.scalar(
            select(
                exists().where(
                    Job.kind == FORECAST_JOB,
                    Job.dedupe_key == _job_key(run_id),
                    or_(
                        Job.status == "queued",
                        (Job.status == "running")
                        & or_(Job.locked_until >= func.now(), Job.attempts < Job.max_attempts),
                    ),
                )
            )
        )
    )
