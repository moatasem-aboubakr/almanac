"""Throwaway Almanac stack for the Playwright end-to-end tests (frontend/e2e). No Docker.

    ALMANAC_ENVIRONMENT=test E2E_OUTBOX=/tmp/outbox.json uv run python ../scripts/e2e_server.py

Starts a private PostgreSQL 16 (pgserver) in a temporary directory, applies the migrations, gives the
``almanac_app`` role a random password, then serves the API and the built web app (frontend/dist) on
http://127.0.0.1:8771 with a background worker in the same process. Everything is deleted on exit
(SIGINT or SIGTERM; also when the parent process, normally the Playwright runner, goes away).

Mail uses the console backend. Every message is also written, as a JSON list of ``{to, subject, text}``,
to the file named by ``E2E_OUTBOX``; the tests read verification and invitation links from it. Nothing is
exposed over HTTP for this.

It refuses to run unless ``ALMANAC_ENVIRONMENT`` is ``development`` or ``test``: the settings it uses
(console mail, insecure cookies, generated keys) are for a developer machine or CI only.

Optional environment: ``E2E_PORT`` (default 8771), ``ALMANAC_FRONTEND_DIST`` (default frontend/dist),
``ALMANAC_FORECAST_THREADS`` (default 1).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import signal
import sys
import tempfile
import threading
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn
from urllib.parse import quote, urlsplit

import psycopg
import uvicorn
from pgserver.postgres_server import get_server
from psycopg import sql

from almanac import mail
from almanac.api.app import create_app
from almanac.cli import migrate
from almanac.config import get_settings
from almanac.db.session import get_engine
from almanac.jobs.handlers import build_dead_hooks, build_handlers
from almanac.jobs.worker import Worker

ROOT = Path(__file__).resolve().parents[1]
DATABASE = "almanac_e2e"
APP_ROLE = "almanac_app"
ALLOWED_ENVIRONMENTS = ("development", "test")


class FileOutbox(list[Any]):
    """The console mailer's outbox, mirrored to a JSON file after every message (atomically)."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.lock = threading.Lock()
        self._write()

    def append(self, email: Any) -> None:
        with self.lock:
            super().append(email)
            self._write()

    def _write(self) -> None:
        messages = [{"to": m.to, "subject": m.subject, "text": m.text} for m in self]
        partial = self.path.with_name(f".{self.path.name}.partial")
        partial.write_text(json.dumps(messages, indent=1))
        partial.replace(self.path)


def _fail(message: str) -> NoReturn:
    print(f"e2e_server: {message}", file=sys.stderr)
    raise SystemExit(2)


def _create_database(socket_dir: str) -> tuple[str, str]:
    """Create the database, migrate it and enable the application role; return (admin URL, app URL)."""
    with psycopg.connect(host=socket_dir, user="postgres", dbname="postgres", autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE)))
    host = quote(socket_dir)
    admin_url = f"postgresql+psycopg://postgres@/{DATABASE}?host={host}"
    os.environ["ALMANAC_DATABASE_ADMIN_URL"] = admin_url
    migrate()
    password = secrets.token_hex(24)
    with psycopg.connect(host=socket_dir, user="postgres", dbname=DATABASE, autocommit=True) as conn:
        conn.execute(
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(APP_ROLE), sql.Literal(password))
        )
    return admin_url, f"postgresql+psycopg://{APP_ROLE}:{password}@/{DATABASE}?host={host}"


def _serve(port: int, outbox: Path) -> None:
    settings = get_settings()
    mail._console.outbox = FileOutbox(outbox)

    worker = Worker(
        get_engine(),
        build_handlers(settings),
        lease_seconds=settings.job_lease_seconds,
        poll_seconds=settings.worker_poll_seconds,
        on_dead=build_dead_hooks(settings),
    )
    worker_thread = threading.Thread(target=worker.run, name="e2e-worker", daemon=True)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )

    parent = os.getppid()

    def watch_parent() -> None:
        # Shut down when the process that started us (the Playwright runner) exits without stopping us.
        while not worker.stop_event.wait(1.0):
            if os.getppid() != parent:
                server.should_exit = True
                return

    worker_thread.start()
    threading.Thread(target=watch_parent, name="e2e-parent-watch", daemon=True).start()
    print(f"e2e_server: serving http://127.0.0.1:{port} (outbox {outbox})", flush=True)
    try:
        server.run()
    finally:
        worker.stop_event.set()
        worker_thread.join(timeout=30)
        get_engine().dispose()


def main() -> None:
    environment = os.environ.get("ALMANAC_ENVIRONMENT")
    if environment not in ALLOWED_ENVIRONMENTS:
        _fail(f"refusing to run with ALMANAC_ENVIRONMENT={environment!r}; set it to development or test")
    outbox_name = os.environ.get("E2E_OUTBOX")
    if not outbox_name:
        _fail("set E2E_OUTBOX to the file that receives sent mail (JSON)")
    outbox = Path(outbox_name).resolve()
    outbox.parent.mkdir(parents=True, exist_ok=True)
    port = int(os.environ.get("E2E_PORT", "8771"))
    dist = Path(os.environ.get("ALMANAC_FRONTEND_DIST", str(ROOT / "frontend" / "dist"))).resolve()
    if not (dist / "index.html").is_file():
        _fail(f"no web app build at {dist}; run `npm run build` in frontend/ first")

    # SIGTERM (how Playwright stops its web server) unwinds like Ctrl-C until uvicorn installs its own
    # handler, so the database is removed even if we are stopped while starting.
    def _interrupt(signum: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _interrupt)

    workdir = Path(tempfile.mkdtemp(prefix="almanac-e2e-"))
    try:
        with get_server(workdir / "pg", cleanup_mode="delete") as server:
            socket_dir = urlsplit(server.get_uri()).query.removeprefix("host=")
            _, app_url = _create_database(socket_dir)
            os.environ.update(
                {
                    "ALMANAC_DATABASE_URL": app_url,
                    "ALMANAC_SECRET_KEY": secrets.token_hex(32),
                    "ALMANAC_ENCRYPTION_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
                    "ALMANAC_PUBLIC_URL": f"http://127.0.0.1:{port}",
                    "ALMANAC_ALLOWED_HOSTS": '["127.0.0.1", "localhost"]',
                    "ALMANAC_COOKIE_SECURE": "false",
                    "ALMANAC_MAIL_BACKEND": "console",
                    "ALMANAC_STORAGE_DIR": str(workdir / "storage"),
                    "ALMANAC_FRONTEND_DIST": str(dist),
                    "ALMANAC_LOG_JSON": "false",
                    "ALMANAC_LOG_LEVEL": os.environ.get("ALMANAC_LOG_LEVEL", "WARNING"),
                    "ALMANAC_WORKER_POLL_SECONDS": "0.25",
                    "ALMANAC_FORECAST_THREADS": os.environ.get("ALMANAC_FORECAST_THREADS", "1"),
                }
            )
            _serve(port, outbox)
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        print("e2e_server: stopped and removed the database", flush=True)


if __name__ == "__main__":
    main()
