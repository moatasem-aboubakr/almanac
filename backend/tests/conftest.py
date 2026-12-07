"""Test fixtures. Tests run against a real PostgreSQL 16 with the production migrations applied.

The schema is created by the owner role, and the application connects as ``almanac_app``, exactly as in
production, so row-level security is exercised by every test. Set ``ALMANAC_TEST_ADMIN_URL`` to use an
existing server (CI does); otherwise a throwaway server is started with the ``pgserver`` package.
"""

from __future__ import annotations

import base64
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from sqlalchemy import create_engine, text

APP_PASSWORD = "app-test-password"  # local throwaway database only
TEST_DB = "almanac_test"


@dataclass(frozen=True)
class Database:
    admin_url: str
    app_url: str


def _with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return parts._replace(path=f"/{database}").geturl()


def _app_url(admin_url: str) -> str:
    parts = urlsplit(admin_url)
    netloc = re.sub(r"^[^@]*@", "", parts.netloc)
    return parts._replace(netloc=f"almanac_app:{APP_PASSWORD}@{netloc}").geturl()


@pytest.fixture(scope="session")
def database() -> Iterator[Database]:
    server = None
    base_url = os.environ.get("ALMANAC_TEST_ADMIN_URL")
    if base_url is None:
        import pgserver

        data_dir = Path(tempfile.mkdtemp(prefix="almanac-pg-"))
        server = pgserver.get_server(data_dir, cleanup_mode="delete")
        socket_dir = urlsplit(server.get_uri()).query.removeprefix("host=")
        base_url = f"postgresql+psycopg://postgres@/postgres?host={socket_dir}"

    root = create_engine(base_url, isolation_level="AUTOCOMMIT")
    with root.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {TEST_DB}"))
    root.dispose()

    admin_url = _with_database(base_url, TEST_DB)
    os.environ["ALMANAC_DATABASE_ADMIN_URL"] = admin_url
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"ALTER ROLE almanac_app LOGIN PASSWORD '{APP_PASSWORD}'"))
    admin.dispose()
    yield Database(admin_url=admin_url, app_url=_app_url(admin_url))
    if server is not None:
        server.cleanup()


@pytest.fixture(scope="session")
def configured(database: Database, tmp_path_factory: pytest.TempPathFactory) -> Database:
    os.environ.update(
        {
            "ALMANAC_ENVIRONMENT": "test",
            "ALMANAC_DATABASE_URL": database.app_url,
            "ALMANAC_SECRET_KEY": "test-secret-key-0123456789abcdefghijklmnop",
            "ALMANAC_ENCRYPTION_KEY": base64.b64encode(b"k" * 32).decode(),
            "ALMANAC_COOKIE_SECURE": "false",
            "ALMANAC_MAIL_BACKEND": "console",
            "ALMANAC_STORAGE_DIR": str(tmp_path_factory.mktemp("storage")),
            "ALMANAC_LOG_JSON": "false",
            "ALMANAC_LOG_LEVEL": "WARNING",
            "ALMANAC_ALLOWED_HOSTS": '["testserver", "localhost"]',
            "ALMANAC_PUBLIC_URL": "http://localhost:8000",
        }
    )
    from almanac.config import get_settings
    from almanac.db.session import get_engine, get_sessionmaker

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    return database


@pytest.fixture
def clean_db(configured: Database) -> Database:
    """Empty every table (as the owner) before the test; the schema stays."""
    admin = create_engine(configured.admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
            )
        ).scalars()
        connection.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
    admin.dispose()
    from almanac.mail import _console

    _console.outbox.clear()
    return configured


@pytest.fixture
def admin_engine(configured: Database) -> Iterator[object]:
    engine = create_engine(configured.admin_url)
    yield engine
    engine.dispose()
