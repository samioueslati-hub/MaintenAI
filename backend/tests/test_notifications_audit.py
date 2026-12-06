"""Notifications are recipient-private; audit logs are append-only and permission-gated."""

from __future__ import annotations

import psycopg.errors as pg
from sqlalchemy import select, text, update

from app.models import AuditLog, Notification
from tests.factories import raises_pg, ts


def _notify(db, membership_id, title="New work order assigned"):
    return db.execute(
        text("SELECT app.create_notification(:m, 'work_order_assigned', :t, 'WO-1 needs you')"),
        {"m": membership_id, "t": title},
    ).scalar_one()


def test_notifications_are_visible_only_to_their_recipient(tenant_a):
    with ts(tenant_a.manager) as db:
        nid = _notify(db, tenant_a.technician.membership_id)
        assert db.get(Notification, nid) is None  # sender cannot read it
    with ts(tenant_a.admin) as db:
        assert db.get(Notification, nid) is None  # nor can an administrator
    with ts(tenant_a.technician) as db:
        n = db.get(Notification, nid)
        assert n is not None and n.read_at is None
        db.execute(update(Notification).where(Notification.id == nid).values(read_at=text("now()")))
    with ts(tenant_a.technician) as db:
        assert db.get(Notification, nid).read_at is not None


def test_notification_recipient_must_belong_to_current_company(tenant_a, tenant_b):
    with raises_pg(pg.InsufficientPrivilege, "not a member"):
        with ts(tenant_a.manager) as db:
            _notify(db, tenant_b.technician.membership_id)


def test_notifications_cannot_be_inserted_or_rewritten_directly(tenant_a):
    with raises_pg(pg.InsufficientPrivilege, "permission denied"):
        with ts(tenant_a.admin) as db:
            db.add(Notification(membership_id=tenant_a.technician.membership_id,
                                type="low_stock", title="spoof"))
            db.flush()
    with ts(tenant_a.manager) as db:
        nid = _notify(db, tenant_a.technician.membership_id)
    with raises_pg(pg.InsufficientPrivilege, "permission denied"):
        with ts(tenant_a.technician) as db:
            db.execute(update(Notification).where(Notification.id == nid).values(title="edited"))


def test_audit_events_take_actor_from_context_and_require_audit_view(tenant_a, tenant_b):
    with ts(tenant_a.technician) as db:
        aid = db.execute(text(
            "SELECT app.record_audit_event('work_order.status_changed', 'work_order', NULL, "
            "'{\"from\": \"assigned\", \"to\": \"in_progress\"}'::jsonb)")).scalar_one()
        assert db.get(AuditLog, aid) is None  # technicians lack audit.view
    with ts(tenant_a.admin, require="audit.view") as db:
        log = db.get(AuditLog, aid)
        assert log.actor_membership_id == tenant_a.technician.membership_id
        assert log.company_id == tenant_a.company_id
        assert log.changes == {"from": "assigned", "to": "in_progress"}
    with ts(tenant_b.admin) as db:
        assert db.scalars(select(AuditLog.id).where(AuditLog.id == aid)).all() == []


def test_audit_log_is_append_only(tenant_a):
    with ts(tenant_a.admin) as db:
        db.execute(text("SELECT app.record_audit_event('equipment.created', 'equipment')"))
    for stmt in ("UPDATE audit_logs SET action = 'x.y'", "DELETE FROM audit_logs",
                 f"INSERT INTO audit_logs (company_id, action, entity_type) VALUES ('{tenant_a.company_id}', 'a.b', 'x')"):
        with raises_pg(pg.InsufficientPrivilege, "permission denied"):
            with ts(tenant_a.admin) as db:
                db.execute(text(stmt))


def test_audit_requires_tenant_context():
    from app.db.tenant import anonymous_session

    with raises_pg(pg.InsufficientPrivilege, "tenant context required"):
        with anonymous_session() as db:
            db.execute(text("SELECT app.record_audit_event('x.y', 'x')"))
