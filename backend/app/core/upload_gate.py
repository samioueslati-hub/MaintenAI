"""Rejects anonymous multipart uploads before their body is read.

FastAPI parses ``multipart/form-data`` bodies (spooling files to disk) *before* it runs
any dependency, so the login and permission checks would only run after the whole upload
had been received. This middleware checks the access token's signature and expiry first
- a pure CPU check, no database - so an anonymous client cannot make the server read and
store a body at all. Revocation, membership and permissions are still checked by the
endpoint's dependencies; the body size is capped by the route's ``max_body_size``."""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import AppError, InvalidSession, NotAuthenticated, problem
from app.core.security import InvalidTokenError, decode_access_token


def _token_error(authorization: str | None) -> AppError | None:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return NotAuthenticated()
    try:
        decode_access_token(token.strip())
    except InvalidTokenError:
        return InvalidSession()
    return None


class UploadAuthGate:
    def __init__(self, app: ASGIApp, path_prefix: str) -> None:
        self.app = app
        self.path_prefix = path_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(self.path_prefix):
            headers = Headers(scope=scope)
            if headers.get("content-type", "").lower().lstrip().startswith("multipart/"):
                error = _token_error(headers.get("authorization"))
                if error is not None:
                    response = problem(error.status, error.code, error.detail, headers=error.headers)
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)
