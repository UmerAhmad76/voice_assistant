"""Error contract: stable codes, one JSON envelope, 4xx (caller) vs 5xx (system) split."""
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import trace_id_var

logger = logging.getLogger("app.errors")


def error_body(code: str, message: str, details: Any = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details, "trace_id": trace_id_var.get()}}


class AppError(Exception):
    """Base for every error we raise on purpose. `code` is a stable contract: clients branch on it."""
    status_code = 500
    code = "INTERNAL_ERROR"

    def __init__(self, message: str, *, details: Any = None, code: str | None = None,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        self.headers = headers  # e.g. WWW-Authenticate on 401, Retry-After on 429
        if code:
            self.code = code


class BadRequestError(AppError):
    status_code, code = 400, "BAD_REQUEST"


class NotFoundError(AppError):
    status_code, code = 404, "NOT_FOUND"


class ConflictError(AppError):
    status_code, code = 409, "CONFLICT"


class UnauthorizedError(AppError):
    status_code, code = 401, "UNAUTHORIZED"


class ForbiddenError(AppError):
    status_code, code = 403, "FORBIDDEN"


class PayloadTooLargeError(AppError):
    status_code, code = 413, "PAYLOAD_TOO_LARGE"


class RateLimitedError(AppError):
    status_code, code = 429, "TOO_MANY_REQUESTS"


_HTTP_CODES = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 413: "PAYLOAD_TOO_LARGE"}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        # Caller's fault is not our error: only 5xx logs at ERROR (with stack).
        if exc.status_code >= 500:
            logger.error("request.failed", extra={"fields": {"code": exc.code}}, exc_info=exc)
        return JSONResponse(status_code=exc.status_code, headers=exc.headers,
                            content=error_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Report where/what was wrong, never echo the submitted values (they may be secrets or PII).
        details = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse(status_code=400, content=error_body("VALIDATION_ERROR", "Request validation failed", details))

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(status_code=exc.status_code, content=error_body(code, str(exc.detail)),
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(OperationalError)
    async def _db_down(request: Request, exc: OperationalError) -> JSONResponse:
        # DB unreachable / timed out: system's fault, retryable by the client; internals stay in the log.
        logger.error("db.unavailable", extra={"fields": {"path": request.url.path}}, exc_info=exc)
        return JSONResponse(status_code=503, content=error_body("DATABASE_UNAVAILABLE", "Service temporarily unavailable"))
