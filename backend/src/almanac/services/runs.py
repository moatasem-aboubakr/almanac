"""Forecast runs: starting, listing, cancelling and activating them. The work itself happens in
:mod:`almanac.services.forecasting`, called by the worker."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, select, update
from sqlalchemy.orm import Session

from almanac.db.models import DemandDaily, ForecastRun, Sku
from almanac.engine.types import DEFAULT_QUANTILES
from almanac.errors import Conflict, InvalidInput, NotFound
from almanac.jobs import queue
from almanac.services import audit
from almanac.services.access import OrgAccess, Permission, check_limit, lock_org, month_start

BACKTEST_WINDOWS = 4
BACKTEST_STEP = 4
SAMPLE_PATHS = 1000
SEED = 20261207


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
    if not db.scalar(select(exists().where(DemandDaily.org_id == org.id))):
        raise InvalidInput("Upload sales history before starting a forecast.")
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
        db, "forecast_run", {"run_id": str(run.id)}, org_id=org.id, max_attempts=2, dedupe_key=f"run:{run.id}"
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
    if run.status == "queued":
        run.status = "cancelled"
        run.stage = "cancelled"
        run.finished_at = datetime.now(UTC)
    elif run.status == "running":
        run.cancel_requested = True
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
