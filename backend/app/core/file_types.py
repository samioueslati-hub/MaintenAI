"""Upload validation: allowlist by extension, verified against the file's signature.

The stored content type is derived here, never taken from the client. SVG, HTML and other
active formats are refused (stored XSS); files are always downloaded as attachments."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

SNIFF_BYTES = 16


@dataclass(frozen=True, slots=True)
class FileKind:
    content_type: str
    signatures: tuple[bytes, ...]  # empty: text format, checked for binary content instead


_ZIP = (b"PK\x03\x04",)
_OLE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)

ALLOWED: dict[str, FileKind] = {
    "pdf": FileKind("application/pdf", (b"%PDF-",)),
    "png": FileKind("image/png", (b"\x89PNG\r\n\x1a\n",)),
    "jpg": FileKind("image/jpeg", (b"\xff\xd8\xff",)),
    "jpeg": FileKind("image/jpeg", (b"\xff\xd8\xff",)),
    "webp": FileKind("image/webp", (b"RIFF",)),
    "txt": FileKind("text/plain; charset=utf-8", ()),
    "csv": FileKind("text/csv; charset=utf-8", ()),
    "docx": FileKind("application/vnd.openxmlformats-officedocument.wordprocessingml.document", _ZIP),
    "xlsx": FileKind("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _ZIP),
    "doc": FileKind("application/msword", _OLE),
    "xls": FileKind("application/vnd.ms-excel", _OLE),
}


class UnsupportedFile(ValueError):
    pass


def safe_file_name(name: str | None) -> str:
    """Display name only (never used as a path): last path segment, no control chars."""
    name = unicodedata.normalize("NFC", name or "")
    name = re.split(r"[\\/]", name)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip().strip(".")
    return name[:255] or "document"


def _extension(file_name: str) -> str:
    return file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""


def content_type_for(file_name: str) -> str | None:
    """The content type the name's extension stands for (None: not an allowed type)."""
    kind = ALLOWED.get(_extension(file_name))
    return kind.content_type if kind else None


def detect(file_name: str, head: bytes) -> str:
    """Returns the canonical content type or raises UnsupportedFile."""
    extension = _extension(file_name)
    kind = ALLOWED.get(extension)
    if kind is None:
        raise UnsupportedFile(f"file type .{extension or '?'} is not allowed")
    if kind.signatures:
        if not any(head.startswith(sig) for sig in kind.signatures):
            raise UnsupportedFile("file content does not match its extension")
        if extension == "webp" and head[8:12] != b"WEBP":
            raise UnsupportedFile("file content does not match its extension")
    elif b"\x00" in head:
        raise UnsupportedFile("text files must not contain binary data")
    return kind.content_type
