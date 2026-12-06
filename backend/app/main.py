"""ASGI application factory: ``uvicorn app.main:app``."""

from __future__ import annotations

import re

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import CSRF_HEADER
from app.api.uploads import UPLOAD_MAX_BODY, UPLOAD_PATHS
from app.api.v1.router import api_router
from app.core.body_limit import BodyLimit
from app.core.config import Environment, Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.upload_gate import UploadAuthGate

DESCRIPTION = """
MaintenAI CMMS API.

* **Authentication**: `POST /auth/login` returns a short-lived bearer access token; the
  refresh token lives in an HttpOnly cookie and is rotated by `POST /auth/refresh`
  (requires the `X-CSRF-Token` header).
* **Tenancy**: company-scoped endpoints live under `/companies/{company_id}/...`. The
  membership is verified on every request; RLS enforces it again in PostgreSQL.
* **Errors**: `application/problem+json` (RFC 9457) with a stable `code` field.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()
    production = s.environment is Environment.PRODUCTION
    app = FastAPI(
        title="MaintenAI API",
        version="0.2.1",
        description=DESCRIPTION,
        openapi_url=None if production else f"{s.api_prefix}/openapi.json",
        docs_url=None if production else f"{s.api_prefix}/docs",
        redoc_url=None,
    )

    install_error_handlers(app)
    app.include_router(api_router, prefix=s.api_prefix)

    # Innermost user middleware: its 401 still gets security and CORS headers.
    app.add_middleware(UploadAuthGate, path_prefix=s.api_prefix)
    # Outside the gate: an oversized body is refused before anything else looks at it.
    app.add_middleware(BodyLimit, default=s.max_request_bytes,
                       overrides=[("POST", re.compile(re.escape(s.api_prefix) + path), UPLOAD_MAX_BODY)
                                  for path in UPLOAD_PATHS])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith(s.api_prefix) and not request.url.path.endswith("/docs"):
            headers.setdefault("Cache-Control", "no-store")
        if production:
            headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        return response

    # Added last = outermost, so preflight requests and error responses get CORS headers.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origins,  # explicit list; wildcards rejected by Settings
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", CSRF_HEADER],
        max_age=600,
    )
    return app


app = create_app()
