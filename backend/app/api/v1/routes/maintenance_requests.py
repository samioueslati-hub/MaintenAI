"""Maintenance requests: submit, review, convert to work orders; attachments."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.deps import ClientInet, TenantDb, on_rollback, require_permission
from app.api.uploads import DOWNLOAD_RESPONSES, UPLOAD_FORM_LIMITS, attachment_response
from app.core.errors import error_responses
from app.core.storage import Storage, get_storage
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.maintenance import (
    AttachmentRead,
    ConvertRequest,
    Priority,
    RequestCreate,
    RequestDetail,
    RequestRead,
    RequestReject,
    RequestStatus,
    RequestUpdate,
    ReviewNote,
)
from app.schemas.work_orders import WorkOrderDetail
from app.services import request_service

router = APIRouter(prefix="/companies/{company_id}/maintenance-requests", tags=["maintenance requests"])

CanView = Annotated[TenantContext, Depends(require_permission("maintenance_request.view"))]
CanCreate = Annotated[TenantContext, Depends(require_permission("maintenance_request.create"))]
CanReview = Annotated[TenantContext, Depends(require_permission("maintenance_request.review"))]
CanConvert = Annotated[TenantContext, Depends(require_permission("maintenance_request.review", "work_order.create"))]
StorageDep = Annotated[Storage, Depends(get_storage)]
_REVIEW = "Requires `maintenance_request.review`. Recorded in the status history; audited."


@router.get("", response_model=Page[RequestRead], summary="List maintenance requests",
            description="Newest first. `mine=true`: requests you submitted. Requires `maintenance_request.view`.",
            responses=error_responses(401, 403, 422))
def list_requests(
    db: TenantDb, ctx: CanView, page: Annotated[PageParams, Depends(page_params)],
    status_: Annotated[RequestStatus | None, Query(alias="status")] = None,
    equipment_id: Annotated[uuid.UUID | None, Query()] = None,
    priority: Annotated[Priority | None, Query()] = None,
    mine: Annotated[bool, Query()] = False,
    search: Annotated[str | None, Query(max_length=100, description="Reference or title.")] = None,
) -> Page[RequestRead]:
    return request_service.list_requests(db, ctx, page=page, status=status_, equipment_id=equipment_id,
                                         priority=priority, mine=mine, search=search)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=RequestDetail,
             summary="Submit a maintenance request",
             description="The equipment must be active. Reviewers are notified. "
                         "Requires `maintenance_request.create`. Audited.",
             responses=error_responses(401, 403, 422))
def create_request(body: RequestCreate, db: TenantDb, ctx: CanCreate, ip: ClientInet) -> RequestDetail:
    return request_service.create_request(db, ctx, body, ip)


@router.get("/{request_id}", response_model=RequestDetail, summary="Get a maintenance request",
            description="Includes the status history and linked work orders. Requires `maintenance_request.view`.",
            responses=error_responses(401, 403, 404, 422))
def get_request(request_id: uuid.UUID, db: TenantDb, ctx: CanView) -> RequestDetail:
    return request_service.get_request(db, request_id)


@router.patch("/{request_id}", response_model=RequestDetail, summary="Edit a maintenance request",
              description="The requester while it is `submitted`; reviewers while it is open. Audited.",
              responses=error_responses(401, 403, 404, 409, 422))
def update_request(request_id: uuid.UUID, body: RequestUpdate, db: TenantDb, ctx: CanView,
                   ip: ClientInet) -> RequestDetail:
    return request_service.update_request(db, ctx, request_id, body, ip)


@router.post("/{request_id}/review", response_model=RequestDetail, summary="Start reviewing a request",
             description="`submitted` -> `under_review`. " + _REVIEW,
             responses=error_responses(401, 403, 404, 409, 422))
def start_review(request_id: uuid.UUID, db: TenantDb, ctx: CanReview, ip: ClientInet,
                 body: ReviewNote | None = None) -> RequestDetail:
    return request_service.start_review(db, ctx, request_id, body.note if body else None, ip)


@router.post("/{request_id}/approve", response_model=RequestDetail, summary="Approve a request",
             description="`submitted` / `under_review` -> `approved`. " + _REVIEW,
             responses=error_responses(401, 403, 404, 409, 422))
def approve(request_id: uuid.UUID, db: TenantDb, ctx: CanReview, ip: ClientInet,
            body: ReviewNote | None = None) -> RequestDetail:
    return request_service.approve(db, ctx, request_id, body.note if body else None, ip)


@router.post("/{request_id}/reject", response_model=RequestDetail, summary="Reject a request",
             description="Any open status -> `rejected` (final); a reason is required. " + _REVIEW,
             responses=error_responses(401, 403, 404, 409, 422))
def reject(request_id: uuid.UUID, body: RequestReject, db: TenantDb, ctx: CanReview,
           ip: ClientInet) -> RequestDetail:
    return request_service.reject(db, ctx, request_id, body.reason, ip)


@router.post("/{request_id}/convert", status_code=status.HTTP_201_CREATED, response_model=WorkOrderDetail,
             summary="Convert a request to a work order",
             description="Creates a corrective work order for the request's equipment and marks the request "
                         "`converted` (final), in one transaction. Requires `maintenance_request.review` and "
                         "`work_order.create` (plus `work_order.assign` to assign technicians). Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def convert(request_id: uuid.UUID, body: ConvertRequest, db: TenantDb, ctx: CanConvert,
            ip: ClientInet) -> WorkOrderDetail:
    return request_service.convert(db, ctx, request_id, body, ip)


# ------------------------------------------------------------------------ attachments


@router.get("/{request_id}/attachments", response_model=list[AttachmentRead], summary="List attachments",
            description="Requires `maintenance_request.view`.", responses=error_responses(401, 403, 404, 422))
def list_attachments(request_id: uuid.UUID, db: TenantDb, ctx: CanView) -> list[AttachmentRead]:
    return request_service.list_attachments(db, request_id)


@router.post(
    "/{request_id}/attachments", status_code=status.HTTP_201_CREATED, response_model=AttachmentRead,
    summary="Attach a photo or document",
    description="multipart/form-data with `file`. Same file rules and size limit as equipment documents. "
                "The requester or a reviewer, while the request is open. Audited.",
    responses=error_responses(400, 401, 403, 404, 409, 413, 415, 422),
    form_limits=UPLOAD_FORM_LIMITS,
)
def upload_attachment(request_id: uuid.UUID, db: TenantDb, ctx: CanView, ip: ClientInet, storage: StorageDep,
                      file: Annotated[UploadFile, File(description="Photo or document.")]) -> AttachmentRead:
    attachment, key = request_service.upload_attachment(db, ctx, storage, request_id=request_id,
                                                        file_name=file.filename, source=file.file, ip=ip)
    on_rollback(db, lambda: storage.delete(key))
    return attachment


@router.get("/{request_id}/attachments/{attachment_id}/content", summary="Download an attachment",
            description="Always an attachment with a sandboxing CSP. Requires `maintenance_request.view`.",
            response_class=StreamingResponse,
            responses={**DOWNLOAD_RESPONSES, **error_responses(401, 403, 404, 422)})
def download_attachment(request_id: uuid.UUID, attachment_id: uuid.UUID, db: TenantDb, ctx: CanView,
                        storage: StorageDep) -> StreamingResponse:
    attachment, chunks = request_service.open_attachment(db, storage, request_id, attachment_id)
    return attachment_response(attachment.file_name, attachment.content_type, attachment.size_bytes, chunks)


@router.delete("/{request_id}/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Delete an attachment",
               description="The uploader or a reviewer, while the request is open. The file is removed after "
                           "the deletion has committed. Audited.",
               responses=error_responses(401, 403, 404, 409, 422))
def delete_attachment(request_id: uuid.UUID, attachment_id: uuid.UUID, db: TenantDb, ctx: CanView,
                      ip: ClientInet, storage: StorageDep, background: BackgroundTasks) -> Response:
    key = request_service.delete_attachment(db, ctx, request_id, attachment_id, ip)
    background.add_task(storage.delete, key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
