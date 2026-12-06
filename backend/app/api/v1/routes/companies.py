"""Company creation, profile/settings and the verified per-company context."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import ClientInet, TenantContextDep, TenantDb, UserDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.company import CompanyContextRead, CompanyCreate, CompanyRead, CompanyUpdate
from app.services import company_service

router = APIRouter(prefix="/companies", tags=["companies"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=CompanyRead,
    summary="Create a company",
    description="Creates a company with the default system roles; the caller becomes its Company Administrator.",
    responses=error_responses(401, 409, 422),
)
def create_company(body: CompanyCreate, db: UserDb) -> CompanyRead:
    return company_service.create_company(db, body)


@router.get(
    "/{company_id}/context",
    response_model=CompanyContextRead,
    summary="My context in a company",
    description=(
        "Verifies that the caller is an active member of the (active) company and returns the "
        "company, role and permission codes. 403 company_access_denied otherwise - also for "
        "companies that do not exist."
    ),
    responses=error_responses(401, 403, 422),
)
def company_context(db: TenantDb, ctx: TenantContextDep) -> CompanyContextRead:
    return company_service.company_context(db, ctx)


@router.get(
    "/{company_id}",
    response_model=CompanyRead,
    summary="Company profile",
    description="Profile and settings. Requires `company.view`.",
    responses=error_responses(401, 403, 422),
)
def get_company(db: TenantDb,
                ctx: Annotated[TenantContext, Depends(require_permission("company.view"))]) -> CompanyRead:
    return company_service.get_profile(db, ctx)


@router.patch(
    "/{company_id}",
    response_model=CompanyRead,
    summary="Update company profile and settings",
    description=(
        "Name, country, time zone (IANA) and default language. Slug and status cannot be "
        "changed. Requires `company.manage`. Audited."
    ),
    responses=error_responses(401, 403, 422),
)
def update_company(body: CompanyUpdate, db: TenantDb, ip: ClientInet,
                   ctx: Annotated[TenantContext, Depends(require_permission("company.manage"))]) -> CompanyRead:
    return company_service.update_profile(db, ctx, body, ip)
