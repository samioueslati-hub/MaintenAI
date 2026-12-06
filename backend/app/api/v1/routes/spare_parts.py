"""Spare parts and the stock ledger."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import ClientInet, TenantDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.inventory import SparePartCreate, SparePartRead, SparePartUpdate, TransactionCreate, TransactionRead
from app.services import inventory_service

router = APIRouter(prefix="/companies/{company_id}/spare-parts", tags=["inventory"])

CanView = Annotated[TenantContext, Depends(require_permission("spare_part.view"))]
CanManage = Annotated[TenantContext, Depends(require_permission("spare_part.manage"))]
CanTransact = Annotated[TenantContext, Depends(require_permission("spare_part.view", "inventory.transact"))]
_MANAGE = "Requires `spare_part.manage`. Audited."


@router.get("", response_model=Page[SparePartRead], summary="List spare parts",
            description="Search part number, name or location; `low_stock=true`: at or below the minimum. "
                        "Requires `spare_part.view`.",
            responses=error_responses(401, 403, 422))
def list_parts(db: TenantDb, ctx: CanView, page: Annotated[PageParams, Depends(page_params)],
               search: Annotated[str | None, Query(max_length=100)] = None,
               low_stock: Annotated[bool, Query()] = False,
               include_archived: Annotated[bool, Query()] = False) -> Page[SparePartRead]:
    return inventory_service.list_parts(db, page=page, search=search, low_stock=low_stock,
                                        include_archived=include_archived)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=SparePartRead, summary="Register a spare part",
             description="Part numbers are unique per company (case-insensitive). `opening_quantity` creates the "
                         "opening balance (needs `inventory.transact`); `allow_negative_stock` needs "
                         "`company.manage`. " + _MANAGE,
             responses=error_responses(401, 403, 409, 422))
def create_part(body: SparePartCreate, db: TenantDb, ctx: CanManage, ip: ClientInet) -> SparePartRead:
    return inventory_service.create_part(db, ctx, body, ip)


@router.get("/{part_id}", response_model=SparePartRead, summary="Get a spare part",
            description="Requires `spare_part.view`.", responses=error_responses(401, 403, 404, 422))
def get_part(part_id: uuid.UUID, db: TenantDb, ctx: CanView) -> SparePartRead:
    return inventory_service.get_part(db, part_id)


@router.patch("/{part_id}", response_model=SparePartRead, summary="Edit a spare part",
              description="Stock is never edited directly (use transactions). Changing `allow_negative_stock` "
                          "needs `company.manage`. " + _MANAGE,
              responses=error_responses(401, 403, 404, 409, 422))
def update_part(part_id: uuid.UUID, body: SparePartUpdate, db: TenantDb, ctx: CanManage,
                ip: ClientInet) -> SparePartRead:
    return inventory_service.update_part(db, ctx, part_id, body, ip)


@router.post("/{part_id}/archive", response_model=SparePartRead, summary="Archive a spare part",
             description="Parts with history are never deleted; archived parts accept no movements. " + _MANAGE,
             responses=error_responses(401, 403, 404, 409, 422))
def archive_part(part_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> SparePartRead:
    return inventory_service.set_archived(db, part_id, True, ip)


@router.post("/{part_id}/restore", response_model=SparePartRead, summary="Restore a spare part",
             description=_MANAGE, responses=error_responses(401, 403, 404, 409, 422))
def restore_part(part_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> SparePartRead:
    return inventory_service.set_archived(db, part_id, False, ip)


@router.get("/{part_id}/transactions", response_model=Page[TransactionRead], summary="Stock ledger",
            description="Every movement with the balance after it, newest first. Requires `spare_part.view`.",
            responses=error_responses(401, 403, 404, 422))
def list_transactions(part_id: uuid.UUID, db: TenantDb, ctx: CanView,
                      page: Annotated[PageParams, Depends(page_params)]) -> Page[TransactionRead]:
    return inventory_service.list_transactions(db, part_id, page=page)


@router.post("/{part_id}/transactions", status_code=status.HTTP_201_CREATED, response_model=TransactionRead,
             summary="Record a stock movement",
             description="Opening balance (no prior movement), receipt, return (optionally from a work order) or "
                         "signed adjustment (reason required). Consumption is recorded by using parts on an "
                         "intervention. Overdraws are refused (`409 insufficient_stock`) unless the part allows "
                         "negative stock. Requires `inventory.transact`. Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def record_transaction(part_id: uuid.UUID, body: TransactionCreate, db: TenantDb, ctx: CanTransact,
                       ip: ClientInet) -> TransactionRead:
    return inventory_service.record_transaction(db, ctx, part_id, body, ip)
