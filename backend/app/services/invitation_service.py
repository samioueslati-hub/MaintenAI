"""Employee invitations: issue, list, revoke, accept.

Only the SHA-256 hash of an invitation token is stored. The raw token is returned once
to the inviter (and handed to the mailer after commit); the invitee presents it to
``accept``, which hashes it server-side and lets app.accept_company_invitation verify
expiry, revocation, e-mail match and company status in one locked step."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import psycopg.errors as pg
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Conflict, NotFound
from app.core.mailer import InvitationMessage
from app.db.tenant import TenantContext
from app.models import CompanyInvitation, Role
from app.repositories import audit, companies, invitations, members, roles
from app.schemas.common import Page, PageParams
from app.schemas.company import (
    CompanyRead,
    InvitationCreate,
    InvitationCreated,
    InvitationRead,
    InvitationStatus,
    MembershipRead,
)
from app.services.authorization import UnknownRole, ensure_grantable, role_summary


class InvitationNotFound(NotFound):
    code = "invitation_not_found"
    detail = "The invitation was not found in this company."


class InvitationInvalid(NotFound):
    code = "invitation_invalid"
    detail = "The invitation is invalid, expired, revoked, already used or addressed to another e-mail."


class InvitationNotPending(Conflict):
    code = "invitation_not_pending"
    detail = "Only pending invitations can be revoked."


class AlreadyMember(Conflict):
    code = "already_member"
    detail = "This person is already a member of the company."


class MemberDisabled(Conflict):
    code = "member_disabled"
    detail = "This person is a disabled member; re-enable the membership instead of inviting."


class InvitationPending(Conflict):
    code = "invitation_pending"
    detail = "A pending invitation for this e-mail already exists; revoke it first."


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _status(inv: CompanyInvitation, now: datetime) -> InvitationStatus:
    if inv.accepted_at is not None:
        return "accepted"
    if inv.revoked_at is not None:
        return "revoked"
    return "expired" if inv.expires_at <= now else "pending"


def _read(inv: CompanyInvitation, role: Role) -> InvitationRead:
    return InvitationRead(
        id=inv.id, email=inv.email, role=role_summary(role), status=_status(inv, datetime.now(UTC)),
        invited_by_membership_id=inv.invited_by_membership_id, expires_at=inv.expires_at,
        accepted_at=inv.accepted_at, revoked_at=inv.revoked_at, created_at=inv.created_at,
    )


def list_invitations(db: Session, *, page: PageParams, pending_only: bool) -> Page[InvitationRead]:
    rows, total = invitations.page(db, pending_only=pending_only, limit=page.limit, offset=page.offset)
    return Page[InvitationRead](items=[_read(i, r) for i, r in rows], total=total,
                                limit=page.limit, offset=page.offset)


def create_invitation(db: Session, ctx: TenantContext, data: InvitationCreate, ip: str | None
                      ) -> tuple[InvitationCreated, InvitationMessage]:
    s = get_settings()
    email = str(data.email)
    role = roles.get(db, data.role_id)
    if role is None:
        raise UnknownRole()
    ensure_grantable(ctx, roles.permissions_of(db, role.id))

    existing = members.by_email(db, email)
    if existing is not None:
        raise AlreadyMember() if existing.status == "active" else MemberDisabled()

    now = datetime.now(UTC)
    for previous in invitations.open_for_email(db, email):
        if previous.expires_at > now:
            raise InvitationPending()
        invitations.revoke(db, previous.id)  # expired: free the slot, keep the history

    raw = secrets.token_urlsafe(32)
    expires_at = now + timedelta(days=data.expires_in_days or s.invitation_ttl_days)
    invitation = invitations.create(db, email=email, role_id=role.id, invited_by=ctx.membership_id,
                                    token_hash=hash_token(raw), expires_at=expires_at)
    audit.record(db, action="invitation.created", entity_type="company_invitation",
                 entity_id=invitation.id,
                 changes={"email": email, "role_id": role.id, "expires_at": expires_at}, ip_address=ip)

    accept_url = f"{s.frontend_url}/invitations/accept#token={raw}" if s.frontend_url else None
    company = companies.get(db, ctx.company_id)
    created = InvitationCreated(**_read(invitation, role).model_dump(), token=raw, accept_url=accept_url)
    message = InvitationMessage(to=email, company_name=company.name if company else "",
                                role_name=role.name, accept_url=accept_url, token=raw,
                                expires_at=expires_at)
    return created, message


def revoke_invitation(db: Session, ctx: TenantContext, invitation_id: uuid.UUID, ip: str | None
                      ) -> InvitationRead:
    invitation = invitations.get(db, invitation_id, for_update=True)
    if invitation is None:
        raise InvitationNotFound()
    ensure_grantable(ctx, roles.permissions_of(db, invitation.role_id))
    if invitation.accepted_at is not None or invitation.revoked_at is not None:
        raise InvitationNotPending()
    invitations.revoke(db, invitation.id)
    audit.record(db, action="invitation.revoked", entity_type="company_invitation",
                 entity_id=invitation.id, changes={"email": invitation.email}, ip_address=ip)
    db.refresh(invitation)
    return _read(invitation, roles.get(db, invitation.role_id))


def accept_invitation(db: Session, user_id: uuid.UUID, token: str) -> MembershipRead:
    """Runs in the invitee's user session (no company yet)."""
    try:
        with db.begin_nested():
            membership_id = invitations.accept(db, hash_token(token))
    except DBAPIError as exc:
        if isinstance(exc.orig, pg.InsufficientPrivilege):
            raise InvitationInvalid() from None
        if isinstance(exc.orig, pg.UniqueViolation):
            raise AlreadyMember() from None
        raise
    for membership, company in companies.memberships_of(db, user_id):
        if membership.id == membership_id:
            return MembershipRead(membership_id=membership.id, status=membership.status,
                                  joined_at=membership.joined_at,
                                  company=CompanyRead.model_validate(company))
    raise InvitationInvalid()  # pragma: no cover - the membership was just created
