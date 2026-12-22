"""Domain exceptions and consistent API error envelope."""

from typing import Any

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse


class CodePilotError(Exception):
    """Base domain exception."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "internal_error"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(CodePilotError):
    status_code = status.HTTP_404_NOT_FOUND
    error_code = "not_found"


class ValidationError(CodePilotError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    error_code = "validation_error"


class ConflictError(CodePilotError):
    status_code = status.HTTP_409_CONFLICT
    error_code = "conflict"


class AuthenticationError(CodePilotError):
    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "authentication_failed"


class AuthorizationError(CodePilotError):
    status_code = status.HTTP_403_FORBIDDEN
    error_code = "forbidden"


class RateLimitError(CodePilotError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "rate_limit_exceeded"


class SecurityViolationError(CodePilotError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "security_violation"


class StateTransitionError(CodePilotError):
    status_code = status.HTTP_409_CONFLICT
    error_code = "invalid_state_transition"


class BudgetExceededError(CodePilotError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "budget_exceeded"


async def codepilot_exception_handler(_request: Request, exc: CodePilotError) -> JSONResponse:
    """Serialize CodePilotError into a consistent error envelope without leaking internals."""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.error_code,
                "message": exc.message,
                "details": exc.details,
            }
        },
    )


async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    """Serialize FastAPI HTTPException consistently."""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": f"http_{exc.status_code}",
                "message": str(exc.detail),
                "details": {},
            }
        },
    )
