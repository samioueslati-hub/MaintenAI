"""Identity, tenancy and RBAC tables; tenant-resolution, provisioning and reference functions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06 09:11:54.363909
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = r"""
-- =====================================================================
-- Verified tenant resolution.
-- SECURITY DEFINER + owned by maintenai_security (BYPASSRLS) so these
-- helpers can be called from inside RLS policies without recursing into
-- the policies of the tables they read. search_path is pinned and every
-- object is schema-qualified to prevent search_path hijacking.
-- =====================================================================
CREATE FUNCTION app.current_membership_id() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT m.id
    FROM public.company_memberships m
    JOIN public.users u ON u.id = m.user_id
    JOIN public.companies c ON c.id = m.company_id
    WHERE m.user_id = app.current_user_id()
      AND m.company_id = app.requested_company_id()
      AND m.status = 'active'
      AND u.is_active
      AND c.status = 'active'
$$;
COMMENT ON FUNCTION app.current_membership_id() IS
  'Active membership of app.current_user_id() in app.requested_company_id(); NULL if the user, company or membership is not active.';

CREATE FUNCTION app.current_company_id() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT m.company_id FROM public.company_memberships m
    WHERE m.id = app.current_membership_id()
$$;
COMMENT ON FUNCTION app.current_company_id() IS
  'VERIFIED tenant id used by every RLS policy. NULL (=> no rows) unless the requesting user holds an active membership.';

CREATE FUNCTION app.has_permission(p_code text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM public.company_memberships m
        JOIN public.role_permissions rp ON rp.company_id = m.company_id AND rp.role_id = m.role_id
        JOIN public.permissions p ON p.id = rp.permission_id
        WHERE m.id = app.current_membership_id()
          AND p.code = p_code
    )
$$;
COMMENT ON FUNCTION app.has_permission(text) IS
  'True when the verified current membership''s role grants the permission code.';

-- =====================================================================
-- Registration / login (no tenant context exists yet).
-- =====================================================================
CREATE FUNCTION app.register_user(
    p_email text, p_password_hash text, p_full_name text, p_preferred_language text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_id uuid;
BEGIN
    INSERT INTO public.users (email, password_hash, full_name, preferred_language)
    VALUES (btrim(p_email), p_password_hash, btrim(p_full_name), p_preferred_language)
    RETURNING id INTO v_id;
    RETURN v_id;
END
$$;
COMMENT ON FUNCTION app.register_user(text, text, text, text) IS
  'Creates a user. The caller must pass an already-hashed password (CHECK enforces modular-crypt format).';

CREATE FUNCTION app.get_login_user(p_email text)
RETURNS TABLE (user_id uuid, password_hash text, is_active boolean, is_platform_admin boolean)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.id, u.password_hash, u.is_active, u.is_platform_admin
    FROM public.users u
    WHERE lower(u.email) = lower(btrim(p_email))
$$;
COMMENT ON FUNCTION app.get_login_user(text) IS
  'Credential lookup for login only. Exposes the hash to the backend for verification; never return it to clients.';

-- =====================================================================
-- Company provisioning.
-- =====================================================================
CREATE FUNCTION app.validate_company_timezone() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    PERFORM now() AT TIME ZONE NEW.timezone;  -- raises 22023 for an unknown zone
    RETURN NEW;
END
$$;
CREATE TRIGGER trg_companies_validate_timezone
    BEFORE INSERT OR UPDATE OF timezone ON public.companies
    FOR EACH ROW EXECUTE FUNCTION app.validate_company_timezone();

CREATE FUNCTION app.create_company_with_owner(
    p_name text,
    p_slug text,
    p_country text DEFAULT 'TN',
    p_timezone text DEFAULT 'Africa/Tunis',
    p_default_language text DEFAULT 'fr'
) RETURNS uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_user uuid := app.current_user_id();
    v_company uuid;
    v_admin_role uuid;
BEGIN
    IF v_user IS NULL THEN
        RAISE EXCEPTION 'authenticated user context required' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.users WHERE id = v_user AND is_active) THEN
        RAISE EXCEPTION 'user is not active' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.companies (name, slug, country, timezone, default_language)
    VALUES (btrim(p_name), p_slug, p_country, p_timezone, p_default_language)
    RETURNING id INTO v_company;

    INSERT INTO public.roles (company_id, name, description, is_system, template_key)
    SELECT v_company, t.name, t.description, true, t.key
    FROM public.system_role_templates t;

    INSERT INTO public.role_permissions (company_id, role_id, permission_id)
    SELECT v_company, r.id, tp.permission_id
    FROM public.roles r
    JOIN public.system_role_template_permissions tp ON tp.template_key = r.template_key
    WHERE r.company_id = v_company;

    SELECT r.id INTO v_admin_role
    FROM public.roles r
    WHERE r.company_id = v_company AND r.template_key = 'company_admin';
    IF v_admin_role IS NULL THEN
        RAISE EXCEPTION 'system role templates are not seeded (run app.db.seed)'
            USING ERRCODE = '55000';
    END IF;

    INSERT INTO public.company_memberships (company_id, user_id, role_id, status)
    VALUES (v_company, v_user, v_admin_role, 'active');

    RETURN v_company;
