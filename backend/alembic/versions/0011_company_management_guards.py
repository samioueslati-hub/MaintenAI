"""Company management guards: permission-gated invitations, at least one administrator.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-06

1. company_invitations had the generic tenant_isolation policy, so any member (even a
   viewer) could read token hashes and create/revoke invitations with direct SQL. It is
   replaced by policies that require user.manage, and an INSERT must name the caller's
   own membership as the inviter. Acceptance is unaffected (app.accept_company_invitation
   is SECURITY DEFINER).

2. A company must always keep at least one active member holding the system
   "company_admin" role. A trigger on company_memberships enforces it under a per-company
   advisory lock, so two administrators demoting each other concurrently cannot both
   succeed. The violation is reported as SQLSTATE 23514 with constraint name
   company_requires_admin.

No table, column or grant changes; downgrade restores the 0010 state exactly.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VERIFIED_TENANT = "company_id = (SELECT app.current_company_id())"
MANAGE = "(SELECT app.has_permission('user.manage'))"

UPGRADE_SQL = f"""
-- ---------------------------------------------------------------- invitations
DROP POLICY tenant_isolation ON public.company_invitations;

CREATE POLICY invitations_select ON public.company_invitations FOR SELECT TO maintenai_app
    USING ({VERIFIED_TENANT} AND {MANAGE});
CREATE POLICY invitations_insert ON public.company_invitations FOR INSERT TO maintenai_app
    WITH CHECK ({VERIFIED_TENANT} AND {MANAGE}
                AND invited_by_membership_id = (SELECT app.current_membership_id()));
CREATE POLICY invitations_update ON public.company_invitations FOR UPDATE TO maintenai_app
    USING ({VERIFIED_TENANT} AND {MANAGE})
    WITH CHECK ({VERIFIED_TENANT});

-- ---------------------------------------------------------------- last administrator
CREATE FUNCTION app.trg_company_requires_admin() RETURNS trigger
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    -- Only a change that removes an active administrator can violate the rule.
    IF OLD.status <> 'active' OR NOT EXISTS (
        SELECT 1 FROM public.roles r
        WHERE r.company_id = OLD.company_id AND r.id = OLD.role_id
          AND r.template_key = 'company_admin'
    ) THEN
        RETURN NULL;
    END IF;

    -- Serialise administrator changes per company; the check below runs with a fresh
    -- snapshot taken after the lock, so it sees concurrent transactions that committed.
    PERFORM pg_advisory_xact_lock(hashtextextended('company_admins:' || OLD.company_id::text, 0));

    IF NOT EXISTS (
        SELECT 1
        FROM public.company_memberships m
        JOIN public.roles r ON r.company_id = m.company_id AND r.id = m.role_id
        WHERE m.company_id = OLD.company_id
          AND m.status = 'active'
          AND r.template_key = 'company_admin'
    ) THEN
        RAISE EXCEPTION 'a company must keep at least one active Company Administrator'
            USING ERRCODE = '23514', CONSTRAINT = 'company_requires_admin';
    END IF;
    RETURN NULL;
END
$$;
COMMENT ON FUNCTION app.trg_company_requires_admin() IS
  'Rejects membership changes that leave a company without an active Company Administrator.';

CREATE TRIGGER trg_company_memberships_requires_admin
    AFTER UPDATE OF role_id, status ON public.company_memberships
    FOR EACH ROW EXECUTE FUNCTION app.trg_company_requires_admin();

ALTER FUNCTION app.trg_company_requires_admin() OWNER TO maintenai_security;
SET LOCAL ROLE maintenai_security;
REVOKE ALL ON FUNCTION app.trg_company_requires_admin() FROM PUBLIC;
RESET ROLE;
"""

DOWNGRADE_SQL = f"""
DROP TRIGGER trg_company_memberships_requires_admin ON public.company_memberships;
SET LOCAL ROLE maintenai_security;
DROP FUNCTION app.trg_company_requires_admin();
RESET ROLE;

DROP POLICY invitations_update ON public.company_invitations;
DROP POLICY invitations_insert ON public.company_invitations;
DROP POLICY invitations_select ON public.company_invitations;
CREATE POLICY tenant_isolation ON public.company_invitations AS PERMISSIVE FOR ALL TO maintenai_app
    USING ({VERIFIED_TENANT}) WITH CHECK ({VERIFIED_TENANT});
"""


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
