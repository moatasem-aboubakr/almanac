"""Command-line entry points: ``almanac-api``, ``almanac-worker`` and ``almanac-migrate``."""

from __future__ import annotations

import argparse
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import structlog

from almanac.config import get_settings
from almanac.logging_setup import configure_logging

log = structlog.get_logger(__name__)

MAINTENANCE_INTERVAL_SECONDS = 15 * 60


def serve_api() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "almanac.api.main:app",
        host=os.environ.get("ALMANAC_HOST", "0.0.0.0"),  # noqa: S104 - binds inside the container
        port=int(os.environ.get("ALMANAC_PORT", "8000")),
        workers=int(os.environ.get("ALMANAC_WEB_CONCURRENCY", "2")),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("ALMANAC_FORWARDED_ALLOW_IPS", "127.0.0.1"),
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=20,
        server_header=False,
        date_header=True,
        log_level=settings.log_level.lower(),
    )


def run_worker() -> None:
    from almanac.db.session import get_engine, session_scope
    from almanac.jobs import queue
    from almanac.jobs.handlers import build_handlers
    from almanac.jobs.worker import Worker

    settings = get_settings()
    configure_logging(level=settings.log_level, json_output=settings.log_json)
    worker = Worker(
        get_engine(),
        build_handlers(settings),
        lease_seconds=settings.job_lease_seconds,
        poll_seconds=settings.worker_poll_seconds,
    )
    worker.install_signal_handlers()
    last_scheduled = 0.0
    while not worker.stop_event.is_set():
        if time.monotonic() - last_scheduled >= MAINTENANCE_INTERVAL_SECONDS:
            bucket = int(datetime.now(UTC).timestamp()) // MAINTENANCE_INTERVAL_SECONDS
            with session_scope() as db:
                queue.enqueue(db, "maintenance", {}, dedupe_key=f"maintenance:{bucket}")
            last_scheduled = time.monotonic()
        if not worker.run_once():
            worker.stop_event.wait(worker.poll_seconds)
    log.info("worker.stopped", worker=worker.name)


def migrate() -> None:
    from alembic import command
    from alembic.config import Config

    # An installed (non-editable) package has no source tree around it; the image points here instead.
    source_tree_ini = Path(__file__).resolve().parents[2] / "alembic.ini"
    config = Config(os.environ.get("ALMANAC_ALEMBIC_CONFIG", str(source_tree_ini)))
    command.upgrade(config, "head")


def main() -> None:
    parser = argparse.ArgumentParser(prog="almanac")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("api", help="serve the HTTP API")
    sub.add_parser("worker", help="run a background worker")
    sub.add_parser("migrate", help="apply database migrations")
    args = parser.parse_args()
    {"api": serve_api, "worker": run_worker, "migrate": migrate}[args.command]()
