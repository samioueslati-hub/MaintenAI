"""Companies and memberships as seen by the current user / tenant (RLS-filtered)."""

from __future__ import annotations

import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import Company, CompanyMembership, Role


def create_with_owner(db: Session, *, name: str, slug: str, country: str, timezone: str,
                      default_language: str) -> uuid.UUID:
    return db.execute(
        text("SELECT app.create_company_with_owner(:name, :slug, :country, :tz, :lang)"),
        {"name": name, "slug": slug, "country": country, "tz": timezone, "lang": default_language},
    ).scalar_one()


def get(db: Session, company_id: uuid.UUID) -> Company | None:
    return db.get(Company, company_id)


def memberships_of(db: Session, user_id: uuid.UUID) -> list[tuple[CompanyMembership, Company]]:
    """Requires a user session (memberships_select_own / companies_select policies).
    Roles are only visible inside a verified tenant context, so none are returned here."""
    rows = db.execute(
        select(CompanyMembership, Company)
        .join(Company, Company.id == CompanyMembership.company_id)
        .where(CompanyMembership.user_id == user_id)
        .order_by(Company.name)
    ).all()
    return [(m, c) for m, c in rows]


def role(db: Session, role_id: uuid.UUID) -> Role | None:
    return db.get(Role, role_id)


def update_profile(db: Session, company: Company, values: dict) -> Company:
    for name, value in values.items():
        setattr(company, name, value)
    db.flush()
    db.refresh(company)
    return company
