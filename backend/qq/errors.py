"""The response envelope and error handling shared by both APIs.

Every JSON response is {"success": true, "data": ...} or
{"success": false, "error": {"code", "message", "details"}}. Messages are safe to show to users:
unexpected errors never leak driver text, SQL or stack traces.
"""
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("qq")


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: Any = None,
                 headers: dict[str, str] | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.details, self.headers = code, message, status, details, headers


def unauthorized(message: str = "Please sign in.", code: str = "UNAUTHORIZED") -> AppError:
    return AppError(code, message, 401)


def forbidden(message: str = "You don't have permission to do that.", code: str = "FORBIDDEN",
              details: Any = None) -> AppError:
    return AppError(code, message, 403, details)


def not_found(what: str = "Record") -> AppError:
    return AppError("NOT_FOUND", f"{what} not found.", 404)


def conflict(message: str, code: str = "CONFLICT", details: Any = None) -> AppError:
    return AppError(code, message, 409, details)


class DatabaseUnavailable(AppError):
    """A customer keeps this showroom's database, and it can't be reached. Other showrooms are not affected."""

    def __init__(self):
        super().__init__("SHOWROOM_DATABASE_UNAVAILABLE",
                         "Your showroom's own database isn't answering, so nothing can be opened or saved right now. "
                         "Please try again in a minute. If it goes on, tell whoever looks after the database.", 503,
                         headers={"Retry-After": "30"})


def ok(data: Any = None) -> dict:
    return {"success": True, "data": data}


def _error_body(code: str, message: str, details: Any = None) -> dict:
    return {"success": False, "error": {"code": code, "message": message, "details": details}}


_HTTP_CODES = {400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND",
               405: "BAD_REQUEST", 409: "CONFLICT", 429: "RATE_LIMITED"}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(_error_body(exc.code, exc.message, exc.details), exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        details = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
                   for e in exc.errors()]
        return JSONResponse(_error_body("VALIDATION_ERROR", "Some fields are invalid.", details), 422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = _HTTP_CODES.get(exc.status_code, "BAD_REQUEST" if exc.status_code < 500 else "INTERNAL_ERROR")
        message = exc.detail if isinstance(exc.detail, str) and exc.status_code < 500 else "Request failed."
        return JSONResponse(_error_body(code, message), exc.status_code)

    @app.exception_handler(DBAPIError)
    async def _database(request: Request, exc: DBAPIError):
        if not exc.connection_invalidated:
            return await _unexpected(request, exc)
        log.warning("Lost the database connection on %s %s", request.method, request.url.path)
        return JSONResponse(_error_body("DATABASE_UNAVAILABLE", "The connection to the database was lost. Check "
                                        "whether your last change was saved, then try again."), 503)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(_error_body("INTERNAL_ERROR", "Something went wrong. Please try again."), 500)
