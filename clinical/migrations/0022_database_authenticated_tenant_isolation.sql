-- clinical/migrations/0022_database_authenticated_tenant_isolation.sql
-- ─────────────────────────────────────────────────────────────────────
-- DATA-11, the stronger architecture (founder-approved; GEPER prepares, tests and signs this package; the HOSPITAL DBA executes it, and
-- the rollback, after hospital approval and after the independent security assessment in docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md).
--
-- WHY. Migration 0021 binds `clinical_app` to an organisation through a setting the role itself can change, and covers 4 of the
-- organisation-scoped tables (docs/review/DATA11_ISOLATION_REVIEW.md). This migration adds the architecture that does not trust the
-- application's word about which tenant it is acting for:
--
--   1. DATABASE-AUTHENTICATED SESSIONS WITH HASHED IDENTIFIERS. `sessions` and `patient_sessions` gain `token_hash` (SHA-256 of a 256-bit
--      random bearer token that the AUTHENTICATOR generates and hands to the browser; the database never stores the token). A session is
--      created only by `mint_session` / `mint_patient_session`, executable by `clinical_auth` alone.
--   2. UNFORGEABLE TENANT BINDING. `bind_tenant(token)` hashes the token, finds a LIVE session (not terminated, inside its absolute and
--      idle limits), and records (backend pid, transaction id) -> organisation in `tenant_binding`, a table no application role can read
--      or write. The organisation comes from the session row, never from an argument. One transaction binds one organisation.
--   3. DENY-BY-DEFAULT ROW-LEVEL SECURITY ON EVERY ORGANISATION-SCOPED TABLE (derived from the catalogue: every base table in `public`
--      with an `org_id` column) for the new roles: `org_id = bound_tenant()`. Unbound means no rows and no writes.
--   4. SEPARATE ROLES. `clinical_web` (request handling: binds a session token; cannot read or write `sessions`, cannot read password
--      hashes or TOTP secrets, cannot mint a session), `clinical_worker` (background work: `bind_system_tenant(org)` only it may call),
--      `clinical_auth` (the authenticator: credential checks and session minting, a small separate component). The legacy `clinical_app`
--      and `clinical_retention` roles are UNCHANGED (their row-level policies here are permissive "legacy" ones, to be dropped at cutover).
--
-- WHAT THIS DOES NOT DO. No existing application code uses the new roles yet: the application cutover (an authenticator process using
-- `clinical_auth`; the web and worker processes connecting as `clinical_web` and `clinical_worker`, binding through `bind_tenant`; the
-- cookie carrying the new token) is separate work. Until then this migration changes nothing for the running application, and DATA-11 is
-- NOT claimed as tenant-isolated in the product; it is claimed as database-enforced for the new roles, tested on scratch databases.
-- LIMITS, stated plainly: a compromised `clinical_auth` can mint sessions for any user (keep it small, separate and monitored); a
-- compromised `clinical_web` can use only session tokens it has seen (blast radius = live traffic, not all tenants); `clinical_worker`
-- can bind any organisation by design (it processes every organisation's queue).
--
-- ROLES. The three roles are created here if missing (NOLOGIN); the DBA grants LOGIN and a password per the runbook. If the executing role
-- cannot create roles, create them first (`CREATE ROLE clinical_web NOLOGIN; ...`) and rerun.
--
-- ROLLBACK: clinical/migrations_rollback/0022_database_authenticated_tenant_isolation.rollback.sql.
--
-- MIGRATION-ASSERT: to_regprocedure('bind_tenant(bytea)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('bind_system_tenant(uuid)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('bind_tenant_by_hash(bytea)') IS NOT NULL
-- MIGRATION-ASSERT: has_function_privilege('clinical_web', 'bind_tenant_by_hash(bytea)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_web', 'users', 'auth_verified_at', 'SELECT')
-- MIGRATION-ASSERT: has_column_privilege('clinical_auth', 'users', 'auth_verified_at', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_web', 'patient_logins', 'auth_verified_at', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_worker', 'patient_logins', 'auth_verified_at', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_web', 'patient_logins', 'password_hash', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_auth', 'patient_logins', 'auth_verified_at', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_web', 'users', 'mfa_enrolment_code_hash', 'SELECT')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_worker', 'users', 'mfa_recovery_requested_by', 'SELECT')
-- MIGRATION-ASSERT: has_column_privilege('clinical_auth', 'users', 'mfa_enrolment_code_hash', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_auth', 'patients', 'SELECT') AND NOT has_any_column_privilege('clinical_auth', 'patients', 'SELECT')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_auth', 'audit_log', 'SELECT') AND NOT has_any_column_privilege('clinical_auth', 'audit_log', 'SELECT')
-- MIGRATION-ASSERT: NOT has_any_column_privilege('clinical_auth', 'role_assignments', 'SELECT')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_auth', 'users', 'disabled', 'UPDATE') AND NOT has_column_privilege('clinical_auth', 'users', 'org_id', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_auth', 'users', 'full_name', 'SELECT') AND NOT has_column_privilege('clinical_auth', 'users', 'is_system_account', 'UPDATE')
-- MIGRATION-ASSERT: to_regprocedure('mint_session(uuid,uuid,bytea,interval,integer,inet,text)') IS NOT NULL
-- MIGRATION-ASSERT: has_function_privilege('clinical_web', 'bind_tenant(bytea)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'bind_system_tenant(uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'mint_session(uuid,uuid,bytea,interval,integer,inet,text)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_auth', 'mint_session(uuid,uuid,bytea,interval,integer,inet,text)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_web', 'sessions', 'SELECT')
-- MIGRATION-ASSERT: NOT has_schema_privilege('clinical_web', 'clinical_private', 'USAGE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_web', 'users', 'password_hash', 'SELECT')
-- MIGRATION-ASSERT: (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND policyname = 'tenant_bound' AND 'clinical_web' = ANY (roles)) = (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attname = 'org_id' AND NOT a.attisdropped AND a.attnum > 0)

-- ── roles ──────────────────────────────────────────────────────────────────

DO $$
DECLARE r TEXT;
BEGIN
    FOREACH r IN ARRAY ARRAY['clinical_web', 'clinical_worker', 'clinical_auth'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            BEGIN
                EXECUTE format('CREATE ROLE %I NOLOGIN', r);
            EXCEPTION WHEN insufficient_privilege THEN
                RAISE EXCEPTION 'role % does not exist and this role cannot create it: create it (CREATE ROLE % NOLOGIN) and rerun', r, r;
            END;
        END IF;
    END LOOP;
END
$$;

GRANT USAGE ON SCHEMA public TO clinical_web, clinical_worker, clinical_auth;

-- ── hashed session identifiers ─────────────────────────────────────────────

ALTER TABLE sessions         ADD COLUMN token_hash BYTEA CHECK (token_hash IS NULL OR octet_length(token_hash) = 32);
ALTER TABLE patient_sessions ADD COLUMN token_hash BYTEA CHECK (token_hash IS NULL OR octet_length(token_hash) = 32);
CREATE UNIQUE INDEX sessions_token_hash         ON sessions (token_hash)         WHERE token_hash IS NOT NULL;
CREATE UNIQUE INDEX patient_sessions_token_hash ON patient_sessions (token_hash) WHERE token_hash IS NOT NULL;

-- ── the binding: written only by the definer functions below, in a schema no application role can even open ──

CREATE SCHEMA IF NOT EXISTS clinical_private;
REVOKE ALL ON SCHEMA clinical_private FROM PUBLIC, clinical_app, clinical_retention, clinical_web, clinical_worker, clinical_auth;

CREATE TABLE IF NOT EXISTS clinical_private.tenant_binding (
    backend_pid    INTEGER     NOT NULL,
    xact_id        TEXT        NOT NULL,
    org_id         UUID        NOT NULL,
    principal_kind TEXT        NOT NULL CHECK (principal_kind IN ('staff', 'patient', 'system')),
    principal_id   UUID,
    bound_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (backend_pid, xact_id)
);
REVOKE ALL ON clinical_private.tenant_binding FROM PUBLIC, clinical_app, clinical_retention, clinical_web, clinical_worker, clinical_auth;  -- and no application role has USAGE on the schema

CREATE FUNCTION public.bound_tenant() RETURNS UUID
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT b.org_id FROM clinical_private.tenant_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = pg_catalog.pg_current_xact_id()::text
$$;

-- shared by the three binders: one organisation per transaction
CREATE FUNCTION public._tenant_bind(p_org UUID, p_kind TEXT, p_principal UUID) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_xid  TEXT := pg_catalog.pg_current_xact_id()::text;
    v_prev UUID;
BEGIN
    SELECT b.org_id INTO v_prev FROM clinical_private.tenant_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = v_xid;
    IF v_prev IS NOT NULL AND v_prev <> p_org THEN
        RAISE EXCEPTION 'this transaction is already bound to another organisation' USING ERRCODE = '42501';
    END IF;
    IF v_prev IS NULL THEN
        -- IN-BAND CLEAN-UP: a backend runs one transaction at a time, so any OTHER row of this backend is from a finished transaction.
        -- The table therefore holds at most one row per live backend plus the rows of backends that died (purge_tenant_binding).
        DELETE FROM clinical_private.tenant_binding b WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id <> v_xid;
        INSERT INTO clinical_private.tenant_binding (backend_pid, xact_id, org_id, principal_kind, principal_id)
        VALUES (pg_catalog.pg_backend_pid(), v_xid, p_org, p_kind, p_principal);
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION public._tenant_bind(UUID, TEXT, UUID) FROM PUBLIC;

-- THE BINDER. It takes the SHA-256 of the bearer token, which is what the application sends: the raw token never reaches the database, so
-- no statement log, parameter log or error context on the server can contain a value that is usable as a cookie. Returns what the
-- request handler needs to build its session object.
CREATE FUNCTION public.bind_tenant_by_hash(p_hash BYTEA) RETURNS TABLE (org_id UUID, principal_kind TEXT, principal_id UUID, session_id UUID)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_hash BYTEA;
    r RECORD;
BEGIN
    IF p_hash IS NULL OR pg_catalog.octet_length(p_hash) <> 32 THEN
        RAISE EXCEPTION 'bind_tenant: no live session' USING ERRCODE = '28000';
    END IF;
    v_hash := p_hash;
    SELECT s.org_id AS o, s.user_id AS p, s.session_id AS sid INTO r
      FROM public.sessions s
     WHERE s.token_hash = v_hash AND s.terminated_at IS NULL
       AND s.expires_at > pg_catalog.now()
       AND s.last_activity_at + pg_catalog.make_interval(mins => s.idle_timeout_minutes) > pg_catalog.now();
    IF FOUND THEN
        PERFORM public._tenant_bind(r.o, 'staff', r.p);
        RETURN QUERY SELECT r.o, 'staff'::text, r.p, r.sid;
        RETURN;
    END IF;
    SELECT s.org_id AS o, s.patient_login_id AS p, s.session_id AS sid INTO r
      FROM public.patient_sessions s
     WHERE s.token_hash = v_hash AND s.terminated_at IS NULL
       AND s.expires_at > pg_catalog.now()
       AND s.last_activity_at + pg_catalog.make_interval(mins => s.idle_timeout_minutes) > pg_catalog.now();
    IF FOUND THEN
        PERFORM public._tenant_bind(r.o, 'patient', r.p);
        RETURN QUERY SELECT r.o, 'patient'::text, r.p, r.sid;
        RETURN;
    END IF;
    RAISE EXCEPTION 'bind_tenant: no live session' USING ERRCODE = '28000';
END;
$$;

-- the raw-token form (kept for tools and tests that hold the token itself): hashes, then the same binder
CREATE FUNCTION public.bind_tenant(p_token BYTEA) RETURNS TABLE (org_id UUID, principal_kind TEXT, principal_id UUID, session_id UUID)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF p_token IS NULL OR pg_catalog.octet_length(p_token) < 16 THEN
        RAISE EXCEPTION 'bind_tenant: no live session' USING ERRCODE = '28000';
    END IF;
    RETURN QUERY SELECT * FROM public.bind_tenant_by_hash(pg_catalog.sha256(p_token));
END;
$$;

-- the system binder: background work acts for an organisation by design; only the worker role may call it
CREATE FUNCTION public.bind_system_tenant(p_org UUID) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organisations o WHERE o.org_id = p_org AND NOT o.disabled) THEN
        RAISE EXCEPTION 'bind_system_tenant: no such active organisation' USING ERRCODE = '28000';
    END IF;
    PERFORM public._tenant_bind(p_org, 'system', NULL);
    RETURN p_org;
END;
$$;

-- session refresh and logout by token (the web role has no access to the session tables)
CREATE FUNCTION public.session_touch_by_hash(p_hash BYTEA) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_hash BYTEA := p_hash; n INTEGER;
BEGIN
    UPDATE public.sessions s SET last_activity_at = pg_catalog.now()
     WHERE s.token_hash = v_hash AND s.terminated_at IS NULL AND s.expires_at > pg_catalog.now()
       AND s.last_activity_at + pg_catalog.make_interval(mins => s.idle_timeout_minutes) > pg_catalog.now();
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n = 0 THEN
        UPDATE public.patient_sessions s SET last_activity_at = pg_catalog.now()
         WHERE s.token_hash = v_hash AND s.terminated_at IS NULL AND s.expires_at > pg_catalog.now()
           AND s.last_activity_at + pg_catalog.make_interval(mins => s.idle_timeout_minutes) > pg_catalog.now();
        GET DIAGNOSTICS n = ROW_COUNT;
    END IF;
    RETURN n > 0;
END;
$$;

CREATE FUNCTION public.session_end_by_hash(p_hash BYTEA) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_hash BYTEA := p_hash; n INTEGER;
BEGIN
    UPDATE public.sessions s SET terminated_at = pg_catalog.now(), terminated_by = s.user_id
     WHERE s.token_hash = v_hash AND s.terminated_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n = 0 THEN
        UPDATE public.patient_sessions s SET terminated_at = pg_catalog.now(), terminated_by = s.patient_login_id
         WHERE s.token_hash = v_hash AND s.terminated_at IS NULL;
        GET DIAGNOSTICS n = ROW_COUNT;
    END IF;
    RETURN n > 0;
END;
$$;

CREATE FUNCTION public.session_touch(p_token BYTEA) RETURNS BOOLEAN
LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$ SELECT public.session_touch_by_hash(pg_catalog.sha256(p_token)) $$;

CREATE FUNCTION public.session_end(p_token BYTEA) RETURNS BOOLEAN
LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$ SELECT public.session_end_by_hash(pg_catalog.sha256(p_token)) $$;

-- minting: the authenticator only. The token itself never reaches the database, only its SHA-256.
CREATE FUNCTION public.mint_session(
    p_user UUID, p_org UUID, p_token_hash BYTEA, p_lifetime INTERVAL, p_idle_minutes INTEGER, p_ip INET, p_user_agent TEXT
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_id UUID; u RECORD;
BEGIN
    IF p_token_hash IS NULL OR pg_catalog.octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION 'mint_session: token_hash must be a 32-byte SHA-256' USING ERRCODE = '22023';
    END IF;
    IF p_lifetime IS NULL OR p_lifetime <= INTERVAL '0' OR p_lifetime > INTERVAL '24 hours' THEN
        RAISE EXCEPTION 'mint_session: lifetime must be positive and at most 24 hours' USING ERRCODE = '22023';
    END IF;
    IF p_idle_minutes IS NULL OR p_idle_minutes < 1 OR p_idle_minutes > 480 THEN
        RAISE EXCEPTION 'mint_session: idle timeout out of range' USING ERRCODE = '22023';
    END IF;
    -- WHO MAY BE GIVEN A SESSION, decided by the database and not by the caller's say-so:
    --   * an active, non-system user of THAT organisation, not locked out;
    --   * only straight after the authenticator recorded a successful verification of THIS user (`auth_verified_at`, written by the
    --     authenticator's own UPDATE once the password and second factor were checked); the mark is SINGLE-USE and valid for 60 seconds, so a
    --     session cannot be minted for a user nobody just authenticated, for two sessions from one verification, or from a stale mark.
    SELECT x.disabled, x.is_system_account, x.locked_until, x.auth_verified_at INTO u
      FROM public.users x WHERE x.user_id = p_user AND x.org_id = p_org FOR NO KEY UPDATE;
    IF NOT FOUND OR u.disabled THEN
        RAISE EXCEPTION 'mint_session: no such active user in that organisation' USING ERRCODE = '28000';
    END IF;
    IF u.is_system_account THEN
        RAISE EXCEPTION 'mint_session: a system account has no session' USING ERRCODE = '28000';
    END IF;
    IF u.locked_until IS NOT NULL AND u.locked_until > pg_catalog.now() THEN
        RAISE EXCEPTION 'mint_session: the account is locked' USING ERRCODE = '28000';
    END IF;
    IF u.auth_verified_at IS NULL OR u.auth_verified_at < pg_catalog.now() - INTERVAL '60 seconds' OR u.auth_verified_at > pg_catalog.now() + INTERVAL '5 seconds' THEN
        RAISE EXCEPTION 'mint_session: no fresh authentication of this user' USING ERRCODE = '28000';
    END IF;
    -- blast-radius limits on a misbehaving or compromised authenticator: live sessions per user, and sessions minted per minute overall
    IF (SELECT pg_catalog.count(*) FROM public.sessions s WHERE s.user_id = p_user AND s.terminated_at IS NULL AND s.expires_at > pg_catalog.now()) >= 50 THEN
        RAISE EXCEPTION 'mint_session: too many live sessions for this user' USING ERRCODE = '54000';
    END IF;
    IF (SELECT pg_catalog.count(*) FROM public.sessions s WHERE s.created_at > pg_catalog.now() - INTERVAL '1 minute') >= 600 THEN
        RAISE EXCEPTION 'mint_session: session minting rate limit' USING ERRCODE = '54000';
    END IF;
    UPDATE public.users x SET auth_verified_at = NULL WHERE x.user_id = p_user AND x.org_id = p_org;
    INSERT INTO public.sessions (user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, ip_address, user_agent, token_hash)
    VALUES (p_user, p_org, pg_catalog.now(), pg_catalog.now() + p_lifetime, pg_catalog.now(), p_idle_minutes, p_ip, p_user_agent, p_token_hash)
    RETURNING session_id INTO v_id;
    -- the database's own record that a session was minted, written here so it cannot be skipped by the caller
    INSERT INTO public.audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details, ip_address)
    VALUES (p_org, p_user, pg_catalog.now(), NULL, 'session_minted', 'session', v_id::text, 'success', '{"source": "mint_session"}'::jsonb, p_ip);
    RETURN v_id;
END;
$$;

CREATE FUNCTION public.mint_patient_session(
    p_login UUID, p_org UUID, p_token_hash BYTEA, p_lifetime INTERVAL, p_idle_minutes INTEGER, p_ip INET, p_user_agent TEXT
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_id UUID; l RECORD;
BEGIN
    IF p_token_hash IS NULL OR pg_catalog.octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION 'mint_patient_session: token_hash must be a 32-byte SHA-256' USING ERRCODE = '22023';
    END IF;
    IF p_lifetime IS NULL OR p_lifetime <= INTERVAL '0' OR p_lifetime > INTERVAL '24 hours' THEN
        RAISE EXCEPTION 'mint_patient_session: lifetime must be positive and at most 24 hours' USING ERRCODE = '22023';
    END IF;
    IF p_idle_minutes IS NULL OR p_idle_minutes < 1 OR p_idle_minutes > 480 THEN
        RAISE EXCEPTION 'mint_patient_session: idle timeout out of range' USING ERRCODE = '22023';
    END IF;
    SELECT x.patient_id, x.disabled, x.locked_until, x.auth_verified_at INTO l
      FROM public.patient_logins x WHERE x.patient_login_id = p_login AND x.org_id = p_org FOR NO KEY UPDATE;
    IF NOT FOUND OR l.disabled THEN
        RAISE EXCEPTION 'mint_patient_session: no such active patient login in that organisation' USING ERRCODE = '28000';
    END IF;
    IF l.locked_until IS NOT NULL AND l.locked_until > pg_catalog.now() THEN
        RAISE EXCEPTION 'mint_patient_session: the login is locked' USING ERRCODE = '28000';
    END IF;
    IF l.auth_verified_at IS NULL OR l.auth_verified_at < pg_catalog.now() - INTERVAL '60 seconds' OR l.auth_verified_at > pg_catalog.now() + INTERVAL '5 seconds' THEN
        RAISE EXCEPTION 'mint_patient_session: no fresh authentication of this login' USING ERRCODE = '28000';
    END IF;
    IF (SELECT pg_catalog.count(*) FROM public.patient_sessions s WHERE s.patient_login_id = p_login AND s.terminated_at IS NULL AND s.expires_at > pg_catalog.now()) >= 20 THEN
        RAISE EXCEPTION 'mint_patient_session: too many live sessions for this login' USING ERRCODE = '54000';
    END IF;
    IF (SELECT pg_catalog.count(*) FROM public.patient_sessions s WHERE s.created_at > pg_catalog.now() - INTERVAL '1 minute') >= 600 THEN
        RAISE EXCEPTION 'mint_patient_session: session minting rate limit' USING ERRCODE = '54000';
    END IF;
    UPDATE public.patient_logins x SET auth_verified_at = NULL WHERE x.patient_login_id = p_login AND x.org_id = p_org;
    INSERT INTO public.patient_sessions (patient_login_id, org_id, patient_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, ip_address, user_agent, token_hash)
    VALUES (p_login, p_org, l.patient_id, pg_catalog.now(), pg_catalog.now() + p_lifetime, pg_catalog.now(), p_idle_minutes, p_ip, p_user_agent, p_token_hash)
    RETURNING session_id INTO v_id;
    INSERT INTO public.audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details, ip_address)
    VALUES (p_org, NULL, pg_catalog.now(), NULL, 'patient_session_minted', 'patient_session', v_id::text, 'success', '{"source": "mint_patient_session"}'::jsonb, p_ip);
    RETURN v_id;
END;
$$;

-- LIFECYCLE (owner: the database administrator; see clinical/maintenance.py and docs/review/DATA11_APPLICATION_CUTOVER.md section 8):
-- `_tenant_bind` removes a backend's own finished rows in-band, so the table stays at about one row per live backend. What it cannot remove is the
-- row of a backend that died mid-transaction; this function does: any row whose backend is no longer running, plus anything older than a day.
-- No application role may call it.
CREATE FUNCTION public.purge_tenant_binding() RETURNS BIGINT
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n BIGINT;
BEGIN
    DELETE FROM clinical_private.tenant_binding b
     WHERE b.bound_at < pg_catalog.clock_timestamp() - INTERVAL '1 day'
        OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_stat_activity a WHERE a.pid = b.backend_pid);
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

REVOKE ALL ON FUNCTION public.bound_tenant()                          FROM PUBLIC;
REVOKE ALL ON FUNCTION public.bind_tenant(BYTEA)                      FROM PUBLIC;
REVOKE ALL ON FUNCTION public.bind_tenant_by_hash(BYTEA)              FROM PUBLIC;
REVOKE ALL ON FUNCTION public.session_touch_by_hash(BYTEA)           FROM PUBLIC;
REVOKE ALL ON FUNCTION public.session_end_by_hash(BYTEA)             FROM PUBLIC;
REVOKE ALL ON FUNCTION public.bind_system_tenant(UUID)                FROM PUBLIC;
REVOKE ALL ON FUNCTION public.session_touch(BYTEA)                    FROM PUBLIC;
REVOKE ALL ON FUNCTION public.session_end(BYTEA)                      FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mint_session(UUID, UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT)         FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mint_patient_session(UUID, UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.purge_tenant_binding()                  FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.bound_tenant()             TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.bind_tenant(BYTEA)         TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.bind_tenant_by_hash(BYTEA) TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.session_touch_by_hash(BYTEA) TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.session_end_by_hash(BYTEA) TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.session_touch(BYTEA)       TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.session_end(BYTEA)         TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.bind_system_tenant(UUID)   TO clinical_worker;
GRANT EXECUTE ON FUNCTION public.mint_session(UUID, UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT)         TO clinical_auth;
GRANT EXECUTE ON FUNCTION public.mint_patient_session(UUID, UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT) TO clinical_auth;

-- ── privileges: the new roles start from what clinical_app holds, then lose what they must not have ──
-- `schema_migrations` is excluded: schema.sql creates it after this block, so copying it would make a fresh database and an upgraded
-- one differ. The readiness probe of the new roles gets its SELECT on it in the cutover migration.

DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN
        SELECT c.relname, a.privilege_type
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
          CROSS JOIN LATERAL aclexplode(c.relacl) a
         WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.grantee = 'clinical_app'::regrole AND c.relname NOT IN ('tenant_binding', 'schema_migrations')
    LOOP
        EXECUTE format('GRANT %s ON public.%I TO clinical_web, clinical_worker', r.privilege_type, r.relname);
    END LOOP;
    FOR r IN
        SELECT c.relname, att.attname, a.privilege_type
          FROM pg_attribute att JOIN pg_class c ON c.oid = att.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
          CROSS JOIN LATERAL aclexplode(att.attacl) a
         WHERE n.nspname = 'public' AND c.relkind = 'r' AND att.attacl IS NOT NULL AND a.grantee = 'clinical_app'::regrole
           AND c.relname <> 'schema_migrations'
    LOOP
        EXECUTE format('GRANT %s (%I) ON public.%I TO clinical_web, clinical_worker', r.privilege_type, r.attname, r.relname);
    END LOOP;
    FOR r IN SELECT DISTINCT c.relname
               FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               CROSS JOIN LATERAL aclexplode(c.relacl) a
              WHERE n.nspname = 'public' AND c.relkind = 'S' AND a.grantee = 'clinical_app'::regrole AND a.privilege_type = 'USAGE'
    LOOP
        EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE public.%I TO clinical_web, clinical_worker', r.relname);
    END LOOP;
END
$$;

-- the request-handling and background roles never touch the credential or session tables, and cannot read secrets
REVOKE ALL ON sessions, patient_sessions, totp_backup_codes FROM clinical_web, clinical_worker;
REVOKE SELECT ON users, patient_logins FROM clinical_web, clinical_worker;
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN SELECT table_name, column_name FROM information_schema.columns
              WHERE table_schema = 'public' AND table_name IN ('users', 'patient_logins')
                AND column_name NOT IN ('password_hash', 'totp_secret')
    LOOP
        EXECUTE format('GRANT SELECT (%I) ON public.%I TO clinical_web, clinical_worker', r.column_name, r.table_name);
    END LOOP;
END
$$;

-- the single-use mark the authenticator writes after it has verified a user's credentials; `mint_session` consumes it. Added AFTER the column
-- grants above so that web and worker cannot read it, and the authenticator holds UPDATE on these tables already.
ALTER TABLE users          ADD COLUMN auth_verified_at TIMESTAMPTZ;
ALTER TABLE patient_logins ADD COLUMN auth_verified_at TIMESTAMPTZ;
-- INDEPENDENT-VERIFICATION FINDING (V1), fixed before this migration was applied anywhere: `clinical_web` / `clinical_worker` inherited a TABLE-WIDE UPDATE on
-- `patient_logins` from `clinical_app` above, and a table-level privilege silently covers a column added afterwards, so the request and worker roles could
-- WRITE the authenticator's single-use mark on patient logins (on `users` the UPDATE was column-scoped by 0021, so it did not). They cannot mint, so the mark
-- alone opened no session, but the documented invariant ("web and worker cannot read or write the mark") was false for patients. The table-level UPDATE is
-- replaced by a column-level UPDATE on every column except the mark; no column the application writes is lost.
REVOKE UPDATE ON patient_logins FROM clinical_web, clinical_worker;
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN SELECT a.attname FROM pg_attribute a
              WHERE a.attrelid = 'public.patient_logins'::regclass AND a.attnum > 0 AND NOT a.attisdropped AND a.attname <> 'auth_verified_at'
    LOOP
        EXECUTE format('GRANT UPDATE (%I) ON public.patient_logins TO clinical_web, clinical_worker', r.attname);
    END LOOP;
END
$$;

-- AUTH-15 (mandatory second factor, founder decision): the one-time enrolment code an Administrator issues so that a person can enrol their FIRST
-- factor at login (stored as a bcrypt hash, never readable by web or worker), and the first half of the two-custodian recovery (the Administrator
-- who asked; a DIFFERENT Administrator must approve). Added after the column grants so that web and worker cannot read them.
ALTER TABLE users ADD COLUMN mfa_enrolment_code_hash       TEXT;
ALTER TABLE users ADD COLUMN mfa_enrolment_code_expires_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN mfa_recovery_requested_by     UUID;
ALTER TABLE users ADD COLUMN mfa_recovery_requested_at     TIMESTAMPTZ;

-- the authenticator: credential checks and audit rows, nothing else; sessions only through the minting functions.
-- VF-14 (least privilege, measured: the statements the authenticator actually sends were collected from the whole suite run under the bound
-- roles and every grant below is one of them; nothing is table-wide). The authenticator is NOT tenant-bound (policy `auth_all`), so what it may
-- read it may read for every organisation: the columns are therefore exactly the credential and lockout columns, and it holds
--   * NO privilege on `patients` (patient login never reads a patient row; the minting function reads it as its definer),
--   * NO SELECT on `audit_log` (it only appends; no statement reads the log back),
--   * NO privilege on `role_assignments` (the roles it must consult come from the narrow definer function `auth_role_assignments` of 0023:
--     one named user of one named organisation, never a table scan),
--   * UPDATE only on the credential / lockout / enrolment columns of `users` and `patient_logins`: never `email`, `org_id`, `disabled`,
--     `is_system_account`, `full_name`, `registration_number`, `hospital` (so a compromised authenticator cannot re-enable a disabled account,
--     clear a system-account flag or move a user between organisations),
--   * on `organisations` only `org_id`, `name`, `disabled` (the login checks `disabled`; the password policy compares the organisation name).
-- What it keeps, and why that cannot be reduced further, is the accepted risk stated in docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md
-- (it can read the credential columns of every organisation's users: it verifies every organisation's passwords).
GRANT SELECT (user_id, org_id, email, password_hash, password_reset_required, totp_secret, totp_enrolled_at, totp_last_used_step,
              failed_login_attempts, locked_until, disabled, is_system_account,
              mfa_enrolment_code_hash, mfa_enrolment_code_expires_at, mfa_recovery_requested_by, mfa_recovery_requested_at)
    ON users TO clinical_auth;
GRANT UPDATE (password_hash, password_changed_at, password_reset_required, totp_secret, totp_enrolled_at, totp_last_used_step,
              failed_login_attempts, locked_until, updated_at, auth_verified_at,
              mfa_enrolment_code_hash, mfa_enrolment_code_expires_at, mfa_recovery_requested_by, mfa_recovery_requested_at)
    ON users TO clinical_auth;
GRANT SELECT (patient_login_id, patient_id, org_id, email, password_hash, password_reset_required, failed_login_attempts, locked_until, disabled)
    ON patient_logins TO clinical_auth;
GRANT UPDATE (password_hash, password_changed_at, password_reset_required, failed_login_attempts, locked_until, updated_at, auth_verified_at)
    ON patient_logins TO clinical_auth;
GRANT SELECT (code_id, user_id, org_id, code_hash, used_at) ON totp_backup_codes TO clinical_auth;
GRANT INSERT (code_id, user_id, org_id, code_hash, created_at) ON totp_backup_codes TO clinical_auth;
GRANT UPDATE (used_at) ON totp_backup_codes TO clinical_auth;
GRANT SELECT (org_id, name, disabled) ON organisations TO clinical_auth;
GRANT INSERT ON audit_log TO clinical_auth;
GRANT USAGE, SELECT ON SEQUENCE audit_log_log_id_seq TO clinical_auth;

-- ── row-level security on every organisation-scoped table, derived from the catalogue ──

DO $$
DECLARE t TEXT; has_app BOOLEAN; has_ret BOOLEAN;
BEGIN
    FOR t IN
        SELECT c.table_name FROM information_schema.columns c
          JOIN information_schema.tables x ON x.table_schema = c.table_schema AND x.table_name = c.table_name AND x.table_type = 'BASE TABLE'
         WHERE c.table_schema = 'public' AND c.column_name = 'org_id' AND c.table_name <> 'tenant_binding'
         ORDER BY 1
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        SELECT EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = t AND 'clinical_app' = ANY (p.roles)) INTO has_app;
        SELECT EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = t AND 'clinical_retention' = ANY (p.roles)) INTO has_ret;
        -- the new roles: deny by default, allow exactly the bound organisation
        EXECUTE format('CREATE POLICY tenant_bound ON public.%I FOR ALL TO clinical_web, clinical_worker USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()))', t);
        -- the authenticator is not tenant-bound; its reach is its table privileges
        EXECUTE format('CREATE POLICY auth_all ON public.%I FOR ALL TO clinical_auth USING (true) WITH CHECK (true)', t);
        -- LEGACY, until cutover: the two existing roles behave as before this migration
        IF NOT has_app THEN
            EXECUTE format('CREATE POLICY legacy_app ON public.%I FOR ALL TO clinical_app USING (true) WITH CHECK (true)', t);
        END IF;
        IF NOT has_ret THEN
            EXECUTE format('CREATE POLICY legacy_retention ON public.%I FOR ALL TO clinical_retention USING (true) WITH CHECK (true)', t);
        END IF;
    END LOOP;
END
$$;
