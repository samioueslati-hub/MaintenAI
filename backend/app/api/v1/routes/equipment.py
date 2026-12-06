"""Equipment register, QR codes and equipment documents."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Path,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse

from app.api.deps import ClientInet, TenantDb, on_rollback, require_permission
from app.core.config import get_settings
from app.core.errors import error_responses
from app.core.storage import Storage, get_storage
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.equipment import (
    Criticality,
    DocumentRead,
    DocumentType,
    DocumentUpdate,
    EquipmentCreate,
    EquipmentRead,
    EquipmentStatus,
    EquipmentUpdate,
)
from app.services import document_service, equipment_service

router = APIRouter(prefix="/companies/{company_id}/equipment", tags=["equipment"])

CanView = Annotated[TenantContext, Depends(require_permission("equipment.view"))]
CanManage = Annotated[TenantContext, Depends(require_permission("equipment.manage"))]
StorageDep = Annotated[Storage, Depends(get_storage)]
_MANAGE = "Requires `equipment.manage`. Audited."
# Whole multipart body: the file plus headers/boundaries. The exact per-file limit is
# enforced while streaming to storage; this cap (applied by app.core.body_limit, see
# app.main) stops oversized bodies at the socket. Every other route gets the JSON limit.
UPLOAD_MAX_BODY = get_settings().document_max_bytes + 64 * 1024
UPLOAD_PATH = r"/companies/[^/]+/equipment/[^/]+/documents"
UPLOAD_FORM_LIMITS = {"max_files": 1, "max_fields": 4, "max_part_size": 1024}


# ------------------------------------------------------------------------ register


@router.get("", response_model=Page[EquipmentRead], summary="List equipment",
            description="Filter, search (code, name, serial, manufacturer, model, location) and paginate. "
                        "Requires `equipment.view`.",
            responses=error_responses(401, 403, 422))
def list_equipment(
    db: TenantDb, ctx: CanView, page: Annotated[PageParams, Depends(page_params)],
    status_: Annotated[EquipmentStatus | None, Query(alias="status")] = None,
    criticality: Annotated[Criticality | None, Query()] = None,
    department_id: Annotated[uuid.UUID | None, Query()] = None,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    include_archived: Annotated[bool, Query()] = False,
) -> Page[EquipmentRead]:
    return equipment_service.list_equipment(
        db, page=page, include_archived=include_archived, status=status_, criticality=criticality,
        department_id=department_id, category_id=category_id, search=search)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=EquipmentRead,
             summary="Register equipment",
             description="Asset codes are unique per company (case-insensitive). Department and category "
                         "must be active. A QR token is generated automatically. " + _MANAGE,
             responses=error_responses(401, 403, 409, 422))
def create_equipment(body: EquipmentCreate, db: TenantDb, ctx: CanManage, ip: ClientInet) -> EquipmentRead:
    return equipment_service.create_equipment(db, body, ip)


@router.get("/by-qr/{qr_token}", response_model=EquipmentRead, summary="Look up equipment by QR token",
            description="Resolves a scanned QR code within this company only. Requires `equipment.view`; "
                        "unknown tokens and other companies' tokens both return 404.",
            responses=error_responses(401, 403, 404, 422))
def lookup_by_qr(qr_token: Annotated[str, Path(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
                 db: TenantDb, ctx: CanView) -> EquipmentRead:
    return equipment_service.lookup_by_qr(db, qr_token)


@router.get("/{equipment_id}", response_model=EquipmentRead, summary="Get equipment",
            description="Requires `equipment.view`.", responses=error_responses(401, 403, 404, 422))
def get_equipment(equipment_id: uuid.UUID, db: TenantDb, ctx: CanView) -> EquipmentRead:
    return equipment_service.get_equipment(db, equipment_id)


@router.patch("/{equipment_id}", response_model=EquipmentRead, summary="Update equipment",
              description="Archived equipment must be restored first. " + _MANAGE,
              responses=error_responses(401, 403, 404, 409, 422))
def update_equipment(equipment_id: uuid.UUID, body: EquipmentUpdate, db: TenantDb, ctx: CanManage,
                     ip: ClientInet) -> EquipmentRead:
    return equipment_service.update_equipment(db, equipment_id, body, ip)


@router.post("/{equipment_id}/archive", response_model=EquipmentRead, summary="Archive equipment",
             description="Equipment is never deleted (history must remain). " + _MANAGE,
             responses=error_responses(401, 403, 404, 409, 422))
def archive_equipment(equipment_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> EquipmentRead:
    return equipment_service.archive_equipment(db, equipment_id, ip)


@router.post("/{equipment_id}/restore", response_model=EquipmentRead, summary="Restore equipment",
             description=_MANAGE, responses=error_responses(401, 403, 404, 409, 422))
def restore_equipment(equipment_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> EquipmentRead:
    return equipment_service.restore_equipment(db, equipment_id, ip)


# ------------------------------------------------------------------------ QR codes


@router.get(
    "/{equipment_id}/qr",
    summary="QR code image",
    description="SVG or PNG label encoding the equipment's opaque QR token (and the company id). "
                "Requires `equipment.view`.",
    response_class=Response,
    responses={200: {"content": {"image/svg+xml": {}, "image/png": {}},
                     "description": "The QR code image."}, **error_responses(401, 403, 404, 422)},
)
def qr_code(equipment_id: uuid.UUID, db: TenantDb, ctx: CanView,
            format_: Annotated[Literal["svg", "png"], Query(alias="format")] = "svg",
            scale: Annotated[int, Query(ge=1, le=40)] = 8) -> Response:
    content, media_type = equipment_service.qr_image(ctx, db, equipment_id, format_, scale)
    return Response(content=content, media_type=media_type)


@router.post("/{equipment_id}/qr/regenerate", response_model=EquipmentRead, summary="Regenerate QR token",
             description="Issues a new token; previously printed labels stop resolving. " + _MANAGE,
             responses=error_responses(401, 403, 404, 409, 422))
def regenerate_qr(equipment_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> EquipmentRead:
    return equipment_service.regenerate_qr(db, equipment_id, ip)


# ------------------------------------------------------------------------ documents


@router.get("/{equipment_id}/documents", response_model=list[DocumentRead], summary="List documents",
            description="Requires `equipment.view`.", responses=error_responses(401, 403, 404, 422))
def list_documents(equipment_id: uuid.UUID, db: TenantDb, ctx: CanView) -> list[DocumentRead]:
    return document_service.list_documents(db, equipment_id)


@router.post(
    "/{equipment_id}/documents",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentRead,
    summary="Upload a document",
    description=(
        "multipart/form-data with `file` and `document_type`. Allowed: PDF, PNG, JPEG, WebP, TXT, "
        "CSV, DOC(X), XLS(X); the content must match the extension. Size limit: "
        "MAINTENAI_DOCUMENT_MAX_BYTES (25 MiB by default). " + _MANAGE
    ),
    responses=error_responses(400, 401, 403, 404, 409, 413, 415, 422),
    form_limits=UPLOAD_FORM_LIMITS,
)
def upload_document(
    equipment_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet, storage: StorageDep,
    file: Annotated[UploadFile, File(description="The document.")],
    document_type: Annotated[DocumentType, Form()] = "other",
) -> DocumentRead:
    document, key = document_service.upload(
        db, ctx, storage, equipment_id=equipment_id, file_name=file.filename, source=file.file,
        document_type=document_type, ip=ip)
    on_rollback(db, lambda: storage.delete(key))  # commit failure -> no orphaned file
    return document


@router.get(
    "/{equipment_id}/documents/{document_id}/content",
    summary="Download a document",
    description="Always served as an attachment with a sandboxing CSP. Requires `equipment.view`.",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}, "description": "The file."},
               **error_responses(401, 403, 404, 422)},
)
def download_document(equipment_id: uuid.UUID, document_id: uuid.UUID, db: TenantDb, ctx: CanView,
                      storage: StorageDep) -> StreamingResponse:
    document, chunks = document_service.open_document(db, storage, equipment_id, document_id)
    ascii_name = document.file_name.encode("ascii", "ignore").decode().replace('"', "") or "document"
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; "
                               f"filename*=UTF-8''{quote(document.file_name)}",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
    }
    if document.size_bytes is not None:
        headers["Content-Length"] = str(document.size_bytes)
    return StreamingResponse(chunks, media_type=document.content_type or "application/octet-stream",
                             headers=headers)


@router.patch("/{equipment_id}/documents/{document_id}", response_model=DocumentRead,
              summary="Rename / reclassify a document", description=_MANAGE,
              responses=error_responses(401, 403, 404, 422))
def update_document(equipment_id: uuid.UUID, document_id: uuid.UUID, body: DocumentUpdate, db: TenantDb,
                    ctx: CanManage, ip: ClientInet) -> DocumentRead:
    return document_service.update_document(db, equipment_id, document_id, body, ip)


@router.delete("/{equipment_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Delete a document",
               description="The file is removed from storage after the deletion has committed. " + _MANAGE,
               responses=error_responses(401, 403, 404, 422))
def delete_document(equipment_id: uuid.UUID, document_id: uuid.UUID, db: TenantDb, ctx: CanManage,
                    ip: ClientInet, storage: StorageDep, background: BackgroundTasks) -> Response:
    key = document_service.delete_document(db, equipment_id, document_id, ip)
    background.add_task(storage.delete, key)  # runs after the response, i.e. after COMMIT
    return Response(status_code=status.HTTP_204_NO_CONTENT)
