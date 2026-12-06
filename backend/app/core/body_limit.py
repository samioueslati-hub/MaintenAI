"""Request body size limits, enforced before and while the body is read.

* A declared ``Content-Length`` above the limit is refused at once (413), unread.
* Otherwise the bytes are counted as they arrive and reading stops at the limit (this also
  covers chunked bodies), so FastAPI never parses or spools more than the limit.

Every endpoint gets ``default`` (JSON bodies); routes that accept uploads get a larger
limit through ``overrides`` (method + path pattern). Errors are problem+json with code
``request_too_large``. (FastAPI's own ``max_body_size`` answers in plain text and replaces
any response, including a 401, when ``Content-Length`` is too large, hence this module.)"""

from __future__ import annotations

import re
from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import problem

CODE = "request_too_large"
DETAIL = "The request body is too large."


class RequestTooLarge(HTTPException):
    """An HTTPException so FastAPI re-raises it from body parsing unchanged (other errors
    become a generic 400) and the API's handler renders it as problem+json."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail=DETAIL)


class BodyLimit:
    def __init__(self, app: ASGIApp, default: int,
                 overrides: Iterable[tuple[str, re.Pattern[str], int]] = ()) -> None:
        self.app = app
        self.default = default
        self.overrides = tuple(overrides)

    def limit_for(self, method: str, path: str) -> int:
        for override_method, pattern, limit in self.overrides:
            if method == override_method and pattern.fullmatch(path):
                return limit
        return self.default

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.limit_for(scope["method"], scope["path"])
        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            try:
                too_large = int(declared) > limit
            except ValueError:
                response = problem(400, "invalid_content_length", "The Content-Length header is invalid.")
                await response(scope, receive, send)
                return
            if too_large:
                await problem(413, CODE, DETAIL)(scope, receive, send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise RequestTooLarge()
            return message

        await self.app(scope, limited_receive, send)
