"""HTTP routes. Each module owns one area of the API."""

from fastapi import FastAPI

from almanac.api.routes import auth, health, orgs


def register_routes(app: FastAPI) -> None:
    for module in (health, auth, orgs):
        app.include_router(module.router)
