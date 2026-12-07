from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI

from tests.conftest import Database


@pytest.fixture
def app(clean_db: Database) -> Iterator[FastAPI]:
    from almanac.api.app import create_app

    yield create_app()
