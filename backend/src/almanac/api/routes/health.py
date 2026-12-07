"""Liveness, readiness and Prometheus metrics."""

from __future__ import annotations

import hmac
import os
from collections.abc import Iterator, Sequence
from functools import lru_cache
from typing import Annotated, Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Header, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.multiprocess import MultiProcessCollector
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from almanac.api.deps import DbDep, SettingsDep
from almanac.config import alembic_config_path
from almanac.errors import PermissionDenied, ServiceUnavailable

router = APIRouter(tags=["operations"])


@router.get("/healthz", summary="Liveness: the process is up")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@lru_cache(maxsize=1)
def code_revisions() -> tuple[str, frozenset[str]]:
    """The head migration this release expects, and every revision it knows."""
    script = ScriptDirectory.from_config(Config(str(alembic_config_path())))
    head = script.get_current_head()
    if head is None:
        raise RuntimeError("the migration directory has no revisions")
    return head, frozenset(revision.revision for revision in script.walk_revisions())


@router.get("/readyz", summary="Readiness: the database answers and holds this release's schema")
def readyz(db: DbDep) -> dict[str, str]:
    """Ready when the database is at this release's head revision or past it.

    A revision this release does not know comes from a newer release's migration. Migrations are
    expand-then-contract, so this release keeps working against it (and keeps serving while a new
    release rolls out); only a schema older than this release's head makes the instance unready."""
    head, known = code_revisions()
    try:
        version = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    except ProgrammingError as exc:
        if getattr(exc.orig, "sqlstate", None) == "42P01":  # undefined_table: never migrated
            raise ServiceUnavailable("Database schema is not migrated.") from exc
        raise ServiceUnavailable("Database unavailable.") from exc
    except Exception as exc:
        raise ServiceUnavailable("Database unavailable.") from exc
    if version is None:
        raise ServiceUnavailable("Database schema is not migrated.")
    if version != head and version in known:
        raise ServiceUnavailable(
            "Database schema is older than this release; run almanac-migrate.",
            details={"schema": version, "expected": head},
        )
    return {"status": "ready", "schema": version, "expected": head}


def request_metrics() -> bytes:
    """HTTP request metrics of every API process in this container.

    With several uvicorn processes (``ALMANAC_WEB_CONCURRENCY`` > 1), ``almanac-api`` sets
    ``PROMETHEUS_MULTIPROC_DIR`` before they start, each process writes its counters there, and a scrape
    adds them up; otherwise each scrape would see only the process that accepted it."""
    directory = os.environ.get("PROMETHEUS_MULTIPROC_DIR")
    if not directory:
        return generate_latest(REGISTRY)
    registry = CollectorRegistry()
    MultiProcessCollector(registry, path=directory)  # type: ignore[no-untyped-call]
    return generate_latest(registry)


class _QueueCollector:
    """Job-queue gauges from one database read; plain metric families, so nothing is written to the
    multiprocess directory."""

    def __init__(self, rows: Sequence[Any]) -> None:
        self.rows = rows

    def collect(self) -> Iterator[Metric]:
        depth = GaugeMetricFamily("almanac_jobs", "Jobs by status", labels=["status"])
        counts = {"queued": 0.0, "running": 0.0, "dead": 0.0}
        oldest = 0.0
        for status, count, age in self.rows:
            counts[status] = float(count)
            if status == "queued":
                oldest = float(age)
        for status, count in counts.items():
            depth.add_metric([status], count)
        yield depth
        yield GaugeMetricFamily(
            "almanac_jobs_oldest_queued_seconds", "Age of the oldest queued job", value=oldest
        )


@router.get("/metrics", include_in_schema=False)
def metrics(
    db: DbDep, settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> Response:
    """Request metrics of the API processes plus job-queue gauges read from the database at scrape time."""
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
    queue.register(_QueueCollector(rows))
    body = request_metrics() + generate_latest(queue)
    return Response(body, media_type=CONTENT_TYPE_LATEST)
