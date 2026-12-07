"""HTTP routes. Each module owns one area of the API."""

from fastapi import FastAPI

from almanac.api.routes import auth, billing, exports, health, insights, orgs, runs, uploads


def register_routes(app: FastAPI) -> None:
    for module in (health, auth, orgs, runs, insights, billing, exports, uploads):
        app.include_router(module.router)
