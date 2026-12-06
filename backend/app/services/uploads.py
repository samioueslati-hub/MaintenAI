"""Shared upload pipeline for every file the API accepts (equipment documents, request
attachments): sniff -> allowlist/signature check -> stream to storage with a size cap.

The caller holds no row lock while this runs (see document_service.upload) and must
delete ``StoredFile.key`` if anything fails afterwards."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import BinaryIO

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.file_types import SNIFF_BYTES, UnsupportedFile, detect, safe_file_name
from app.core.storage import Storage, TooLarge, new_document_key


class UnsupportedUpload(AppError):
    status, code = 415, "unsupported_file_type"


class UploadTooLarge(AppError):
    status, code = 413, "file_too_large"


class EmptyUpload(AppError):
    status, code, detail = 422, "empty_file", "The uploaded file is empty."


@dataclass(frozen=True, slots=True)
class StoredFile:
    key: str
    file_name: str
    content_type: str
    size: int


def store(storage: Storage, *, company_id: uuid.UUID, owner_id: uuid.UUID, file_name: str | None,
          source: BinaryIO) -> StoredFile:
    """Validates and stores one upload; nothing is stored when validation fails."""
    name = safe_file_name(file_name)
    head = source.read(SNIFF_BYTES)
    if not head:
        raise EmptyUpload()
    try:
        content_type = detect(name, head)
    except UnsupportedFile as exc:
        raise UnsupportedUpload(str(exc).capitalize() + ".") from None
    limit = get_settings().document_max_bytes
    key = new_document_key(company_id, owner_id)
    try:
        size = storage.put(key, source, max_bytes=limit, head=head)
    except TooLarge:
        raise UploadTooLarge(f"The file exceeds the {limit // (1024 * 1024)} MiB limit.") from None
    return StoredFile(key, name, content_type, size)
