"""Alembic environment. Migrations run as the schema owner, never as the application role.

The URL comes from ``ALMANAC_DATABASE_ADMIN_URL`` (falling back to ``ALMANAC_DATABASE_URL``) so that
running migrations does not require the application's secrets.
"""

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from almanac.db.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _url() -> str:
    url = os.environ.get("ALMANAC_DATABASE_ADMIN_URL") or os.environ.get("ALMANAC_DATABASE_URL")
    if not url:
        raise RuntimeError("set ALMANAC_DATABASE_ADMIN_URL to run migrations")
    return url


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=Base.metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
