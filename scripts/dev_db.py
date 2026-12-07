"""Local PostgreSQL 16 for development, from the pgserver package (a backend dev dependency). No Docker.

    make dev-db        start the server, apply migrations, write var/dev.env
    make dev-db-stop   stop the server

The server keeps running after this script exits; its data lives in var/postgres. It listens on a Unix
socket only and trusts every local connection, so it belongs on a developer machine and nowhere else.

var/dev.env holds the settings ``make api`` and ``make worker`` load. The secret and encryption keys are
generated on the first run and kept afterwards, so sessions and two-factor secrets survive a restart.
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import shlex
from pathlib import Path
from urllib.parse import quote, urlsplit

import psycopg
from pgserver.postgres_server import get_server
from psycopg import sql

from almanac.cli import migrate

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / "var"
PGDATA = VAR / "postgres"
ENV_FILE = VAR / "dev.env"
DATABASE = "almanac"
APP_ROLE = "almanac_app"


def start() -> None:
    VAR.mkdir(exist_ok=True)
    server = get_server(PGDATA, cleanup_mode=None)
    socket_dir = urlsplit(server.get_uri()).query.removeprefix("host=")

    with psycopg.connect(host=socket_dir, user="postgres", dbname="postgres", autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DATABASE,)).fetchone()
        if exists is None:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE)))

    host = quote(socket_dir)
    admin_url = f"postgresql+psycopg://postgres@/{DATABASE}?host={host}"
    os.environ["ALMANAC_DATABASE_ADMIN_URL"] = admin_url
    migrate()

    app_password = secrets.token_hex(24)
    with psycopg.connect(host=socket_dir, user="postgres", dbname=DATABASE, autocommit=True) as conn:
        conn.execute(
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(APP_ROLE), sql.Literal(app_password)
            )
        )

    previous = _read_env(ENV_FILE)
    settings = {
        "ALMANAC_ENVIRONMENT": "development",
        "ALMANAC_DATABASE_URL": f"postgresql+psycopg://{APP_ROLE}:{app_password}@/{DATABASE}?host={host}",
        "ALMANAC_DATABASE_ADMIN_URL": admin_url,
        "ALMANAC_SECRET_KEY": previous.get("ALMANAC_SECRET_KEY") or secrets.token_hex(32),
        "ALMANAC_ENCRYPTION_KEY": previous.get("ALMANAC_ENCRYPTION_KEY")
        or base64.b64encode(secrets.token_bytes(32)).decode(),
        "ALMANAC_PUBLIC_URL": "http://localhost:5173",
        "ALMANAC_COOKIE_SECURE": "false",
        "ALMANAC_MAIL_BACKEND": "console",
        "ALMANAC_STORAGE_DIR": str(VAR / "storage"),
        "ALMANAC_LOG_JSON": "false",
        "ALMANAC_WEB_CONCURRENCY": "1",
    }
    _write_env(ENV_FILE, settings)

    print(f"PostgreSQL is running: data in {PGDATA}, socket in {socket_dir}")
    print(f"  owner (migrations): {admin_url}")
    print(f"  application:        postgresql+psycopg://{APP_ROLE}:***@/{DATABASE}?host={host}")
    print(f"Settings written to {ENV_FILE.relative_to(ROOT)}; make api / make worker load them.")
    print("In a shell:")
    print(f"  set -a; . {shlex.quote(str(ENV_FILE))}; set +a")


def stop() -> None:
    if not (PGDATA / "postmaster.pid").is_file():
        print(f"No server is running on {PGDATA}")
        return
    get_server(PGDATA, cleanup_mode="stop").cleanup()
    print("PostgreSQL stopped")


def _read_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            key, _, value = shlex.split(line)[0].partition("=")
            values[key] = value
    return values


def _write_env(path: Path, values: dict[str, str]) -> None:
    lines = ["# Written by scripts/dev_db.py for local development only."]
    lines += [f"{key}={shlex.quote(value)}" for key, value in values.items()]
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as out:
        out.write("\n".join(lines) + "\n")
    path.chmod(0o600)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--stop", action="store_true", help="stop the local server")
    if parser.parse_args().stop:
        stop()
    else:
        start()


if __name__ == "__main__":
    main()