END
$$;
COMMENT ON FUNCTION app.create_company_with_owner(text, text, text, text, text) IS
  'Creates a company, copies the system roles from templates and makes app.current_user_id() its Company Administrator.';

CREATE FUNCTION app.accept_company_invitation(p_token_hash text) RETURNS uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_user uuid := app.current_user_id();
    v_email text;
    v_inv public.company_invitations%ROWTYPE;
    v_membership uuid;
BEGIN
    IF v_user IS NULL THEN
        RAISE EXCEPTION 'authenticated user context required' USING ERRCODE = '42501';
    END IF;
    SELECT u.email INTO v_email FROM public.users u WHERE u.id = v_user AND u.is_active;
    IF v_email IS NULL THEN
        RAISE EXCEPTION 'user is not active' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_inv FROM public.company_invitations i
    WHERE i.token_hash = p_token_hash
    FOR UPDATE;

    -- One generic error for every failure mode: no oracle for token guessing.
    IF NOT FOUND
       OR v_inv.accepted_at IS NOT NULL
       OR v_inv.revoked_at IS NOT NULL
       OR v_inv.expires_at <= now()
       OR lower(v_inv.email) <> lower(v_email)
       OR NOT EXISTS (SELECT 1 FROM public.companies c WHERE c.id = v_inv.company_id AND c.status = 'active')
    THEN
        RAISE EXCEPTION 'invitation is invalid or expired' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.company_memberships (company_id, user_id, role_id, status)
    VALUES (v_inv.company_id, v_user, v_inv.role_id, 'active')
    RETURNING id INTO v_membership;  -- unique (company_id, user_id) rejects existing members

    UPDATE public.company_invitations
    SET accepted_at = now(), accepted_membership_id = v_membership
    WHERE id = v_inv.id;

    RETURN v_membership;
END
$$;
COMMENT ON FUNCTION app.accept_company_invitation(text) IS
  'Turns a valid, unexpired invitation addressed to the current user''s e-mail into an active membership.';

-- =====================================================================
-- Human-readable references (MR-2026-000001, WO-2026-000001).
-- =====================================================================
CREATE FUNCTION app.next_reference(p_company_id uuid, p_counter_key text, p_prefix text)
RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_year integer;
    v_next integer;
BEGIN
    IF p_company_id IS NULL OR p_company_id IS DISTINCT FROM app.current_company_id() THEN
        RAISE EXCEPTION 'reference requested outside the current tenant' USING ERRCODE = '42501';
    END IF;
    SELECT extract(year FROM now() AT TIME ZONE c.timezone)::integer INTO v_year
    FROM public.companies c WHERE c.id = p_company_id;

    INSERT INTO public.company_counters AS cc (company_id, counter_key, year, last_value)
    VALUES (p_company_id, p_counter_key, v_year, 1)
    ON CONFLICT (company_id, counter_key, year)
        DO UPDATE SET last_value = cc.last_value + 1
    RETURNING cc.last_value INTO v_next;

    RETURN format('%s-%s-%s', p_prefix, v_year, lpad(v_next::text, 6, '0'));
END
$$;
COMMENT ON FUNCTION app.next_reference(uuid, text, text) IS
  'Concurrency-safe per-company, per-year counter (row lock via ON CONFLICT DO UPDATE).';

