"""Errors raised by services. The API layer turns each into a JSON response with its status and code;
anything else becomes a 500 that reveals nothing but a request ID."""

from __future__ import annotations

from typing import Any, ClassVar


class AppError(Exception):
    status: ClassVar[int] = 400
    code: ClassVar[str] = "bad_request"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class Unauthenticated(AppError):
    status = 401
    code = "unauthenticated"


class MfaRequired(AppError):
    status = 401
    code = "mfa_required"


class PermissionDenied(AppError):
    status = 403
    code = "forbidden"


class EmailNotVerified(AppError):
    status = 403
    code = "email_not_verified"


class PlanLimitExceeded(AppError):
    status = 403
    code = "plan_limit"


class NotFound(AppError):
    status = 404
    code = "not_found"


class Conflict(AppError):
    status = 409
    code = "conflict"


class InvalidInput(AppError):
    status = 422
    code = "invalid_input"


class ServiceUnavailable(AppError):
    status = 503
    code = "unavailable"
