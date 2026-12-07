"""Liveness, readiness and Prometheus metrics."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Header, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, Gauge, generate_latest
from sqlalchemy import text

from almanac.api.deps import DbDep, SettingsDep
from almanac.errors import PermissionDenied, ServiceUnavailable

router = APIRouter(tags=["operations"])


@router.get("/healthz", summary="Liveness: the process is up")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness: the database answers and the schema is migrated")
def readyz(db: DbDep) -> dict[str, str]:
    try:
        version = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    except Exception as exc:
        raise ServiceUnavailable("Database unavailable.") from exc
    if version is None:
        raise ServiceUnavailable("Database schema is not migrated.")
    return {"status": "ready", "schema": version}


@router.get("/metrics", include_in_schema=False)
def metrics(
    db: DbDep, settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> Response:
    """Request metrics of this process plus job-queue gauges read from the database at scrape time."""
    if settings.metrics_token is not None:
        expected = f"Bearer {settings.metrics_token.get_secret_value()}"
        if not authorization or not hmac.compare_digest(authorization, expected):
            raise PermissionDenied("Metrics require the metrics token.")
    rows = db.execute(
        text(
            """
            SELECT status, count(*), COALESCE(EXTRACT(EPOCH FROM now() - min(run_after)), 0)
            FROM jobs WHERE status IN ('queued', 'running', 'dead') GROUP BY status
            """
        )
    ).all()
    queue = CollectorRegistry()
    depth = Gauge("almanac_jobs", "Jobs by status", ["status"], registry=queue)
    oldest = Gauge("almanac_jobs_oldest_queued_seconds", "Age of the oldest queued job", registry=queue)
    for status in ("queued", "running", "dead"):
        depth.labels(status).set(0)
    for status, count, age in rows:
        depth.labels(status).set(count)
        if status == "queued":
            oldest.set(float(age))
    body = generate_latest(REGISTRY) + generate_latest(queue)
    return Response(body, media_type=CONTENT_TYPE_LATEST)
