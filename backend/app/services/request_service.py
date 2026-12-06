"""Maintenance requests: submission, review workflow, conversion to work orders, attachments.

Workflow::

    submitted --> under_review --> approved --> converted (work order created)
        |              |              |
        +--------------+--------------+--> rejected (reason required)
    submitted / under_review --> converted directly (conversion implies approval)

Any member with ``maintenance_request.create`` submits; ``maintenance_request.review``
moves requests through the workflow; converting also needs ``work_order.create``.
``rejected`` and ``converted`` are final. A converted request may still receive further
work orders (``POST /work-orders`` with ``request_id``). Every status change is recorded
by trigger in ``maintenance_request_status_history`` with the actor and note."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotFound
from app.core.storage import Storage
from app.db.tenant import TenantContext
from app.models import MaintenanceRequest, MaintenanceRequestAttachment
from app.repositories import audit, people
from app.repositories import maintenance as repo
from app.repositories import work_orders as wo_repo
from app.schemas.common import Page, PageParams
from app.schemas.maintenance import (
    AttachmentRead,
    ConvertRequest,
    RequestCreate,
    RequestDetail,
    RequestRead,
    RequestUpdate,
)
from app.schemas.work_orders import TaskInput, WorkOrderCreate, WorkOrderDetail
from app.services import uploads, work_order_service
from app.services.maintenance_common import (
    InvalidTransition,
    active_equipment,
    change_status,
    equipment_ref,
    person,
    status_changes,
)

OPEN = {"submitted", "under_review", "approved"}
TRANSITIONS: dict[str, set[str]] = {
    "submitted": {"under_review", "approved", "rejected", "converted"},
    "under_review": {"approved", "rejected", "converted"},
    "approved": {"rejected", "converted"},
}


class RequestNotFound(NotFound):
    code = "maintenance_request_not_found"
    detail = "The maintenance request was not found in this company."


class RequestClosed(Conflict):
    code = "maintenance_request_closed"
    detail = "The request has been rejected or converted and can no longer be changed."


class AttachmentNotFound(NotFound):
    code = "attachment_not_found"
    detail = "The attachment was not found."


def _load(db: Session, request_id: uuid.UUID, *, for_update: bool = False,
          for_share: bool = False) -> MaintenanceRequest:
    request = repo.get_request(db, request_id, for_update=for_update, for_share=for_share)
    if request is None:
        raise RequestNotFound()
    return request


def _reads(db: Session, requests: list[MaintenanceRequest]) -> list[RequestRead]:
    ids = {r.id for r in requests}
    equipment = repo.equipment_by_id(db, {r.equipment_id for r in requests})
    work_orders = repo.work_order_ids_by_request(db, ids)
    attachments = repo.attachment_counts(db, ids)
    names = people.names(db, [m for r in requests for m in (r.requested_by_membership_id,
                                                              r.reviewed_by_membership_id)])
    return [
        RequestRead(
            id=r.id, reference=r.reference, equipment=equipment_ref(equipment[r.equipment_id]), title=r.title,
            description=r.description, priority=r.priority, status=r.status,
            requested_by=person(names, r.requested_by_membership_id),
            reviewed_by=person(names, r.reviewed_by_membership_id), reviewed_at=r.reviewed_at,
            rejection_reason=r.rejection_reason, work_order_ids=work_orders[r.id],
            attachment_count=attachments.get(r.id, 0), created_at=r.created_at, updated_at=r.updated_at,
        )
        for r in requests
    ]


def _detail(db: Session, request: MaintenanceRequest) -> RequestDetail:
    return RequestDetail(**_reads(db, [request])[0].model_dump(),
                         status_history=status_changes(db, repo.request_history(db, request.id)))


def _refresh(db: Session, request: MaintenanceRequest) -> None:
    db.flush()
    db.refresh(request)


# ------------------------------------------------------------------------ queries


def list_requests(db: Session, ctx: TenantContext, *, page: PageParams, status: str | None,
                  equipment_id: uuid.UUID | None, priority: str | None, mine: bool,
                  search: str | None) -> Page[RequestRead]:
    rows, total = repo.request_page(db, status=status, equipment_id=equipment_id, priority=priority,
                                    requested_by=ctx.membership_id if mine else None, search=search,
                                    limit=page.limit, offset=page.offset)
    return Page[RequestRead](items=_reads(db, rows), total=total, limit=page.limit, offset=page.offset)


def get_request(db: Session, request_id: uuid.UUID) -> RequestDetail:
    return _detail(db, _load(db, request_id))


# ------------------------------------------------------------------------ submission / edits


def create_request(db: Session, ctx: TenantContext, data: RequestCreate, ip: str | None) -> RequestDetail:
    equipment = active_equipment(db, data.equipment_id)
    request = MaintenanceRequest(equipment_id=equipment.id, requested_by_membership_id=ctx.membership_id,
                                 title=data.title, description=data.description, priority=data.priority)
    db.add(request)
    _refresh(db, request)
    audit.record(db, action="maintenance_request.created", entity_type="maintenance_request",
                 entity_id=request.id, changes={"reference": request.reference, "equipment_id": equipment.id,
                                                "priority": request.priority}, ip_address=ip)
    for reviewer in set(people.holders_of(db, "maintenance_request.review")) - {ctx.membership_id}:
        people.notify(db, reviewer, "maintenance_request_created",
                      f"New maintenance request {request.reference} ({equipment.asset_code})",
                      request.title, "maintenance_request", request.id)
    return _detail(db, request)


def update_request(db: Session, ctx: TenantContext, request_id: uuid.UUID, data: RequestUpdate,
                   ip: str | None) -> RequestDetail:
    request = _load(db, request_id, for_update=True)
    if request.status not in OPEN:
        raise RequestClosed()
    is_requester = request.requested_by_membership_id == ctx.membership_id
    if not ctx.has("maintenance_request.review"):
        if not is_requester:
            raise Forbidden("Only the requester or a reviewer can edit this request.",
                            code="maintenance_request_not_editable")
        if request.status != "submitted":
            raise Conflict("The request is being reviewed; ask a reviewer to change it.",
                           code="maintenance_request_under_review")
    fields = data.model_fields_set
    if "equipment_id" in fields and data.equipment_id != request.equipment_id:
        if request.status != "submitted":
            raise Conflict("The equipment can only be changed while the request is submitted.",
                           code="maintenance_request_under_review")
        active_equipment(db, data.equipment_id)
    changes = {}
    for field in fields:
        value = getattr(data, field)
        if getattr(request, field) != value:
            changes[field] = {"from": getattr(request, field), "to": value}
            setattr(request, field, value)
    if changes:
        _refresh(db, request)
        audit.record(db, action="maintenance_request.updated", entity_type="maintenance_request",
                     entity_id=request.id, changes=changes, ip_address=ip)
    return _detail(db, request)


# ------------------------------------------------------------------------ review workflow


def _move(db: Session, ctx: TenantContext, request: MaintenanceRequest, target: str, note: str | None,
          ip: str | None) -> None:
    current = request.status
    if current not in OPEN:
        raise RequestClosed()
    if target not in TRANSITIONS[current]:
        raise InvalidTransition("maintenance request", current, target)
    # The reviewer is whoever decided: approve / reject, or convert without prior approval.
    if target in ("approved", "rejected") or (target == "converted" and request.reviewed_by_membership_id is None):
        request.reviewed_by_membership_id = ctx.membership_id
        request.reviewed_at = wo_repo.db_now(db)
    change_status(db, request, target, note)
    db.refresh(request)
    audit.record(db, action=f"maintenance_request.{target}", entity_type="maintenance_request",
                 entity_id=request.id, changes={"from": current, "to": target, "note": note}, ip_address=ip)


def start_review(db: Session, ctx: TenantContext, request_id: uuid.UUID, note: str | None,
                 ip: str | None) -> RequestDetail:
    request = _load(db, request_id, for_update=True)
    _move(db, ctx, request, "under_review", note, ip)
    return _detail(db, request)


def approve(db: Session, ctx: TenantContext, request_id: uuid.UUID, note: str | None, ip: str | None) -> RequestDetail:
    request = _load(db, request_id, for_update=True)
    _move(db, ctx, request, "approved", note, ip)
    return _detail(db, request)


def reject(db: Session, ctx: TenantContext, request_id: uuid.UUID, reason: str, ip: str | None) -> RequestDetail:
    request = _load(db, request_id, for_update=True)
    request.rejection_reason = reason  # ck_maintenance_requests_rejection_has_reason
    _move(db, ctx, request, "rejected", reason, ip)
    return _detail(db, request)


def convert(db: Session, ctx: TenantContext, request_id: uuid.UUID, data: ConvertRequest,
            ip: str | None) -> WorkOrderDetail:
    """Creates the work order and marks the request converted, in one transaction."""
    request = _load(db, request_id, for_update=True)
    if request.status not in OPEN:
        raise RequestClosed()
    work_order = work_order_service.create(db, ctx, WorkOrderCreate(
        equipment_id=request.equipment_id, title=data.title or request.title,
        description=data.description if data.description is not None else request.description,
        work_type="corrective", priority=data.priority or request.priority, due_at=data.due_at,
        assignee_membership_ids=data.assignee_membership_ids,
        tasks=[TaskInput(description=t) for t in data.tasks],
    ), ip, request=request)
    note = f"Work order {work_order.reference}" + (f": {data.note}" if data.note else "")
    _move(db, ctx, request, "converted", note, ip)
    return work_order_service.detail(db, work_order)


# ------------------------------------------------------------------------ attachments


def _attachment_reads(db: Session, rows: list[MaintenanceRequestAttachment]) -> list[AttachmentRead]:
    names = people.names(db, (a.uploaded_by_membership_id for a in rows))
    return [AttachmentRead(id=a.id, request_id=a.request_id, attachment_type=a.attachment_type,
                           file_name=a.file_name, content_type=a.content_type, size_bytes=a.size_bytes,
                           uploaded_by=person(names, a.uploaded_by_membership_id), created_at=a.created_at)
            for a in rows]


def _require_attach(ctx: TenantContext, request: MaintenanceRequest) -> None:
    if request.status not in OPEN:
        raise RequestClosed()
    if ctx.has("maintenance_request.review"):
        return
    if request.requested_by_membership_id != ctx.membership_id:
        raise Forbidden("Only the requester or a reviewer can change this request's attachments.",
                        code="maintenance_request_not_editable")


def list_attachments(db: Session, request_id: uuid.UUID) -> list[AttachmentRead]:
    _load(db, request_id)
    return _attachment_reads(db, repo.attachments(db, request_id))


def upload_attachment(db: Session, ctx: TenantContext, storage: Storage, *, request_id: uuid.UUID,
                      file_name: str | None, source: BinaryIO, ip: str | None) -> tuple[AttachmentRead, str]:
    """Same pipeline and locking as equipment documents: bytes are written without a row
    lock, then the request is locked FOR SHARE and re-checked. Returns the storage key so
    the route can delete it if the commit fails."""
    _require_attach(ctx, _load(db, request_id))
    stored = uploads.store(storage, company_id=ctx.company_id, owner_id=request_id,
                           file_name=file_name, source=source)
    try:
        _require_attach(ctx, _load(db, request_id, for_share=True))
        attachment = MaintenanceRequestAttachment(
            request_id=request_id, file_name=stored.file_name, storage_key=stored.key,
            content_type=stored.content_type, size_bytes=stored.size,
            attachment_type="photo" if stored.content_type.startswith("image/") else "document",
            uploaded_by_membership_id=ctx.membership_id)
        db.add(attachment)
        db.flush()
        db.refresh(attachment)
        audit.record(db, action="maintenance_request.attachment_uploaded", entity_type="maintenance_request",
                     entity_id=request_id, changes={"attachment_id": attachment.id, "file_name": stored.file_name,
                                                    "size_bytes": stored.size}, ip_address=ip)
    except BaseException:
        storage.delete(stored.key)
        raise
    return _attachment_reads(db, [attachment])[0], stored.key


def _attachment(db: Session, request_id: uuid.UUID, attachment_id: uuid.UUID) -> MaintenanceRequestAttachment:
    attachment = repo.attachment(db, request_id, attachment_id)
    if attachment is None:
        raise AttachmentNotFound()
    return attachment


def open_attachment(db: Session, storage: Storage, request_id: uuid.UUID, attachment_id: uuid.UUID
                    ) -> tuple[AttachmentRead, Iterator[bytes]]:
    _load(db, request_id)
    attachment = _attachment(db, request_id, attachment_id)
    try:
        chunks = storage.open(attachment.storage_key)
    except FileNotFoundError:
        raise AttachmentNotFound("The attachment file is unavailable.", code="attachment_file_missing") from None
    return _attachment_reads(db, [attachment])[0], chunks


def delete_attachment(db: Session, ctx: TenantContext, request_id: uuid.UUID, attachment_id: uuid.UUID,
                      ip: str | None) -> str:
    """Returns the storage key; the route deletes the bytes after COMMIT."""
    request = _load(db, request_id, for_update=True)
    attachment = _attachment(db, request_id, attachment_id)
    if attachment.uploaded_by_membership_id != ctx.membership_id:
        _require_attach(ctx, request)
        if not ctx.has("maintenance_request.review"):
            raise Forbidden("Only the uploader or a reviewer can delete this attachment.",
                            code="maintenance_request_not_editable")
    elif request.status not in OPEN:
        raise RequestClosed()
    key = attachment.storage_key
    audit.record(db, action="maintenance_request.attachment_deleted", entity_type="maintenance_request",
                 entity_id=request_id, changes={"attachment_id": attachment.id, "file_name": attachment.file_name},
                 ip_address=ip)
    db.delete(attachment)
    db.flush()
    return key
