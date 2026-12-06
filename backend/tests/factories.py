"""Test-only data builders. Everything here is TEST DATA created through the same
functions and policies the application uses (register -> create company -> invite ->
accept), never by bypassing RLS."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db.tenant import anonymous_session, tenant_session, user_session
from app.models import (
    CompanyInvitation,
    CompanyMembership,
    Equipment,
    MaintenancePlan,
    MaintenancePlanTask,
    Role,
    SparePart,
    WorkOrder,
)

# Syntactically valid argon2id string; not the hash of any real password. TEST DATA.
TEST_PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=4$dGVzdHNhbHQ$" + "A" * 43


@dataclass(frozen=True)
class Member:
    user_id: uuid.UUID
    company_id: uuid.UUID
    membership_id: uuid.UUID
    email: str


@dataclass(frozen=True)
class Tenant:
    company_id: uuid.UUID
    slug: str
    admin: Member
    manager: Member
    technician: Member
    viewer: Member


def ts(member: Member, **kwargs):
    """Verified tenant session acting as ``member``."""
    return tenant_session(member.user_id, member.company_id, **kwargs)


@contextmanager
def raises_pg(error: type[psycopg.Error], match: str | None = None) -> Iterator[None]:
    """Assert that a database error of the given psycopg class (SQLSTATE) is raised."""
    with pytest.raises(DBAPIError) as info:
        yield
    assert isinstance(info.value.orig, error), f"expected {error.__name__}, got {info.value.orig!r}"
    if match:
        assert re.search(match, str(info.value.orig)), str(info.value.orig)


def register_user(email: str, full_name: str = "Test User") -> uuid.UUID:
    with anonymous_session() as db:
        return db.execute(
            text("SELECT app.register_user(:e, :h, :n)"),
            {"e": email, "h": TEST_PASSWORD_HASH, "n": full_name},
        ).scalar_one()


def create_company(owner_user_id: uuid.UUID, slug: str, name: str | None = None) -> uuid.UUID:
    with user_session(owner_user_id) as db:
        return db.execute(
            text("SELECT app.create_company_with_owner(:name, :slug)"),
            {"name": name or f"Company {slug}", "slug": slug},
        ).scalar_one()


def invite(admin: Member, email: str, role_key: str, *, expires_in: timedelta = timedelta(days=7)) -> str:
    """Admin creates an invitation; returns the token hash (the raw token would be e-mailed)."""
    token_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
    with ts(admin, require="user.manage") as db:
        role_id = db.scalars(select(Role.id).where(Role.template_key == role_key)).one()
        db.add(
            CompanyInvitation(
                email=email,
                role_id=role_id,
                invited_by_membership_id=admin.membership_id,
                token_hash=token_hash,
                expires_at=datetime.now(UTC) + expires_in,
            )
        )
    return token_hash


def accept(user_id: uuid.UUID, token_hash: str) -> uuid.UUID:
    with user_session(user_id) as db:
        return db.execute(
            text("SELECT app.accept_company_invitation(:h)"), {"h": token_hash}
        ).scalar_one()


def add_member(admin: Member, role_key: str, unique: str) -> Member:
    email = f"{role_key}-{unique}@test.maintenai.local"
    user_id = register_user(email, role_key.replace("_", " ").title())
    membership_id = accept(user_id, invite(admin, email, role_key))
    return Member(user_id, admin.company_id, membership_id, email)


def build_tenant(label: str) -> Tenant:
    unique = f"{label}-{uuid.uuid4().hex[:8]}"
    admin_email = f"admin-{unique}@test.maintenai.local"
    admin_user = register_user(admin_email, "Admin")
    company_id = create_company(admin_user, slug=unique)
    with user_session(admin_user) as db:
        admin_membership = db.scalars(
            select(CompanyMembership.id).where(CompanyMembership.company_id == company_id)
        ).one()
    admin = Member(admin_user, company_id, admin_membership, admin_email)
    return Tenant(
        company_id=company_id,
        slug=unique,
        admin=admin,
        manager=add_member(admin, "maintenance_manager", unique),
        technician=add_member(admin, "technician", unique),
        viewer=add_member(admin, "viewer", unique),
    )


@pytest.fixture
def tenant_a(sf) -> Tenant:
    return build_tenant("a")


@pytest.fixture
def tenant_b(sf) -> Tenant:
    return build_tenant("b")


# ------------------------------------------------------------------ domain builders


def make_equipment(db, **overrides) -> Equipment:
    values = {"asset_code": f"EQ-{uuid.uuid4().hex[:6]}", "name": "Injection Machine"}
    values.update(overrides)
    equipment = Equipment(**values)
    db.add(equipment)
    db.flush()
    return equipment


def make_spare_part(db, **overrides) -> SparePart:
    values = {"part_number": f"P-{uuid.uuid4().hex[:6]}", "name": "Bearing 6204", "unit_cost": "12.50"}
    values.update(overrides)
    part = SparePart(**values)
    db.add(part)
    db.flush()
    return part


def make_work_order(db, equipment: Equipment, **overrides) -> WorkOrder:
    values = {
        "equipment_id": equipment.id,
        "title": "Replace bearing",
        "work_type": "corrective",
        "priority": "high",
    }
    values.update(overrides)
    work_order = WorkOrder(**values)
    db.add(work_order)
    db.flush()
    return work_order


def make_plan(db, equipment: Equipment, tasks: list[str], **overrides) -> MaintenancePlan:
    values = {
        "equipment_id": equipment.id,
        "name": "Monthly lubrication",
        "frequency": "monthly",
        "start_date": datetime.now(UTC).date(),
        "next_due_date": datetime.now(UTC).date(),
    }
    values.update(overrides)
    plan = MaintenancePlan(**values)
    plan.tasks = [
        MaintenancePlanTask(description=d, sequence_number=i) for i, d in enumerate(tasks, start=1)
    ]
    db.add(plan)
    db.flush()
    return plan
