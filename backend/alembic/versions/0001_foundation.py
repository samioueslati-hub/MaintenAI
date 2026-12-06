"""Foundation: database privileges, app schema, extensions, context helpers.

Revision ID: 0001
Revises:
Create Date: 2026-12-06

Prerequisite: roles maintenai_owner / maintenai_app / maintenai_security exist
(docker/postgres/initdb/01-roles.sh or docs/database.md "Bootstrapping roles").
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Only the application role may connect besides the owner.
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
            EXECUTE format('GRANT CONNECT ON DATABASE %I TO maintenai_app', current_database());
        END
        $$;
        """
    )

    # Functions must never be executable by PUBLIC by default; every grant is explicit.
    op.execute("ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")

    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public")

    op.execute("CREATE SCHEMA app")
    op.execute("REVOKE ALL ON SCHEMA app FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA app TO maintenai_app, maintenai_security")
    # Needed so SECURITY DEFINER functions can be re-owned by maintenai_security.
    op.execute("GRANT CREATE ON SCHEMA app TO maintenai_security")

    # --- context accessors (raw, unverified values; see app.current_company_id() in 0002)
    op.execute(
        """
        CREATE FUNCTION app.current_user_id() RETURNS uuid
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, pg_temp
        AS $$ SELECT NULLIF(current_setting('app.current_user_id', true), '')::uuid $$;

        CREATE FUNCTION app.requested_company_id() RETURNS uuid
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, pg_temp
        AS $$ SELECT NULLIF(current_setting('app.current_company_id', true), '')::uuid $$;

        COMMENT ON FUNCTION app.current_user_id() IS
          'Authenticated user id asserted by the backend for this transaction (SET LOCAL app.current_user_id).';
        COMMENT ON FUNCTION app.requested_company_id() IS
          'Company requested for this transaction. UNVERIFIED - policies use app.current_company_id().';
        """
    )

    # --- utilities
    op.execute(
        """
        CREATE FUNCTION app.new_opaque_token() RETURNS text
        LANGUAGE sql VOLATILE
        SET search_path = pg_catalog, pg_temp
        AS $$ SELECT translate(encode(public.gen_random_bytes(24), 'base64'), '+/', '-_') $$;
        COMMENT ON FUNCTION app.new_opaque_token() IS
          '32-char URL-safe random token (192 bits). Used for equipment.qr_token.';

        CREATE FUNCTION app.set_updated_at() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            NEW.updated_at := now();
            RETURN NEW;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.set_updated_at()")
    op.execute("DROP FUNCTION IF EXISTS app.new_opaque_token()")
    op.execute("DROP FUNCTION IF EXISTS app.requested_company_id()")
    op.execute("DROP FUNCTION IF EXISTS app.current_user_id()")
    op.execute("DROP SCHEMA IF EXISTS app")
    op.execute("DROP EXTENSION IF EXISTS btree_gist")
    op.execute("DROP EXTENSION IF EXISTS pgcrypto")
    op.execute("ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC")
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM maintenai_app', current_database());
            EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO PUBLIC', current_database());
        END
        $$;
        """
    )
