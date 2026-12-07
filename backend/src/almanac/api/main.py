"""ASGI entry point: ``uvicorn almanac.api.main:app``."""

from almanac.api.app import create_app

app = create_app()
