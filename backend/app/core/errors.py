"""Consistent error envelope: {"error": {"code", "message", "details"}}. No stack traces to clients."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("erp.errors")


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None,
                 headers: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}
        self.headers = headers


def not_found(what: str = "Resource") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found")


def forbidden(message: str = "Not allowed", code: str = "FORBIDDEN") -> AppError:
    return AppError(403, code, message)


def bad_request(code: str, message: str, details: dict | None = None) -> AppError:
    return AppError(400, code, message, details)


def unprocessable(code: str, message: str, details: dict | None = None) -> AppError:
    return AppError(422, code, message, details)


def conflict(code: str, message: str, details: dict | None = None) -> AppError:
    return AppError(409, code, message, details)


def envelope(status: int, code: str, message: str, details: Any = None, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "details": details or {}}},
                        headers=headers)


def _pg_error(exc: DBAPIError) -> tuple[int, str, str] | None:
    """Map PostgreSQL SQLSTATE to API errors (without leaking SQL)."""
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(getattr(orig, "__cause__", None), "sqlstate", None)
    cause = getattr(orig, "__cause__", None)
    msg = str(getattr(cause, "message", "") or "")
    if sqlstate == "23505":
        return 409, "DUPLICATE", "A record with the same key already exists"
    if sqlstate == "23503":
        return 422, "INVALID_REFERENCE", "A referenced record does not exist or is still in use"
    if sqlstate in ("23514", "23502", "22P02", "22003", "22007", "22008"):
        return 422, "CONSTRAINT_VIOLATION", msg or "Data violates a constraint"
    if sqlstate == "42501":
        return 403, "FORBIDDEN", "Row-level security denied this operation"
    if sqlstate == "P0001":   # RAISE EXCEPTION in triggers (business rules)
        return 422, "BUSINESS_RULE", msg or "Business rule violated"
    if sqlstate == "40001" or sqlstate == "40P01":
        return 409, "CONCURRENT_UPDATE", "Concurrent update, please retry"
    return None


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return envelope(exc.status, exc.code, exc.message, exc.details, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        fields = {}
        for e in exc.errors():
            loc = ".".join(str(p) for p in e.get("loc", ()) if p not in ("body",))
            fields[loc or "_"] = e.get("msg")
        return envelope(422, "VALIDATION_ERROR", "Request validation failed", {"fields": fields})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 401: "UNAUTHORIZED", 403: "FORBIDDEN",
                413: "FILE_TOO_LARGE"}.get(exc.status_code, "HTTP_ERROR")
        msg = exc.detail if isinstance(exc.detail, str) else "HTTP error"
        return envelope(exc.status_code, code, msg, headers=getattr(exc, "headers", None))

    @app.exception_handler(DBAPIError)
    async def _db(request: Request, exc: DBAPIError):
        mapped = _pg_error(exc)
        if mapped:
            return envelope(*mapped)
        log.exception("database error", extra={"path": request.url.path})
        return envelope(500, "INTERNAL_ERROR", "Internal server error")

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.exception("unhandled error", extra={"path": request.url.path})
        return envelope(500, "INTERNAL_ERROR", "Internal server error")
