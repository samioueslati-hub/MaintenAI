"""Security: row-level security policies, privileges, updated_at triggers.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-06

Everything a future migration must repeat for a NEW company-owned table:
  1. ENABLE + FORCE ROW LEVEL SECURITY
  2. CREATE POLICY tenant_isolation (see _standard_policy)
  3. GRANT the minimum DML to maintenai_app (column lists for UPDATE)
  4. updated_at trigger if the table has updated_at
tests/test_schema_guards.py fails if 1-2 are missing.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP = "maintenai_app"
SECURITY = "maintenai_security"
OWNER = "maintenai_owner"

VERIFIED_TENANT = "company_id = (SELECT app.current_company_id())"

# Tables with the plain tenant_isolation policy (ALL commands).
STANDARD_TENANT_TABLES = [
    "company_invitations", "company_counters",
    "departments", "equipment_categories", "equipment", "equipment_documents",
    "maintenance_requests", "maintenance_request_status_history",
    "maintenance_request_attachments", "maintenance_plans", "maintenance_plan_tasks",
    "work_orders", "work_order_status_history", "work_order_assignments", "work_order_tasks",
    "work_order_comments", "interventions", "equipment_downtime_events",
    "spare_parts", "intervention_parts", "inventory_transactions",
    "iot_devices", "sensors", "sensor_measurements", "anomaly_alerts",
]

# Tables with bespoke policies (defined below).
SPECIAL_RLS_TABLES = [
    "users", "companies", "roles", "role_permissions", "company_memberships",
    "notifications", "audit_logs",
]

GLOBAL_REFERENCE_TABLES = ["permissions", "system_role_templates", "system_role_template_permissions"]

# Never updatable by the application on any table.
IMMUTABLE_COLUMNS = {"id", "company_id", "created_at", "updated_at"}

# table -> (privileges, extra immutable columns for UPDATE). "UPDATE" uses a column list.
APP_PRIVILEGES: dict[str, tuple[list[str], set[str]]] = {
    # identity
    "users": (["SELECT", "UPDATE"], {"email", "is_active", "is_platform_admin"}),
    "companies": (["SELECT", "UPDATE"], {"slug", "status"}),
    "roles": (["SELECT", "INSERT", "UPDATE", "DELETE"], {"is_system", "template_key"}),
    "role_permissions": (["SELECT", "INSERT", "DELETE"], set()),
    "company_memberships": (["SELECT", "UPDATE"], {"user_id", "joined_at"}),
    "company_invitations": (
        ["SELECT", "INSERT", "UPDATE"],
        {"email", "role_id", "invited_by_membership_id", "token_hash", "expires_at",
         "accepted_at", "accepted_membership_id"},
    ),
    "company_counters": (["SELECT"], set()),
    "password_reset_tokens": (["SELECT", "INSERT", "UPDATE"], {"user_id", "token_hash", "expires_at"}),
    "permissions": (["SELECT"], set()),
    "system_role_templates": (["SELECT"], set()),
    "system_role_template_permissions": (["SELECT"], set()),
    # equipment
    "departments": (["SELECT", "INSERT", "UPDATE", "DELETE"], set()),
    "equipment_categories": (["SELECT", "INSERT", "UPDATE", "DELETE"], set()),
    "equipment": (["SELECT", "INSERT", "UPDATE", "DELETE"], set()),
    "equipment_documents": (["SELECT", "INSERT", "UPDATE", "DELETE"], {"equipment_id", "storage_key"}),
    # maintenance
    "maintenance_requests": (
        ["SELECT", "INSERT", "UPDATE"], {"reference", "requested_by_membership_id"}
    ),
    "maintenance_request_status_history": (["SELECT"], set()),
    "maintenance_request_attachments": (["SELECT", "INSERT", "DELETE"], set()),
    "maintenance_plans": (["SELECT", "INSERT", "UPDATE", "DELETE"], set()),
    "maintenance_plan_tasks": (["SELECT", "INSERT", "UPDATE", "DELETE"], {"plan_id"}),
    # work orders
    "work_orders": (
        ["SELECT", "INSERT", "UPDATE"],
        {"reference", "plan_id", "plan_due_date", "request_id", "created_by_membership_id"},
    ),
    "work_order_status_history": (["SELECT"], set()),
    "work_order_assignments": (["SELECT", "INSERT", "DELETE"], set()),
    "work_order_tasks": (
        ["SELECT", "INSERT", "UPDATE", "DELETE"], {"work_order_id", "source_plan_task_id"}
    ),
    "work_order_comments": (["SELECT", "INSERT", "UPDATE"], {"work_order_id", "author_membership_id"}),
    "interventions": (["SELECT", "INSERT", "UPDATE"], {"work_order_id"}),
    "equipment_downtime_events": (["SELECT", "INSERT", "UPDATE"], {"equipment_id"}),
    # inventory (spare_parts INSERT is column-restricted below)
    "spare_parts": (["SELECT", "UPDATE", "DELETE"], {"quantity_on_hand"}),
    "intervention_parts": (["SELECT", "INSERT"], set()),
    "inventory_transactions": (["SELECT", "INSERT"], set()),
    # notifications / audit
    "notifications": (["SELECT", "UPDATE"], {
        "membership_id", "type", "title", "message", "entity_type", "entity_id"}),
    "audit_logs": (["SELECT"], set()),
    # iot
    "iot_devices": (["SELECT", "INSERT", "UPDATE"], set()),
    "sensors": (["SELECT", "INSERT", "UPDATE"], {"device_id"}),
    "sensor_measurements": (["SELECT", "INSERT"], set()),
    "anomaly_alerts": (["SELECT", "INSERT", "UPDATE"], {"equipment_id", "sensor_id"}),
}

# Exactly what the SECURITY DEFINER functions touch.
SECURITY_PRIVILEGES: dict[str, list[str]] = {
    "users": ["SELECT", "INSERT"],
    "companies": ["SELECT", "INSERT"],
    "company_memberships": ["SELECT", "INSERT"],
    "company_invitations": ["SELECT", "UPDATE"],
    "company_counters": ["SELECT", "INSERT", "UPDATE"],
    "roles": ["SELECT", "INSERT"],
    "role_permissions": ["SELECT", "INSERT", "DELETE"],
    "permissions": ["SELECT"],
    "system_role_templates": ["SELECT"],
    "system_role_template_permissions": ["SELECT"],
    "maintenance_request_status_history": ["INSERT"],
    "work_order_status_history": ["INSERT"],
    "spare_parts": ["SELECT", "UPDATE"],
    # SELECT is required for INSERT ... RETURNING id.
    "notifications": ["SELECT", "INSERT"],
    "audit_logs": ["SELECT", "INSERT"],
}

APP_FUNCTIONS = [
    "app.current_user_id()",
    "app.requested_company_id()",
    "app.current_membership_id()",
    "app.current_company_id()",
    "app.has_permission(text)",
    "app.new_opaque_token()",
    "app.register_user(text, text, text, text)",
    "app.get_login_user(text)",
    "app.create_company_with_owner(text, text, text, text, text)",
    "app.accept_company_invitation(text)",
    "app.next_reference(uuid, text, text)",
    "app.create_work_order_from_plan(uuid, date)",
    "app.create_notification(uuid, text, text, text, text, uuid)",
    "app.record_audit_event(text, text, uuid, jsonb, inet)",
]
SECURITY_FUNCTIONS = [
    "app.current_user_id()",
    "app.requested_company_id()",
    "app.current_membership_id()",
]
OWNER_FUNCTIONS = ["app.sync_system_roles()"]


def _columns(table: str) -> list[str]:
    rows = op.get_bind().execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t ORDER BY ordinal_position"
        ),
        {"t": table},
    )
    return [r[0] for r in rows]


def _all_app_functions() -> list[str]:
    rows = op.get_bind().execute(
        text(
            "SELECT p.oid::regprocedure::text FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'app'"
        )
    )
    return [r[0] for r in rows]


def _as_function_owner(fn: str, statement: str) -> None:
    """GRANT/REVOKE on a function only works for its owner (otherwise PostgreSQL merely
    warns). SECURITY DEFINER functions belong to maintenai_security, so switch role."""
    owner = op.get_bind().execute(
        text("SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid = CAST(:fn AS regprocedure)"),
        {"fn": fn},
    ).scalar_one()
    if owner == SECURITY:
        op.execute(f"SET LOCAL ROLE {SECURITY}")
        op.execute(statement)
        op.execute("RESET ROLE")
    else:
        op.execute(statement)


def _standard_policy(table: str) -> None:
    op.execute(
        f"CREATE POLICY tenant_isolation ON public.{table} AS PERMISSIVE FOR ALL TO {APP} "
        f"USING ({VERIFIED_TENANT}) WITH CHECK ({VERIFIED_TENANT})"
    )


def _special_policies() -> None:
    # users: global rows. Visible to themselves and to members of the verified company.
    op.execute(f"""
        CREATE POLICY users_select ON public.users FOR SELECT TO {APP}
        USING (
            id = (SELECT app.current_user_id())
            OR EXISTS (
                SELECT 1 FROM public.company_memberships m
                WHERE m.user_id = users.id
                  AND m.company_id = (SELECT app.current_company_id())
            )
        );
        CREATE POLICY users_update_self ON public.users FOR UPDATE TO {APP}
        USING (id = (SELECT app.current_user_id()))
        WITH CHECK (id = (SELECT app.current_user_id()));
    """)
    # companies: visible to the verified tenant and (for the company picker) to any company
    # the user has a membership in. Editable only with company.manage.
    op.execute(f"""
        CREATE POLICY companies_select ON public.companies FOR SELECT TO {APP}
        USING (
            id = (SELECT app.current_company_id())
            OR EXISTS (
                SELECT 1 FROM public.company_memberships m
                WHERE m.company_id = companies.id
                  AND m.user_id = (SELECT app.current_user_id())
            )
        );
        CREATE POLICY companies_update ON public.companies FOR UPDATE TO {APP}
        USING (id = (SELECT app.current_company_id()) AND (SELECT app.has_permission('company.manage')))
        WITH CHECK (id = (SELECT app.current_company_id()));
    """)
    # memberships: tenant-wide read, plus a user's own memberships across companies.
    op.execute(f"""
        CREATE POLICY memberships_select_tenant ON public.company_memberships FOR SELECT TO {APP}
        USING ({VERIFIED_TENANT});
        CREATE POLICY memberships_select_own ON public.company_memberships FOR SELECT TO {APP}
        USING (user_id = (SELECT app.current_user_id()));
        CREATE POLICY memberships_update ON public.company_memberships FOR UPDATE TO {APP}
        USING ({VERIFIED_TENANT} AND (SELECT app.has_permission('user.manage')))
        WITH CHECK ({VERIFIED_TENANT});
    """)
    # roles: system roles are read-only for the application.
    op.execute(f"""
        CREATE POLICY roles_select ON public.roles FOR SELECT TO {APP}
        USING ({VERIFIED_TENANT});
        CREATE POLICY roles_insert ON public.roles FOR INSERT TO {APP}
        WITH CHECK ({VERIFIED_TENANT} AND NOT is_system AND (SELECT app.has_permission('role.manage')));
        CREATE POLICY roles_update ON public.roles FOR UPDATE TO {APP}
        USING ({VERIFIED_TENANT} AND NOT is_system AND (SELECT app.has_permission('role.manage')))
        WITH CHECK ({VERIFIED_TENANT} AND NOT is_system);
        CREATE POLICY roles_delete ON public.roles FOR DELETE TO {APP}
        USING ({VERIFIED_TENANT} AND NOT is_system AND (SELECT app.has_permission('role.manage')));
    """)
    custom_role = (
        "EXISTS (SELECT 1 FROM public.roles r WHERE r.company_id = role_permissions.company_id "
        "AND r.id = role_permissions.role_id AND NOT r.is_system)"
    )
    op.execute(f"""
        CREATE POLICY role_permissions_select ON public.role_permissions FOR SELECT TO {APP}
        USING ({VERIFIED_TENANT});
        CREATE POLICY role_permissions_insert ON public.role_permissions FOR INSERT TO {APP}
        WITH CHECK ({VERIFIED_TENANT} AND {custom_role} AND (SELECT app.has_permission('role.manage')));
        CREATE POLICY role_permissions_delete ON public.role_permissions FOR DELETE TO {APP}
        USING ({VERIFIED_TENANT} AND {custom_role} AND (SELECT app.has_permission('role.manage')));
    """)
    # notifications: private to the recipient membership. Inserted via app.create_notification.
    op.execute(f"""
        CREATE POLICY notifications_recipient ON public.notifications FOR SELECT TO {APP}
        USING ({VERIFIED_TENANT} AND membership_id = (SELECT app.current_membership_id()));
        CREATE POLICY notifications_mark_read ON public.notifications FOR UPDATE TO {APP}
        USING ({VERIFIED_TENANT} AND membership_id = (SELECT app.current_membership_id()))
        WITH CHECK ({VERIFIED_TENANT} AND membership_id = (SELECT app.current_membership_id()));
    """)
    # work orders (FR-09 "Technicians can update only authorized work orders"): a RESTRICTIVE
    # policy ANDed with tenant_isolation. Managers need work_order.manage; technicians need
    # work_order.execute AND an assignment to that work order.
    op.execute(f"""
        CREATE POLICY work_orders_update_authorized ON public.work_orders AS RESTRICTIVE
        FOR UPDATE TO {APP}
        USING (
            (SELECT app.has_permission('work_order.manage'))
            OR (
                (SELECT app.has_permission('work_order.execute'))
                AND EXISTS (
                    SELECT 1 FROM public.work_order_assignments a
                    WHERE a.company_id = work_orders.company_id
                      AND a.work_order_id = work_orders.id
                      AND a.membership_id = (SELECT app.current_membership_id())
                )
            )
        );
    """)
    # audit logs: read requires audit.view. Inserted via app.record_audit_event.
    op.execute(f"""
        CREATE POLICY audit_logs_select ON public.audit_logs FOR SELECT TO {APP}
        USING ({VERIFIED_TENANT} AND (SELECT app.has_permission('audit.view')));
    """)


def upgrade() -> None:
    # --- 1. Row-level security ------------------------------------------------------------
    for table in STANDARD_TENANT_TABLES + SPECIAL_RLS_TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        # FORCE: the table owner (maintenai_owner) is subject to RLS too; with no policy
        # for that role it sees no tenant rows at all.
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
    for table in STANDARD_TENANT_TABLES:
        _standard_policy(table)
    _special_policies()

    # --- 2. Table privileges ---------------------------------------------------------------
    for table, (privileges, extra_immutable) in APP_PRIVILEGES.items():
        simple = [p for p in privileges if p != "UPDATE"]
        if simple:
            op.execute(f"GRANT {', '.join(simple)} ON public.{table} TO {APP}")
        if "UPDATE" in privileges:
            cols = [c for c in _columns(table) if c not in IMMUTABLE_COLUMNS | extra_immutable]
            op.execute(f"GRANT UPDATE ({', '.join(cols)}) ON public.{table} TO {APP}")
    # spare_parts: INSERT without quantity_on_hand (stock starts at 0; use the ledger).
    insert_cols = [c for c in _columns("spare_parts") if c not in {"quantity_on_hand", "updated_at"}]
    op.execute(f"GRANT INSERT ({', '.join(insert_cols)}) ON public.spare_parts TO {APP}")

    for table, privileges in SECURITY_PRIVILEGES.items():
        op.execute(f"GRANT {', '.join(privileges)} ON public.{table} TO {SECURITY}")

    # --- 3. Function privileges ------------------------------------------------------------
    for fn in _all_app_functions():
        _as_function_owner(fn, f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    for fn in APP_FUNCTIONS:
        _as_function_owner(fn, f"GRANT EXECUTE ON FUNCTION {fn} TO {APP}")
    for fn in SECURITY_FUNCTIONS:
        _as_function_owner(fn, f"GRANT EXECUTE ON FUNCTION {fn} TO {SECURITY}")
    for fn in OWNER_FUNCTIONS:
        _as_function_owner(fn, f"GRANT EXECUTE ON FUNCTION {fn} TO {OWNER}")

    # --- 4. updated_at triggers ------------------------------------------------------------
    tables = op.get_bind().execute(
        text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'updated_at' ORDER BY table_name"
        )
    ).scalars().all()
    for table in tables:
        op.execute(
            f"CREATE TRIGGER trg_{table}_updated_at BEFORE UPDATE ON public.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION app.set_updated_at()"
        )


def downgrade() -> None:
    bind = op.get_bind()
    for (trigger, table) in bind.execute(
        text(
            "SELECT t.tgname, c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND t.tgname LIKE 'trg\\_%\\_updated\\_at' AND NOT t.tgisinternal"
        )
    ).all():
        op.execute(f"DROP TRIGGER {trigger} ON public.{table}")

    for fn in OWNER_FUNCTIONS:
        _as_function_owner(fn, f"REVOKE EXECUTE ON FUNCTION {fn} FROM {OWNER}")
    for fn in SECURITY_FUNCTIONS:
        _as_function_owner(fn, f"REVOKE EXECUTE ON FUNCTION {fn} FROM {SECURITY}")
    for fn in APP_FUNCTIONS:
        _as_function_owner(fn, f"REVOKE EXECUTE ON FUNCTION {fn} FROM {APP}")

    for table in APP_PRIVILEGES:
        op.execute(f"REVOKE ALL ON public.{table} FROM {APP}")
    for table in SECURITY_PRIVILEGES:
        op.execute(f"REVOKE ALL ON public.{table} FROM {SECURITY}")

    for (policy, table) in bind.execute(
        text("SELECT policyname, tablename FROM pg_policies WHERE schemaname = 'public'")
    ).all():
        op.execute(f"DROP POLICY {policy} ON public.{table}")
    for table in STANDARD_TENANT_TABLES + SPECIAL_RLS_TABLES:
        op.execute(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
