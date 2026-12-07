"""Migrations on a throwaway database: the full upgrade and downgrade path, drift between the models and
the migrations, expand-then-contract compatibility and the readiness check against the head revision."""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from almanac.api.routes.health import code_revisions, readyz
from almanac.config import alembic_config_path
from almanac.errors import ServiceUnavailable
from tests.conftest import Database

pytestmark = pytest.mark.db

SCRATCH_DB = "almanac_migrations"


@pytest.fixture
def scratch_url(database: Database, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """An empty database next to the test database; migrations run against it as the owner."""
    root = create_engine(
        urlsplit(database.admin_url)._replace(path="/postgres").geturl(), isolation_level="AUTOCOMMIT"
    )
    with root.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {SCRATCH_DB}"))
    url = urlsplit(database.admin_url)._replace(path=f"/{SCRATCH_DB}").geturl()
    monkeypatch.setenv("ALMANAC_DATABASE_ADMIN_URL", url)
    yield url
    with root.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)"))
    root.dispose()


def _config() -> Config:
    return Config(str(alembic_config_path()))


def _revision(url: str) -> str | None:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    finally:
        engine.dispose()


def test_upgrade_downgrade_to_base_and_upgrade_again(scratch_url: str) -> None:
    config = _config()
    head = ScriptDirectory.from_config(config).get_current_head()
    command.upgrade(config, "head")
    assert _revision(scratch_url) == head
    command.downgrade(config, "base")
    assert _revision(scratch_url) is None
    engine = create_engine(scratch_url)
    with engine.connect() as connection:
        leftovers = (
            connection.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
                )
            )
            .scalars()
            .all()
        )
        policies = connection.execute(text("SELECT count(*) FROM pg_policies")).scalar_one()
    engine.dispose()
    assert (leftovers, policies) == ([], 0)
    command.upgrade(config, "head")
    assert _revision(scratch_url) == head


def test_models_match_the_migrations(scratch_url: str) -> None:
    """``alembic check``: autogenerate against the migrated schema finds nothing to add or change."""
    config = _config()
    command.upgrade(config, "head")
    command.check(config)


def test_columns_added_by_0004_keep_a_default_for_the_previous_release(scratch_url: str) -> None:
    """The previous image inserts recommendations without these columns; NOT NULL without a default would
    fail every one of its forecast runs during an upgrade or after an image-only rollback."""
    command.upgrade(_config(), "head")
    engine = create_engine(scratch_url)
    with engine.connect() as connection:
        defaults = dict(
            connection.execute(
                text(
                    "SELECT column_name, column_default FROM information_schema.columns "
                    "WHERE table_name = 'recommendations' AND column_name IN "
                    "('stockout_probability_without_order', 'stockout_probability_before_arrival')"
                )
            ).all()
        )
    engine.dispose()
    assert len(defaults) == 2
    assert all(default is not None for default in defaults.values()), defaults


def test_readiness_requires_the_head_revision_or_a_newer_one(scratch_url: str) -> None:
    config = _config()
    head, known = code_revisions()
    assert head == ScriptDirectory.from_config(config).get_current_head()
    previous = ScriptDirectory.from_config(config).get_revision(head).down_revision
    assert isinstance(previous, str)
    assert previous in known
    engine = create_engine(scratch_url)
    try:
        with Session(engine) as db, pytest.raises(ServiceUnavailable, match="not migrated"):
            readyz(db)

        command.upgrade(config, previous)
        with (
            Session(engine) as db,
            pytest.raises(ServiceUnavailable, match="older than this release") as caught,
        ):
            readyz(db)
        assert caught.value.details == {"schema": previous, "expected": head}

        command.upgrade(config, "head")
        with Session(engine) as db:
            assert readyz(db) == {"status": "ready", "schema": head, "expected": head}

        # A newer release migrated ahead of this one (expand-then-contract): this instance keeps serving.
        with engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num = '9999_from_a_newer_release'"))
        with Session(engine) as db:
            assert readyz(db)["status"] == "ready"
    finally:
        engine.dispose()
