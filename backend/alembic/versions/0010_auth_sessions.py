"""Authentication sessions, rotating refresh tokens and login throttling (additive only).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-06 09:38:01.113974
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0010'
down_revision: str | None = '0009'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = r"""
-- =====================================================================
-- Row-level security: forced, and no write policies at all. The application
-- reads its own sessions; every write goes through the functions below.
-- =====================================================================
ALTER TABLE public.auth_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_sessions FORCE ROW LEVEL SECURITY;
ALTER TABLE public.refresh_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.refresh_tokens FORCE ROW LEVEL SECURITY;
ALTER TABLE public.auth_throttle ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_throttle FORCE ROW LEVEL SECURITY;

CREATE POLICY auth_sessions_select_own ON public.auth_sessions FOR SELECT TO maintenai_app
    USING (user_id = (SELECT app.current_user_id()));

GRANT SELECT ON public.auth_sessions TO maintenai_app;
-- refresh_tokens and auth_throttle: no privileges for maintenai_app.

GRANT SELECT, INSERT, UPDATE ON public.auth_sessions TO maintenai_security;
GRANT SELECT, INSERT, UPDATE ON public.refresh_tokens TO maintenai_security;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.auth_throttle TO maintenai_security;

-- =====================================================================
-- Sessions and refresh tokens.
-- =====================================================================
CREATE FUNCTION app.create_auth_session(
    p_user_id uuid,
    p_refresh_hash text,
    p_refresh_expires_at timestamptz,
    p_session_expires_at timestamptz,
    p_user_agent text DEFAULT NULL,
    p_ip_address inet DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_session uuid;
BEGIN
    -- p_user_id must come from a credential verification performed by the backend, which
    -- then opens a user session for it: a connection can only start sessions for the
    -- identity it has established, never for an arbitrary user id.
    IF p_user_id IS DISTINCT FROM app.current_user_id() THEN
        RAISE EXCEPTION 'session user mismatch' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user_id AND u.is_active) THEN
        RAISE EXCEPTION 'user is not active' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.auth_sessions (user_id, expires_at, user_agent, ip_address)
    VALUES (p_user_id, p_session_expires_at, left(p_user_agent, 512), p_ip_address)
    RETURNING id INTO v_session;

    INSERT INTO public.refresh_tokens (session_id, token_hash, expires_at)
    VALUES (v_session, p_refresh_hash, least(p_refresh_expires_at, p_session_expires_at));

    RETURN v_session;
END
$$;
COMMENT ON FUNCTION app.create_auth_session(uuid, text, timestamptz, timestamptz, text, inet) IS
  'Creates a login session and its first refresh token atomically.';