CREATE FUNCTION app.assign_reference() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    -- Always server-assigned; a client-supplied reference is ignored.
    NEW.reference := app.next_reference(NEW.company_id, TG_ARGV[0], TG_ARGV[1]);
    RETURN NEW;
END
$$;

-- =====================================================================
-- Seed support: propagate template changes to existing companies.
-- Executable by maintenai_owner only (used by app.db.seed).
-- =====================================================================
CREATE FUNCTION app.sync_system_roles() RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_added_roles integer;
    v_added integer;
    v_removed integer;
BEGIN
    INSERT INTO public.roles (company_id, name, description, is_system, template_key)
    SELECT c.id, t.name, t.description, true, t.key
    FROM public.companies c CROSS JOIN public.system_role_templates t
    WHERE NOT EXISTS (
        SELECT 1 FROM public.roles r WHERE r.company_id = c.id AND r.template_key = t.key
    );
    GET DIAGNOSTICS v_added_roles = ROW_COUNT;

    INSERT INTO public.role_permissions (company_id, role_id, permission_id)
    SELECT r.company_id, r.id, tp.permission_id
    FROM public.roles r
    JOIN public.system_role_template_permissions tp ON tp.template_key = r.template_key
    WHERE r.is_system
    ON CONFLICT DO NOTHING;
    GET DIAGNOSTICS v_added = ROW_COUNT;

    DELETE FROM public.role_permissions rp
    USING public.roles r
    WHERE r.company_id = rp.company_id AND r.id = rp.role_id AND r.is_system
      AND NOT EXISTS (
          SELECT 1 FROM public.system_role_template_permissions tp
          WHERE tp.template_key = r.template_key AND tp.permission_id = rp.permission_id
      );
    GET DIAGNOSTICS v_removed = ROW_COUNT;

    RETURN v_added_roles + v_added + v_removed;
END
$$;

