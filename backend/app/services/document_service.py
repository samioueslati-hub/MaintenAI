"""Equipment documents: metadata in PostgreSQL, bytes in Storage.

Upload order: validate -> stream to storage -> insert metadata. If anything fails after
the bytes were written (including the final commit), the file is removed, so a failed
upload never leaves a document row without a file; see docs for the residual window."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.core.file_types import (
    SNIFF_BYTES,
    UnsupportedFile,
    content_type_for,
    detect,
    safe_file_name,
)
from app.core.storage import Storage, TooLarge, new_document_key
from app.db.tenant import TenantContext
from app.models import EquipmentDocument
from app.repositories import audit
from app.repositories import equipment as repo
from app.schemas.equipment import DocumentRead, DocumentUpdate
from app.services.equipment_service import EquipmentArchived, _load

logger = logging.getLogger("maintenai.documents")


class DocumentNotFound(NotFound):
    code = "document_not_found"
    detail = "The document was not found."


class UnsupportedDocument(AppError):
    status, code = 415, "unsupported_file_type"


class DocumentTooLarge(AppError):
    status, code = 413, "file_too_large"


class EmptyDocument(AppError):
    status, code, detail = 422, "empty_file", "The uploaded file is empty."


class ExtensionChange(AppError):
    status, code = 422, "file_extension_change"
    detail = ("A document's file extension cannot be changed: it must match the type checked "
              "at upload (e.g. a .txt file cannot be renamed to .html).")


def _read(doc: EquipmentDocument) -> DocumentRead:
    return DocumentRead(
        id=doc.id, equipment_id=doc.equipment_id, file_name=doc.file_name,
        content_type=doc.content_type, size_bytes=doc.size_bytes, document_type=doc.document_type,
        uploaded_by_membership_id=doc.uploaded_by_membership_id,
        created_at=doc.created_at, updated_at=doc.updated_at,
    )


def list_documents(db: Session, equipment_id: uuid.UUID) -> list[DocumentRead]:
    _load(db, equipment_id)
    return [_read(d) for d in repo.documents(db, equipment_id)]


def _document(db: Session, equipment_id: uuid.UUID, document_id: uuid.UUID) -> EquipmentDocument:
    _load(db, equipment_id)
    doc = repo.document(db, equipment_id, document_id)
    if doc is None:
        raise DocumentNotFound()
    return doc


def upload(db: Session, ctx: TenantContext, storage: Storage, *, equipment_id: uuid.UUID,
           file_name: str | None, source: BinaryIO, document_type: str, ip: str | None
           ) -> tuple[DocumentRead, str]:
    """Returns the document and its storage key (the caller deletes the key if the
    surrounding transaction fails to commit).

    The bytes are written *without* holding a lock on the equipment row, so a slow or
    large upload never blocks edits, archiving or other uploads of that equipment. The
    row is locked (FOR SHARE) only afterwards, re-checked, and kept locked until COMMIT
    so the equipment cannot be archived between the check and the insert."""
    equipment = _load(db, equipment_id)
    if equipment.archived_at is not None:
        raise EquipmentArchived()

    name = safe_file_name(file_name)
    head = source.read(SNIFF_BYTES)
    if not head:
        raise EmptyDocument()
    try:
        content_type = detect(name, head)
    except UnsupportedFile as exc:
        raise UnsupportedDocument(str(exc).capitalize() + ".") from None

    limit = get_settings().document_max_bytes
    key = new_document_key(ctx.company_id, equipment.id)
    try:
        size = storage.put(key, source, max_bytes=limit, head=head)
    except TooLarge:
        raise DocumentTooLarge(f"The file exceeds the {limit // (1024 * 1024)} MiB limit.") from None
    try:
        equipment = _load(db, equipment_id, for_share=True)
        if equipment.archived_at is not None:  # archived while the file was being written
            raise EquipmentArchived()
        doc = repo.add(db, EquipmentDocument(
            equipment_id=equipment.id, file_name=name, storage_key=key, content_type=content_type,
            size_bytes=size, document_type=document_type, uploaded_by_membership_id=ctx.membership_id,
        ))
        audit.record(db, action="equipment_document.uploaded", entity_type="equipment_document",
                     entity_id=doc.id, changes={"equipment_id": equipment.id, "file_name": name,
                                                "size_bytes": size}, ip_address=ip)
    except BaseException:
        storage.delete(key)
        raise
    return _read(doc), key


def update_document(db: Session, equipment_id: uuid.UUID, document_id: uuid.UUID,
                    data: DocumentUpdate, ip: str | None) -> DocumentRead:
    doc = _document(db, equipment_id, document_id)
    changes = {}
    for field in data.model_fields_set:
        value = safe_file_name(data.file_name) if field == "file_name" else getattr(data, field)
        if field == "file_name" and content_type_for(value) != doc.content_type:
            # The extension decides how the downloaded file is opened; it must stay the
            # type that was verified against the content at upload (jpg <-> jpeg is fine).
            raise ExtensionChange()
        if getattr(doc, field) != value:
            changes[field] = {"from": getattr(doc, field), "to": value}
            setattr(doc, field, value)
    if changes:
        repo.flush_refresh(db, doc)
        audit.record(db, action="equipment_document.updated", entity_type="equipment_document",
                     entity_id=doc.id, changes=changes, ip_address=ip)
    return _read(doc)


def delete_document(db: Session, equipment_id: uuid.UUID, document_id: uuid.UUID, ip: str | None) -> str:
    """Deletes the metadata and returns the storage key; the caller removes the bytes only
    after the transaction has committed."""
    doc = _document(db, equipment_id, document_id)
    key = doc.storage_key
    audit.record(db, action="equipment_document.deleted", entity_type="equipment_document",
                 entity_id=doc.id, changes={"equipment_id": equipment_id, "file_name": doc.file_name},
                 ip_address=ip)
    repo.delete(db, doc)
    return key


def open_document(db: Session, storage: Storage, equipment_id: uuid.UUID, document_id: uuid.UUID
                  ) -> tuple[DocumentRead, Iterator[bytes]]:
    doc = _document(db, equipment_id, document_id)
    try:
        chunks = storage.open(doc.storage_key)
    except FileNotFoundError:
        logger.error("document %s has no stored file", doc.id)
        raise DocumentNotFound("The document file is unavailable.", code="document_file_missing") from None
    return _read(doc), chunks