CREATE FUNCTION app.rotate_refresh_token(
    p_old_hash text,
    p_new_hash text,
    p_new_expires_at timestamptz,
    p_grace interval
) RETURNS TABLE (status text, session_id uuid, user_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_token public.refresh_tokens%ROWTYPE;
    v_session public.auth_sessions%ROWTYPE;
    v_user_active boolean;
    v_new uuid;
BEGIN
    -- Row locks serialise concurrent presentations of the same token.
    SELECT t.* INTO v_token FROM public.refresh_tokens t
    WHERE t.token_hash = p_old_hash
    FOR UPDATE;
    IF NOT FOUND THEN
        RETURN QUERY SELECT 'invalid'::text, NULL::uuid, NULL::uuid;
        RETURN;
    END IF;

    SELECT s.* INTO v_session FROM public.auth_sessions s
    WHERE s.id = v_token.session_id
    FOR UPDATE;
    SELECT u.is_active INTO v_user_active FROM public.users u WHERE u.id = v_session.user_id;

    IF v_session.revoked_at IS NOT NULL OR v_session.expires_at <= now() OR NOT v_user_active THEN
        RETURN QUERY SELECT 'invalid'::text, v_session.id, v_session.user_id;
        RETURN;
    END IF;

    IF v_token.used_at IS NOT NULL THEN
        IF now() - v_token.used_at <= p_grace THEN
            -- Benign race (two tabs refreshing at once): no tokens, no revocation.
            RETURN QUERY SELECT 'conflict'::text, v_session.id, v_session.user_id;
        ELSE
            -- A rotated token came back: assume theft and kill the whole session.
            UPDATE public.auth_sessions
            SET revoked_at = now(), revoked_reason = 'reuse_detected'
            WHERE id = v_session.id;
            RETURN QUERY SELECT 'reused_revoked'::text, v_session.id, v_session.user_id;
        END IF;
        RETURN;
    END IF;

    IF v_token.expires_at <= now() THEN
        RETURN QUERY SELECT 'expired'::text, v_session.id, v_session.user_id;
        RETURN;
    END IF;

    INSERT INTO public.refresh_tokens (session_id, token_hash, expires_at)
    VALUES (v_session.id, p_new_hash, least(p_new_expires_at, v_session.expires_at))
    RETURNING id INTO v_new;

    UPDATE public.refresh_tokens SET used_at = now(), replaced_by_id = v_new WHERE id = v_token.id;
    UPDATE public.auth_sessions SET last_used_at = now() WHERE id = v_session.id;

    RETURN QUERY SELECT 'rotated'::text, v_session.id, v_session.user_id;
END
$$;
COMMENT ON FUNCTION app.rotate_refresh_token(text, text, timestamptz, interval) IS
  'Single-use rotation with reuse detection. Returns a status instead of raising so a reuse revocation commits.';

CREATE FUNCTION app.auth_session_is_active(p_session_id uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM public.auth_sessions s
        JOIN public.users u ON u.id = s.user_id
        WHERE s.id = p_session_id
          AND s.user_id = app.current_user_id()
          AND s.revoked_at IS NULL
          AND s.expires_at > now()
          AND u.is_active
    )
$$;
COMMENT ON FUNCTION app.auth_session_is_active(uuid) IS
  'True when the session belongs to app.current_user_id(), is neither revoked nor expired, and the user is active.';

CREATE FUNCTION app.revoke_auth_session(p_session_id uuid, p_reason text) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_count integer;
BEGIN
    UPDATE public.auth_sessions
    SET revoked_at = now(), revoked_reason = p_reason
    WHERE id = p_session_id
      AND user_id = app.current_user_id()
      AND revoked_at IS NULL;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count > 0;
END
$$;

CREATE FUNCTION app.revoke_auth_session_by_refresh(p_refresh_hash text, p_reason text)
RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_count integer;
BEGIN
    -- Only the current (unused, unexpired) token of a session may log it out.
    UPDATE public.auth_sessions s
    SET revoked_at = now(), revoked_reason = p_reason
    FROM public.refresh_tokens t
    WHERE t.token_hash = p_refresh_hash
      AND t.session_id = s.id
      AND t.used_at IS NULL
      AND t.expires_at > now()
      AND s.revoked_at IS NULL;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count > 0;
END
$$;

CREATE FUNCTION app.revoke_user_sessions(p_except_session_id uuid, p_reason text)
RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_user uuid := app.current_user_id();
    v_count integer;
BEGIN
    IF v_user IS NULL THEN
        RAISE EXCEPTION 'authenticated user context required' USING ERRCODE = '42501';
    END IF;
    UPDATE public.auth_sessions
    SET revoked_at = now(), revoked_reason = p_reason
    WHERE user_id = v_user
      AND revoked_at IS NULL
      AND id IS DISTINCT FROM p_except_session_id;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END
$$;

-- =====================================================================
-- Throttling. Keys are HMAC-SHA256 hex digests computed by the backend.
-- =====================================================================
CREATE FUNCTION app.auth_throttle_blocked_until(p_scopes text[], p_keys text[])
RETURNS timestamptz
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT max(t.blocked_until)
    FROM public.auth_throttle t
    JOIN unnest(p_scopes, p_keys) AS k(scope, key_hash)
      ON t.scope = k.scope AND t.key_hash = k.key_hash
    WHERE t.blocked_until > now()
$$;

CREATE FUNCTION app.auth_throttle_hit(
    p_scope text,
    p_key text,
    p_window interval,
    p_threshold integer,
    p_base_block interval,
    p_max_block interval
) RETURNS timestamptz
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_row public.auth_throttle%ROWTYPE;
    v_block interval;
BEGIN
    INSERT INTO public.auth_throttle AS t (scope, key_hash, window_started_at, failure_count, block_level, updated_at)
    VALUES (p_scope, p_key, now(), 1, 0, now())
    ON CONFLICT (scope, key_hash) DO UPDATE SET
        -- A full quiet window resets the escalation level.
        block_level = CASE WHEN t.updated_at + p_window <= now() THEN 0 ELSE t.block_level END,
        failure_count = CASE WHEN t.window_started_at + p_window <= now() THEN 1 ELSE t.failure_count + 1 END,
        window_started_at = CASE WHEN t.window_started_at + p_window <= now() THEN now() ELSE t.window_started_at END,
        updated_at = now()
    RETURNING t.* INTO v_row;

    IF v_row.failure_count >= p_threshold THEN
        v_block := least(p_base_block * power(2, v_row.block_level)::integer, p_max_block);
        UPDATE public.auth_throttle
        SET blocked_until = now() + v_block,
            block_level = v_row.block_level + 1,
            failure_count = 0,
            window_started_at = now()
        WHERE scope = p_scope AND key_hash = p_key
        RETURNING blocked_until INTO v_row.blocked_until;
        RETURN v_row.blocked_until;
    END IF;

    -- Opportunistic, bounded clean-up of stale counters.
    DELETE FROM public.auth_throttle
    WHERE ctid IN (
        SELECT ctid FROM public.auth_throttle
        WHERE updated_at < now() - interval '1 day'
          AND (blocked_until IS NULL OR blocked_until < now())
        LIMIT 100
    );
    RETURN NULL;
END
$$;
COMMENT ON FUNCTION app.auth_throttle_hit(text, text, interval, integer, interval, interval) IS
  'Counts one event; at the threshold blocks the key for base*2^level (capped). Never permanent.';

CREATE FUNCTION app.auth_throttle_reset(p_scope text, p_key text) RETURNS void
LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    DELETE FROM public.auth_throttle WHERE scope = p_scope AND key_hash = p_key
$$;

-- =====================================================================
-- Ownership and execution rights.
-- =====================================================================
ALTER FUNCTION app.create_auth_session(uuid, text, timestamptz, timestamptz, text, inet) OWNER TO maintenai_security;
ALTER FUNCTION app.rotate_refresh_token(text, text, timestamptz, interval) OWNER TO maintenai_security;
ALTER FUNCTION app.auth_session_is_active(uuid) OWNER TO maintenai_security;
ALTER FUNCTION app.revoke_auth_session(uuid, text) OWNER TO maintenai_security;
ALTER FUNCTION app.revoke_auth_session_by_refresh(text, text) OWNER TO maintenai_security;
ALTER FUNCTION app.revoke_user_sessions(uuid, text) OWNER TO maintenai_security;
ALTER FUNCTION app.auth_throttle_blocked_until(text[], text[]) OWNER TO maintenai_security;
ALTER FUNCTION app.auth_throttle_hit(text, text, interval, integer, interval, interval) OWNER TO maintenai_security;
ALTER FUNCTION app.auth_throttle_reset(text, text) OWNER TO maintenai_security;

SET LOCAL ROLE maintenai_security;
REVOKE ALL ON FUNCTION app.create_auth_session(uuid, text, timestamptz, timestamptz, text, inet) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.rotate_refresh_token(text, text, timestamptz, interval) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.auth_session_is_active(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.revoke_auth_session(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.revoke_auth_session_by_refresh(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.revoke_user_sessions(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.auth_throttle_blocked_until(text[], text[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.auth_throttle_hit(text, text, interval, integer, interval, interval) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.auth_throttle_reset(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.create_auth_session(uuid, text, timestamptz, timestamptz, text, inet) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.rotate_refresh_token(text, text, timestamptz, interval) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.auth_session_is_active(uuid) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.revoke_auth_session(uuid, text) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.revoke_auth_session_by_refresh(text, text) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.revoke_user_sessions(uuid, text) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.auth_throttle_blocked_until(text[], text[]) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.auth_throttle_hit(text, text, interval, integer, interval, interval) TO maintenai_app;
GRANT EXECUTE ON FUNCTION app.auth_throttle_reset(text, text) TO maintenai_app;
RESET ROLE;
"""

DOWNGRADE_SQL = r"""
SET LOCAL ROLE maintenai_security;
DROP FUNCTION app.auth_throttle_reset(text, text);
DROP FUNCTION app.auth_throttle_hit(text, text, interval, integer, interval, interval);
DROP FUNCTION app.auth_throttle_blocked_until(text[], text[]);
DROP FUNCTION app.revoke_user_sessions(uuid, text);
DROP FUNCTION app.revoke_auth_session_by_refresh(text, text);
DROP FUNCTION app.revoke_auth_session(uuid, text);
DROP FUNCTION app.auth_session_is_active(uuid);
DROP FUNCTION app.rotate_refresh_token(text, text, timestamptz, interval);
DROP FUNCTION app.create_auth_session(uuid, text, timestamptz, timestamptz, text, inet);
RESET ROLE;
DROP POLICY auth_sessions_select_own ON public.auth_sessions;
REVOKE ALL ON public.auth_sessions FROM maintenai_app;
REVOKE ALL ON public.auth_sessions, public.refresh_tokens, public.auth_throttle FROM maintenai_security;
"""


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('auth_throttle',
    sa.Column('scope', sa.String(length=32), nullable=False),
    sa.Column('key_hash', sa.String(length=64), nullable=False),
    sa.Column('window_started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('failure_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('block_level', sa.Integer(), server_default='0', nullable=False),
    sa.Column('blocked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("scope IN ('login_account', 'login_ip', 'register_ip', 'password_user')", name=op.f('ck_auth_throttle_scope_valid')),
    sa.CheckConstraint('block_level >= 0', name=op.f('ck_auth_throttle_block_level_non_negative')),
    sa.CheckConstraint('failure_count >= 0', name=op.f('ck_auth_throttle_failure_count_non_negative')),
    sa.CheckConstraint('length(key_hash) = 64', name=op.f('ck_auth_throttle_key_hash_hex')),
    sa.PrimaryKeyConstraint('scope', 'key_hash', name=op.f('pk_auth_throttle'))
    )
    op.create_index('ix_auth_throttle_updated_at', 'auth_throttle', ['updated_at'], unique=False)
    op.create_table('auth_sessions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_reason', sa.String(length=32), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('ip_address', postgresql.INET(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("revoked_reason IS NULL OR revoked_reason IN ('logout', 'logout_all', 'password_change', 'reuse_detected', 'admin')", name=op.f('ck_auth_sessions_revoked_reason_valid')),
    sa.CheckConstraint('(revoked_at IS NULL) = (revoked_reason IS NULL)', name=op.f('ck_auth_sessions_revocation_pair')),
    sa.CheckConstraint('expires_at > created_at', name=op.f('ck_auth_sessions_expires_after_creation')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_auth_sessions_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_auth_sessions'))
    )
    op.create_index('ix_auth_sessions_active_user', 'auth_sessions', ['user_id'], unique=False, postgresql_where=sa.text('revoked_at IS NULL'))
    op.create_table('refresh_tokens',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('issued_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('replaced_by_id', sa.Uuid(), nullable=True),
    sa.CheckConstraint('expires_at > issued_at', name=op.f('ck_refresh_tokens_expires_after_issue')),
    sa.CheckConstraint('length(token_hash) = 64', name=op.f('ck_refresh_tokens_token_hash_sha256_hex')),
    sa.CheckConstraint('replaced_by_id IS NULL OR used_at IS NOT NULL', name=op.f('ck_refresh_tokens_replaced_implies_used')),
    sa.ForeignKeyConstraint(['replaced_by_id'], ['refresh_tokens.id'], name=op.f('fk_refresh_tokens_replaced_by_id_refresh_tokens'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['session_id'], ['auth_sessions.id'], name=op.f('fk_refresh_tokens_session_id_auth_sessions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_refresh_tokens')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_refresh_tokens_token_hash'))
    )
    op.create_index('ix_refresh_tokens_session_id', 'refresh_tokens', ['session_id'], unique=False)
    # ### end Alembic commands ###
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index('ix_refresh_tokens_session_id', table_name='refresh_tokens')
    op.drop_table('refresh_tokens')
    op.drop_index('ix_auth_sessions_active_user', table_name='auth_sessions', postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_table('auth_sessions')
    op.drop_index('ix_auth_throttle_updated_at', table_name='auth_throttle')
    op.drop_table('auth_throttle')
    # ### end Alembic commands ###
