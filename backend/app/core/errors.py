"""Error model: every error response is RFC 9457 ``application/problem+json``.

    {"type": "about:blank", "title": "Forbidden", "status": 403,
     "detail": "...", "code": "company_access_denied", "errors": [...]}

``code`` is stable and machine-readable; ``detail`` is human readable and never contains
internal information.
"""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Any

import psycopg.errors as pg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.db.session import CrossTenantWriteError
from app.db.tenant import PermissionDenied, TenantAccessDenied

logger = logging.getLogger("maintenai.errors")

PROBLEM_JSON = "application/problem+json"


class AppError(Exception):
    status: int = 400
    code: str = "bad_request"
    detail: str = "The request could not be processed."
    headers: dict[str, str] | None = None

    def __init__(self, detail: str | None = None, *, code: str | None = None,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(detail or self.detail)
        if detail:
            self.detail = detail
        if code:
            self.code = code
        if headers:
            self.headers = headers


class NotAuthenticated(AppError):
    status, code, detail = 401, "not_authenticated", "Authentication is required."
    headers = {"WWW-Authenticate": 'Bearer realm="maintenai"'}


class InvalidCredentials(AppError):
    status, code, detail = 401, "invalid_credentials", "Invalid e-mail or password."
    headers = {"WWW-Authenticate": 'Bearer realm="maintenai"'}


class InvalidSession(AppError):
    status, code, detail = 401, "invalid_session", "The session is no longer valid. Please sign in again."
    headers = {"WWW-Authenticate": 'Bearer realm="maintenai", error="invalid_token"'}


class Forbidden(AppError):
    status, code, detail = 403, "forbidden", "You are not allowed to perform this action."


class CsrfRejected(AppError):
    status, code, detail = 403, "csrf_rejected", "The request failed cross-site request forgery checks."


class NotFound(AppError):
    status, code, detail = 404, "not_found", "The requested resource was not found."


class Conflict(AppError):
    status, code, detail = 409, "conflict", "The request conflicts with the current state."


class TooManyAttempts(AppError):
    status, code, detail = 429, "too_many_attempts", "Too many attempts. Please try again later."

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(headers={"Retry-After": str(max(1, retry_after_seconds))})


def problem(status: int, code: str, detail: str, *, errors: list[dict[str, Any]] | None = None,
            headers: dict[str, str] | None = None) -> JSONResponse:
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "detail": detail,
        "code": code,
    }
    if errors:
        body["errors"] = errors
    response = JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=headers)
    response.headers["Cache-Control"] = "no-store"
    return response


# SQLSTATE -> (status, code, detail). Integrity problems surface as client errors with a
# generic message; RLS / privilege violations mean a lower layer caught something the API
# should have prevented, so they are logged loudly.
_DB_ERRORS: list[tuple[type[pg.Error], int, str, str]] = [
    (pg.UniqueViolation, 409, "already_exists", "A resource with the same unique value already exists."),
    (pg.ExclusionViolation, 409, "conflict", "The request conflicts with an existing record."),
    (pg.ForeignKeyViolation, 409, "reference_error", "A referenced resource does not exist or is still in use."),
    (pg.RestrictViolation, 409, "reference_error", "The resource is still referenced by other records."),
    (pg.CheckViolation, 422, "constraint_violation", "The request violates a data constraint."),
    (pg.NotNullViolation, 422, "constraint_violation", "A required value is missing."),
    (pg.InvalidParameterValue, 422, "invalid_value", "A value is not valid (e.g. unknown time zone)."),
    (pg.InvalidTextRepresentation, 422, "invalid_value", "A value has an invalid format."),
    (pg.InsufficientPrivilege, 403, "forbidden", "You are not allowed to perform this action."),
]


# Constraints whose violation is a meaningful business rule, reported specifically.
_NAMED_CONSTRAINTS: dict[str, tuple[int, str, str]] = {
    "company_requires_admin": (409, "last_admin",
                               "The company must keep at least one active Company Administrator."),
    "uq_roles_company_id_name_lower": (409, "role_name_taken", "A role with this name already exists."),
    "uq_company_invitations_pending_email": (409, "invitation_pending",
                                             "A pending invitation for this e-mail already exists."),
    "uq_departments_active_name": (409, "department_name_taken",
                                   "An active department with this name already exists."),
    "uq_equipment_categories_active_name": (409, "category_name_taken",
                                            "An active category with this name already exists."),
    "uq_equipment_company_id_asset_code_lower": (409, "asset_code_taken",
                                                 "Another equipment item already uses this asset code."),
    "uq_spare_parts_company_id_part_number_lower": (409, "part_number_taken",
                                                    "Another spare part already uses this part number."),
    "ck_spare_parts_stock_not_negative": (409, "insufficient_stock",
                                          "Not enough stock for this movement."),
    "ex_equipment_downtime_events_no_overlap": (409, "downtime_overlap",
                                                "This downtime overlaps another event of the same equipment."),
}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return problem(exc.status, exc.code, exc.detail, headers=exc.headers)

    @app.exception_handler(TenantAccessDenied)
    async def _tenant_denied(request: Request, exc: TenantAccessDenied) -> JSONResponse:
        return problem(403, "company_access_denied", "You do not have access to this company.")

    @app.exception_handler(PermissionDenied)
    async def _permission_denied(request: Request, exc: PermissionDenied) -> JSONResponse:
        return problem(403, "permission_denied", f"This action requires the '{exc.permission}' permission.")

    @app.exception_handler(CrossTenantWriteError)
    async def _cross_tenant(request: Request, exc: CrossTenantWriteError) -> JSONResponse:
        logger.warning("cross-tenant write blocked on %s %s", request.method, request.url.path)
        return problem(403, "forbidden", "You are not allowed to perform this action.")

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return problem(422, "validation_error", "The request is invalid.", errors=errors)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed",
                413: "request_too_large"}.get(exc.status_code, "http_error")
        detail = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
        return problem(exc.status_code, code, detail, headers=getattr(exc, "headers", None))

    @app.exception_handler(DBAPIError)
    async def _database(request: Request, exc: DBAPIError) -> JSONResponse:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint in _NAMED_CONSTRAINTS:
            status, code, detail = _NAMED_CONSTRAINTS[constraint]
            return problem(status, code, detail)
        for error_type, status, code, detail in _DB_ERRORS:
            if isinstance(exc.orig, error_type):
                if status == 403:
                    logger.warning("database privilege/RLS violation on %s %s: %s",
                                   request.method, request.url.path, exc.orig)
                return problem(status, code, detail)
        logger.exception("unhandled database error on %s %s", request.method, request.url.path)
        return problem(500, "internal_error", "An unexpected error occurred.")

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return problem(500, "internal_error", "An unexpected error occurred.")


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI ``responses=`` entries documenting problem+json errors."""
    from app.schemas.errors import Problem

    descriptions = {
        400: "Malformed request (e.g. an invalid multipart body or too many parts).",
        401: "Not authenticated, or the session is no longer valid.",
        403: "Forbidden: no access to the company, missing permission, or CSRF check failed.",
        404: "Not found.",
        409: "Conflict with the current state (e.g. duplicate value).",
        422: "Validation error.",
        413: "The request body or the uploaded file is too large.",
        415: "The file type is not allowed or does not match its content.",
        429: "Too many attempts; see the Retry-After header.",
    }
    return {
        status: {"model": Problem, "description": descriptions[status],
                 "content": {PROBLEM_JSON: {}}}
        for status in statuses
    }
