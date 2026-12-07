from __future__ import annotations

import pytest
from fastapi import FastAPI

from tests.conftest import Database


@pytest.fixture
def app(clean_db: Database) -> FastAPI:
    from almanac.api.app import create_app

    return create_app()
