"""Authentication endpoints. Thin: HTTP <-> auth_service translation and cookie handling."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.cookies import clear_auth_cookies, read_refresh_cookie, set_auth_cookies
from app.api.deps import (
    CSRF_HEADER,
    OriginChecked,
    Principal,
    SessionFactoryDep,
    UserDb,
    get_optional_principal,
)
from app.core.client_ip import client_ip
from app.core.config import get_settings
from app.core.errors import AppError, CsrfRejected, InvalidSession, error_responses, problem
from app.core.security import csrf_token_valid, hash_refresh_token
from app.schemas.auth import LoginRequest, LoginResponse, RegisterRequest, TokenResponse, UserRead
from app.services import auth_service
from app.services.auth_service import ClientInfo, IssuedTokens

router = APIRouter(prefix="/auth", tags=["auth"])

CsrfHeader = Annotated[str | None, Header(alias=CSRF_HEADER, description="CSRF token (see TokenResponse.csrf_token).")]


def _client(request: Request) -> ClientInfo:
    return ClientInfo(ip=client_ip(request), user_agent=request.headers.get("user-agent"))


def _token_body(issued: IssuedTokens, csrf: str) -> dict:
    return {
        "access_token": issued.access_token,
        "token_type": "bearer",
        "expires_in": get_settings().access_token_ttl_seconds,
        "expires_at": issued.access_expires_at,
        "csrf_token": csrf,
    }


def _error_clearing_cookies(exc: AppError) -> JSONResponse:
    response = problem(exc.status, exc.code, exc.detail, headers=exc.headers)
    clear_auth_cookies(response)
    return response


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=UserRead,
    dependencies=[OriginChecked],
    summary="Create a user account",
    description="Creates an account. Does not sign in. Rate-limited per client IP.",
    responses=error_responses(403, 409, 422, 429),
)
def register(body: RegisterRequest, request: Request, session_factory: SessionFactoryDep) -> UserRead:
    return auth_service.register(
        email=str(body.email), password=body.password.get_secret_value(), full_name=body.full_name,
        preferred_language=body.preferred_language, client=_client(request),
        session_factory=session_factory,
    )


@router.post(
    "/login",
    response_model=LoginResponse,
    dependencies=[OriginChecked],
    summary="Sign in",
    description=(
        "Verifies the credentials and starts a login session. Returns a short-lived access "
        "token; the refresh token is set as an HttpOnly cookie restricted to /api/v1/auth, "
        "with a CSRF cookie. Failures return one generic 401 regardless of the reason. "
        "Repeated failures per account and per IP cause temporary 429 responses."
    ),
    responses=error_responses(401, 403, 422, 429),
)
def login(body: LoginRequest, request: Request, response: Response,
          session_factory: SessionFactoryDep) -> dict:
    issued = auth_service.login(email=str(body.email), password=body.password.get_secret_value(),
                                client=_client(request), session_factory=session_factory)
    # Only reached after the session was committed.
    csrf = set_auth_cookies(response, issued.refresh_token, issued.refresh_hash)
    return {**_token_body(issued, csrf), "user": issued.user}


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[OriginChecked],
    summary="Rotate the refresh token",
    description=(
        "Requires the refresh cookie and the matching X-CSRF-Token header. Issues a new access "
        "token and a new refresh token (rotation). 409 refresh_conflict: the same token was used "
        "concurrently (e.g. two tabs) - retry once. Reusing an already-rotated token after the "
        "grace period revokes the whole session (401)."
    ),
    responses=error_responses(401, 403, 409),
)
def refresh(request: Request, response: Response, session_factory: SessionFactoryDep,
            csrf_header: CsrfHeader = None):
    raw = read_refresh_cookie(request)
    if raw is None:
        return _error_clearing_cookies(InvalidSession())
    if not csrf_token_valid(csrf_header, hash_refresh_token(raw)):
        raise CsrfRejected()
    try:
        issued = auth_service.refresh(refresh_token=raw, session_factory=session_factory)
    except InvalidSession as exc:
        return _error_clearing_cookies(exc)
    csrf = set_auth_cookies(response, issued.refresh_token, issued.refresh_hash)
    return _token_body(issued, csrf)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[OriginChecked],
    summary="Sign out of this session",
    description=(
        "Revokes the login session identified by the refresh cookie (requires X-CSRF-Token) "
        "and/or the bearer token, and clears the cookies. Idempotent."
    ),
    responses=error_responses(403),
)
def logout(request: Request, session_factory: SessionFactoryDep,
           principal: Annotated[Principal | None, Depends(get_optional_principal)],
           csrf_header: CsrfHeader = None) -> Response:
    raw = read_refresh_cookie(request)
    if raw is not None and not csrf_token_valid(csrf_header, hash_refresh_token(raw)):
        raise CsrfRejected()
    auth_service.logout(
        refresh_token=raw,
        user_id=principal.user_id if principal else None,
        session_id=principal.session_id if principal else None,
        session_factory=session_factory,
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_auth_cookies(response)
    return response


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sign out everywhere",
    description="Revokes every login session of the caller, including this one.",
    responses=error_responses(401),
)
def logout_all(db: UserDb) -> Response:
    auth_service.logout_all(db)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_auth_cookies(response)
    return response