-- Hand SECURITY DEFINER functions to the dedicated owner role.
ALTER FUNCTION app.current_membership_id() OWNER TO maintenai_security;
ALTER FUNCTION app.current_company_id() OWNER TO maintenai_security;
ALTER FUNCTION app.has_permission(text) OWNER TO maintenai_security;
ALTER FUNCTION app.register_user(text, text, text, text) OWNER TO maintenai_security;
ALTER FUNCTION app.get_login_user(text) OWNER TO maintenai_security;
ALTER FUNCTION app.create_company_with_owner(text, text, text, text, text) OWNER TO maintenai_security;
ALTER FUNCTION app.accept_company_invitation(text) OWNER TO maintenai_security;
ALTER FUNCTION app.next_reference(uuid, text, text) OWNER TO maintenai_security;
ALTER FUNCTION app.sync_system_roles() OWNER TO maintenai_security;
"""

DOWNGRADE_SQL = r"""
-- Functions owned by maintenai_security can only be dropped by that role.
SET LOCAL ROLE maintenai_security;
DROP FUNCTION app.sync_system_roles();
DROP FUNCTION app.next_reference(uuid, text, text);
DROP FUNCTION app.accept_company_invitation(text);
DROP FUNCTION app.create_company_with_owner(text, text, text, text, text);
DROP FUNCTION app.get_login_user(text);
DROP FUNCTION app.register_user(text, text, text, text);
DROP FUNCTION app.has_permission(text);
DROP FUNCTION app.current_company_id();
DROP FUNCTION app.current_membership_id();
RESET ROLE;
DROP FUNCTION app.assign_reference();
DROP TRIGGER trg_companies_validate_timezone ON public.companies;
DROP FUNCTION app.validate_company_timezone();
"""


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('companies',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('slug', sa.String(length=63), nullable=False),
    sa.Column('country', sa.String(length=2), server_default='TN', nullable=False),
    sa.Column('timezone', sa.String(length=64), server_default='Africa/Tunis', nullable=False),
    sa.Column('default_language', sa.String(length=8), server_default='fr', nullable=False),
    sa.Column('status', sa.String(length=32), server_default='active', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("country ~ '^[A-Z]{2}$'", name=op.f('ck_companies_country_iso2')),
    sa.CheckConstraint("default_language IN ('fr', 'en', 'ar')", name=op.f('ck_companies_default_language_valid')),
    sa.CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name=op.f('ck_companies_slug_format')),
    sa.CheckConstraint("status IN ('active', 'suspended')", name=op.f('ck_companies_status_valid')),
    sa.CheckConstraint('length(btrim(name)) > 0', name=op.f('ck_companies_name_not_blank')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_companies')),
    sa.UniqueConstraint('slug', name=op.f('uq_companies_slug'))
    )
    op.create_table('permissions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('code', sa.String(length=100), nullable=False),
    sa.Column('description', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("code ~ '^[a-z_]+\\.[a-z_]+$'", name=op.f('ck_permissions_code_format')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_permissions')),
    sa.UniqueConstraint('code', name=op.f('uq_permissions_code'))
    )
    op.create_table('system_role_templates',
    sa.Column('key', sa.String(length=50), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('description', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("key ~ '^[a-z_]+$'", name=op.f('ck_system_role_templates_key_format')),
    sa.PrimaryKeyConstraint('key', name=op.f('pk_system_role_templates'))
    )
    op.create_table('users',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('full_name', sa.String(length=200), nullable=False),
    sa.Column('preferred_language', sa.String(length=8), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('is_platform_admin', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("position('@' in email) > 1", name=op.f('ck_users_email_format')),
    sa.CheckConstraint("preferred_language IS NULL OR preferred_language IN ('fr', 'en', 'ar')", name=op.f('ck_users_preferred_language_valid')),
    sa.CheckConstraint('length(btrim(full_name)) > 0', name=op.f('ck_users_full_name_not_blank')),
    sa.CheckConstraint("password_hash LIKE '$%' AND length(password_hash) >= 50", name=op.f('ck_users_password_hash_format')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users'))
    )
    op.create_index('uq_users_email_lower', 'users', [sa.literal_column('lower(email)')], unique=True)
    op.create_table('company_counters',
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('counter_key', sa.String(length=32), nullable=False),
    sa.Column('year', sa.Integer(), nullable=False),
    sa.Column('last_value', sa.Integer(), server_default='0', nullable=False),
    sa.CheckConstraint('last_value >= 0', name=op.f('ck_company_counters_last_value_non_negative')),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_company_counters_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('company_id', 'counter_key', 'year', name=op.f('pk_company_counters'))
    )
    op.create_table('password_reset_tokens',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('token_hash', sa.String(length=128), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('expires_at > created_at', name=op.f('ck_password_reset_tokens_expires_after_creation')),
    sa.CheckConstraint('length(token_hash) >= 32', name=op.f('ck_password_reset_tokens_token_hash_length')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_password_reset_tokens_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_password_reset_tokens')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_password_reset_tokens_token_hash'))
    )
    op.create_index('ix_password_reset_tokens_user_id', 'password_reset_tokens', ['user_id'], unique=False)
    op.create_table('roles',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('description', sa.String(length=255), nullable=True),
    sa.Column('is_system', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('template_key', sa.String(length=50), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('is_system = (template_key IS NOT NULL)', name=op.f('ck_roles_system_role_has_template')),
    sa.CheckConstraint('length(btrim(name)) > 0', name=op.f('ck_roles_name_not_blank')),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_roles_company_id_companies'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['template_key'], ['system_role_templates.key'], name=op.f('fk_roles_template_key_system_role_templates'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_roles')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_roles_company_id_id')),
    sa.UniqueConstraint('company_id', 'template_key', name=op.f('uq_roles_company_id_template_key'))
    )
    op.create_index('uq_roles_company_id_name_lower', 'roles', ['company_id', sa.literal_column('lower(name)')], unique=True)
    op.create_table('system_role_template_permissions',
    sa.Column('template_key', sa.String(length=50), nullable=False),
    sa.Column('permission_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['permission_id'], ['permissions.id'], name=op.f('fk_system_role_template_permissions_permission_id_permissions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['template_key'], ['system_role_templates.key'], name=op.f('fk_system_role_template_permissions_template_key_system_role_templates'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('template_key', 'permission_id', name=op.f('pk_system_role_template_permissions'))
    )
    op.create_table('company_memberships',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('role_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.String(length=32), server_default='active', nullable=False),
    sa.Column('joined_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('disabled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(status = 'disabled') = (disabled_at IS NOT NULL)", name=op.f('ck_company_memberships_disabled_at_consistent')),
    sa.CheckConstraint("status IN ('active', 'disabled')", name=op.f('ck_company_memberships_status_valid')),
    sa.ForeignKeyConstraint(['company_id', 'role_id'], ['roles.company_id', 'roles.id'], name=op.f('fk_company_memberships_company_id_role_id_roles'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_company_memberships_company_id_companies'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_company_memberships_user_id_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_company_memberships')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_company_memberships_company_id_id')),
    sa.UniqueConstraint('company_id', 'user_id', name=op.f('uq_company_memberships_company_id_user_id'))
    )
    op.create_index('ix_company_memberships_company_id_role_id', 'company_memberships', ['company_id', 'role_id'], unique=False)
    op.create_index('ix_company_memberships_user_id', 'company_memberships', ['user_id'], unique=False)
    op.create_table('role_permissions',
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('role_id', sa.Uuid(), nullable=False),
    sa.Column('permission_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['company_id', 'role_id'], ['roles.company_id', 'roles.id'], name=op.f('fk_role_permissions_company_id_role_id_roles'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_role_permissions_company_id_companies'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['permission_id'], ['permissions.id'], name=op.f('fk_role_permissions_permission_id_permissions'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('role_id', 'permission_id', name=op.f('pk_role_permissions'))
    )
    op.create_index('ix_role_permissions_company_id_role_id', 'role_permissions', ['company_id', 'role_id'], unique=False)
    op.create_index('ix_role_permissions_permission_id', 'role_permissions', ['permission_id'], unique=False)
    op.create_table('company_invitations',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('company_id', sa.Uuid(), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('role_id', sa.Uuid(), nullable=False),
    sa.Column('invited_by_membership_id', sa.Uuid(), nullable=True),
    sa.Column('token_hash', sa.String(length=128), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('accepted_membership_id', sa.Uuid(), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("position('@' in email) > 1", name=op.f('ck_company_invitations_email_format')),
    sa.CheckConstraint('(accepted_at IS NULL) = (accepted_membership_id IS NULL)', name=op.f('ck_company_invitations_acceptance_consistent')),
    sa.CheckConstraint('NOT (accepted_at IS NOT NULL AND revoked_at IS NOT NULL)', name=op.f('ck_company_invitations_single_outcome')),
    sa.CheckConstraint('length(token_hash) >= 32', name=op.f('ck_company_invitations_token_hash_length')),
    sa.ForeignKeyConstraint(['company_id', 'accepted_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_company_invitations_company_id_accepted_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'invited_by_membership_id'], ['company_memberships.company_id', 'company_memberships.id'], name=op.f('fk_company_invitations_company_id_invited_by_membership_id_company_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id', 'role_id'], ['roles.company_id', 'roles.id'], name=op.f('fk_company_invitations_company_id_role_id_roles'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_company_invitations_company_id_companies'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_company_invitations')),
    sa.UniqueConstraint('company_id', 'id', name=op.f('uq_company_invitations_company_id_id')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_company_invitations_token_hash'))
    )
    op.create_index('uq_company_invitations_pending_email', 'company_invitations', ['company_id', sa.literal_column('lower(email)')], unique=True, postgresql_where=sa.text('accepted_at IS NULL AND revoked_at IS NULL'))
    # ### end Alembic commands ###
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index('uq_company_invitations_pending_email', table_name='company_invitations', postgresql_where=sa.text('accepted_at IS NULL AND revoked_at IS NULL'))
    op.drop_table('company_invitations')
    op.drop_index('ix_role_permissions_permission_id', table_name='role_permissions')
    op.drop_index('ix_role_permissions_company_id_role_id', table_name='role_permissions')
    op.drop_table('role_permissions')
    op.drop_index('ix_company_memberships_user_id', table_name='company_memberships')
    op.drop_index('ix_company_memberships_company_id_role_id', table_name='company_memberships')
    op.drop_table('company_memberships')
    op.drop_table('system_role_template_permissions')
    op.drop_index('uq_roles_company_id_name_lower', table_name='roles')
    op.drop_table('roles')
    op.drop_index('ix_password_reset_tokens_user_id', table_name='password_reset_tokens')
    op.drop_table('password_reset_tokens')
    op.drop_table('company_counters')
    op.drop_index('uq_users_email_lower', table_name='users')
    op.drop_table('users')
    op.drop_table('system_role_templates')
    op.drop_table('permissions')
    op.drop_table('companies')
    # ### end Alembic commands ###
