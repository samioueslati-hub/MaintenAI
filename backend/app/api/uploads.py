"""HTTP side of file uploads and downloads, shared by every route that handles files.

* Body size: every multipart route is listed in ``UPLOAD_PATHS``; ``app.main`` gives
  those routes ``UPLOAD_MAX_BODY`` in :mod:`app.core.body_limit` (all other routes get the
  JSON limit). The exact per-file limit is enforced while streaming to storage.
* Downloads are always attachments with a sandboxing CSP (an uploaded file can never run
  in the API's origin)."""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import quote

from fastapi.responses import StreamingResponse

from app.core.config import get_settings

# Whole multipart body: the file plus part headers and boundaries.
UPLOAD_MAX_BODY = get_settings().document_max_bytes + 64 * 1024
UPLOAD_FORM_LIMITS = {"max_files": 1, "max_fields": 4, "max_part_size": 1024}
UPLOAD_PATHS = (
    r"/companies/[^/]+/equipment/[^/]+/documents",
    r"/companies/[^/]+/maintenance-requests/[^/]+/attachments",
)

DOWNLOAD_RESPONSES = {200: {"content": {"application/octet-stream": {}}, "description": "The file."}}


def attachment_response(file_name: str, content_type: str | None, size: int | None,
                        chunks: Iterator[bytes]) -> StreamingResponse:
    ascii_name = file_name.encode("ascii", "ignore").decode().replace('"', "") or "document"
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file_name)}",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
    }
    if size is not None:
        headers["Content-Length"] = str(size)
    return StreamingResponse(chunks, media_type=content_type or "application/octet-stream", headers=headers)
