"""Forecast runs."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from almanac.api.deps import DbDep, OrgDep
from almanac.db.models import ForecastRun
from almanac.services import runs
from almanac.services.insights import run_summary

router = APIRouter(prefix="/api/v1/orgs/{slug}/runs", tags=["forecast runs"])


class RunIn(BaseModel):
    horizon_weeks: Annotated[int, Field(ge=4, le=26)] | None = None
    service_level: Annotated[Decimal, Field(ge=Decimal("0.5"), le=Decimal("0.999"))] | None = None


class RunOut(BaseModel):
    id: uuid.UUID
    status: str
    progress: float
    stage: str | None
    is_active: bool
    n_series: int | None
    data_end: date | None
    config: dict[str, Any]
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    summary: dict[str, Any] | None


class RunDetailOut(RunOut):
    report: dict[str, Any] | None


class RunPage(BaseModel):
    items: list[RunOut]
    total: int
    page: int
    page_size: int


def _out(run: ForecastRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "status": run.status,
        "progress": run.progress,
        "stage": run.stage,
        "is_active": run.is_active,
        "n_series": run.n_series,
        "data_end": run.data_end,
        "config": run.config,
        "error": run.error,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "summary": run_summary(run.report),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def start_run(body: RunIn, db: DbDep, access: OrgDep) -> RunOut:
    run = runs.start(db, access, horizon_weeks=body.horizon_weeks, service_level=body.service_level)
    db.commit()
    db.refresh(run)
    return RunOut(**_out(run))


@router.get("")
def list_runs(
    db: DbDep,
    access: OrgDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 25,
) -> RunPage:
    items, total = runs.list_runs(db, access, page=page, page_size=page_size)
    return RunPage(items=[RunOut(**_out(r)) for r in items], total=total, page=page, page_size=page_size)


@router.get("/{run_id}")
def get_run(run_id: uuid.UUID, db: DbDep, access: OrgDep) -> RunDetailOut:
    run = runs.get(db, access, run_id)
    return RunDetailOut(**_out(run), report=run.report)


@router.post("/{run_id}/cancel")
def cancel_run(run_id: uuid.UUID, db: DbDep, access: OrgDep) -> RunOut:
    run = runs.cancel(db, access, run_id)
    db.commit()
    return RunOut(**_out(run))


@router.post("/{run_id}/activate")
def activate_run(run_id: uuid.UUID, db: DbDep, access: OrgDep) -> RunOut:
    run = runs.activate(db, access, run_id)
    db.commit()
    return RunOut(**_out(run))
