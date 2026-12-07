"""FastAPI application factory."""

from __future__ import annotations

import time
import uuid
from importlib.metadata import version as package_version
from pathlib import Path

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import Counter, Histogram
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from almanac.api.routes import register_routes
from almanac.config import Settings, get_settings
from almanac.errors import AppError
from almanac.logging_setup import configure_logging
from almanac.security.ratelimit import RateLimited

log = structlog.get_logger(__name__)

REQUESTS = Counter("almanac_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram(
    "almanac_http_request_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


_INTERNAL_ERROR = ("internal_error", "Something went wrong on our side.")

# Framework errors (no route, wrong method, ...) get the same envelope as the application's own errors.
_HTTP_ERRORS: dict[int, tuple[str, str]] = {
    400: ("bad_request", "The request could not be read."),
    401: ("unauthenticated", "Sign in to continue."),
    403: ("forbidden", "You do not have access to this."),
    404: ("not_found", "Not found."),
    405: ("method_not_allowed", "This method is not allowed here."),
    409: ("conflict", "The request conflicts with the current state."),
    429: ("rate_limited", "Too many attempts. Try again later."),
    503: ("unavailable", "The service is unavailable. Try again in a minute."),
}


def _error_response(
    status: int, code: str, message: str, request_id: str, details: dict[str, object] | None = None
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details or {}, "request_id": request_id}}
    return JSONResponse(body, status_code=status)


def _error(
    status: int, code: str, message: str, request: Request, details: dict[str, object] | None = None
) -> JSONResponse:
    return _error_response(status, code, message, request.state.request_id, details)


def _field_message(message: str) -> str:
    """Library validation text is written for developers; the messages users meet get product copy."""
    if message.startswith("value is not a valid email address"):
        return "Enter an email address you can receive mail at, like name@example.com."
    return message[:1].upper() + message[1:]


class RequestContextMiddleware:
    """Assigns a request ID, binds it to the logs, records metrics and adds security headers.

    Written as plain ASGI middleware so streaming responses pass through untouched.
    """

    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = (
            incoming if 8 <= len(incoming) <= 64 and incoming.replace("-", "").isalnum() else uuid.uuid4().hex
        )
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status_holder = {"status": 500}
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_holder["status"] = message["status"]
                headers = list(message.get("headers", []))
                headers += [
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"x-frame-options", b"DENY"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
                    (b"content-security-policy", _CSP.encode()),
                ]
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=63072000; includeSubDomains"))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            # The application's Exception handler runs in ServerErrorMiddleware, outside this middleware, so
            # its 500 would go out without the headers above. Send the 500 from here instead; the exception
            # is re-raised so that handler still logs it and the server and test clients still see it.
            if not response_started:
                await _error_response(500, *_INTERNAL_ERROR, request_id)(scope, receive, send_wrapper)
            raise
        finally:
            route = scope.get("route")
            template = getattr(route, "path", "unmatched")
            elapsed = time.perf_counter() - started
            REQUESTS.labels(scope["method"], template, str(status_holder["status"])).inc()
            LATENCY.labels(scope["method"], template).observe(elapsed)
            log.info(
                "http.request",
                method=scope["method"],
                route=template,
                status=status_holder["status"],
                ms=round(elapsed * 1000, 1),
            )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(level=settings.log_level, json_output=settings.log_json)
    app = FastAPI(
        title="Almanac API",
        version=package_version("almanac"),  # one version, from backend/pyproject.toml
        description="Probabilistic demand forecasting and replenishment planning.",
        docs_url="/api/docs" if settings.environment != "production" else None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, request, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {"field": ".".join(str(p) for p in err["loc"][1:]), "message": _field_message(err["msg"])}
            for err in exc.errors()
        ]
        return _error(422, "invalid_input", "Some fields are invalid.", request, {"fields": fields})

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        default = (
            _INTERNAL_ERROR if exc.status_code >= 500 else ("bad_request", "The request could not be read.")
        )
        code, message = _HTTP_ERRORS.get(exc.status_code, default)
        response = _error(exc.status_code, code, message, request)
        for name, value in (exc.headers or {}).items():
            response.headers[name] = value
        return response

    @app.exception_handler(RateLimited)
    async def _rate_limited(request: Request, exc: RateLimited) -> JSONResponse:
        response = _error(429, "rate_limited", "Too many attempts. Try again later.", request)
        response.headers["Retry-After"] = str(exc.retry_after)
        return response

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("http.unhandled_error", path=request.url.path)
        return _error(500, *_INTERNAL_ERROR, request)

    register_routes(app)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(RequestContextMiddleware, hsts=settings.cookie_secure)

    if settings.frontend_dist is not None:
        _mount_frontend(app, settings.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"
    if not index.is_file():
        raise RuntimeError(f"frontend build not found at {dist}")
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def _spa(path: str, request: Request) -> Response:
        if path.startswith("api/"):
            return _error(404, *_HTTP_ERRORS[404], request)
        candidate = (dist / path).resolve()
        if (
            path
            and candidate.is_file()
            and candidate.is_relative_to(dist.resolve())
            and candidate.parent == dist.resolve()
        ):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
