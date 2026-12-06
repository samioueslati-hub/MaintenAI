"""Company provisioning, the company picker and the verified tenant context."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.db.tenant import TenantContext
from app.repositories import companies
from app.schemas.company import (
    CompanyContextRead,
    CompanyCreate,
    CompanyRead,
    MembershipRead,
    RoleSummary,
)


def create_company(db: Session, data: CompanyCreate) -> CompanyRead:
    """Runs in a user session; the caller becomes the company's administrator
    (app.create_company_with_owner). A duplicate slug surfaces as 409 already_exists."""
    company_id = companies.create_with_owner(
        db, name=data.name, slug=data.slug, country=data.country,
        timezone=data.timezone, default_language=data.default_language,
    )
    company = companies.get(db, company_id)
    if company is None:  # pragma: no cover - visible through the new membership
        raise NotFound()
    return CompanyRead.model_validate(company)


def list_my_companies(db: Session, user_id: uuid.UUID) -> list[MembershipRead]:
    return [
        MembershipRead(
            membership_id=membership.id,
            status=membership.status,
            joined_at=membership.joined_at,
            company=CompanyRead.model_validate(company),
        )
        for membership, company in companies.memberships_of(db, user_id)
    ]


def company_context(db: Session, ctx: TenantContext) -> CompanyContextRead:
    company = companies.get(db, ctx.company_id)
    role = companies.role(db, ctx.role_id)
    if company is None or role is None:  # pragma: no cover - guaranteed by tenant_session
        raise NotFound()
    return CompanyContextRead(
        company=CompanyRead.model_validate(company),
        membership_id=ctx.membership_id,
        role=RoleSummary(id=role.id, name=role.name, is_system=role.is_system,
                         template_key=role.template_key),
        permissions=sorted(ctx.permissions),
    )
