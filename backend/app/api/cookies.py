"""Refresh and CSRF cookies.

* Refresh cookie: HttpOnly (never readable by JavaScript), Secure (``__Secure-`` prefix),
  SameSite=Strict, Path restricted to the auth endpoints so it is not sent anywhere else.
* CSRF cookie: readable by the frontend, ``__Host-`` prefix (Secure, Path=/, no Domain, so
  a sibling subdomain cannot plant it), SameSite=Strict. Its value is an HMAC of the
  current refresh-token hash; it is useless without the refresh cookie and vice versa.
"""

from __future__ import annotations

from fastapi import Request, Response

from app.core.config import get_settings
from app.core.security import csrf_token_for


def set_auth_cookies(response: Response, refresh_token: str, refresh_hash: str) -> str:
    s = get_settings()
    csrf = csrf_token_for(refresh_hash)
    response.set_cookie(
        s.refresh_cookie_name, refresh_token, max_age=s.refresh_idle_ttl_seconds,
        path=s.auth_path, secure=s.cookie_secure, httponly=True, samesite="strict",
    )
    response.set_cookie(
        s.csrf_cookie_name, csrf, max_age=s.refresh_idle_ttl_seconds,
        path="/", secure=s.cookie_secure, httponly=False, samesite="strict",
    )
    return csrf


def clear_auth_cookies(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(s.refresh_cookie_name, path=s.auth_path, secure=s.cookie_secure,
                           httponly=True, samesite="strict")
    response.delete_cookie(s.csrf_cookie_name, path="/", secure=s.cookie_secure,
                           httponly=False, samesite="strict")


def read_refresh_cookie(request: Request) -> str | None:
    value = request.cookies.get(get_settings().refresh_cookie_name)
    return value if value and len(value) <= 256 else None
