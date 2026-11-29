-- clinical/migrations/0023_application_cutover_legacy_role_retirement.sql
-- ─────────────────────────────────────────────────────────────────────────
-- DATA-11 APPLICATION CUTOVER (founder decision: Option A). GEPER prepares, tests and signs this package; the HOSPITAL DBA executes it
-- and its rollback, after hospital approval and after the independent security assessment
-- (docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md). It must be applied together with the application release that connects as
-- `clinical_web` / `clinical_worker` / `clinical_auth` (docs/review/DATA11_APPLICATION_CUTOVER.md): after it, the legacy login roles can
-- no longer serve requests, by design.
--
-- WHAT THIS DOES
--   1. TENANT-BOUND SESSION ADMINISTRATION. The web and worker roles hold no privilege on `sessions`, `patient_sessions` or
--      `totp_backup_codes` (0022). Revoking sessions and replacing a second factor still have to happen from request handling, so they are
--      definer functions that take the organisation from the BOUND TRANSACTION (never from an argument), require the bound principal to be
--      a staff user holding a live Administrator assignment, and name that principal as the actor. A patient-bound or unbound call fails.
--   2. RETENTION BOUND PER ORGANISATION. `clinical_retention` stops acting across all organisations: it binds one organisation per
--      transaction through `bind_retention_tenant` (executable by it alone) and reads the work list through `retention_policy_schedule()`.
--   3. THE LEGACY POLICIES ARE DROPPED: `legacy_app` / `legacy_retention` (0022), `org_isolation*` and `retention_*` (0021). Those policies
--      let `clinical_app` and `clinical_retention` ignore the tenant; nothing replaces them for `clinical_app`, so it has no row access.
--   4. `clinical_app` IS RETIRED TO ONE JOB: operator provisioning (`python -m clinical.provision`) creates an organisation, its first
--      administrator and an audit row. It keeps INSERT -- not SELECT, UPDATE or DELETE -- on exactly `organisations`, `users`,
--      `role_assignments`, `audit_log`. A compromised provisioning credential can add rows; it cannot read or change any tenant's data.
--      Every other privilege it held is revoked; the previous grants are snapshotted in `clinical_private.legacy_app_grants` so the
--      rollback restores them exactly.
--   5. READINESS. The new roles may read `schema_migrations` so `/readyz` can compare the applied history (no tenant data).
--
-- WHAT THIS DOES NOT DO. It moves no clinical row and changes no column. It does not make the product tenant-isolated by itself: that
-- needs the application release, the DBA-created login passwords, and the independent assessment. `clinical_retention` keeps exactly its
-- earlier table and column privileges (SELECT plus tombstone-column UPDATE); only its row reach changes, from every organisation to the
-- one it binds.
--
-- ROLLBACK: clinical/migrations_rollback/0023_application_cutover_legacy_role_retirement.rollback.sql.
--
-- MIGRATION-ASSERT: to_regprocedure('tenant_sessions_terminate_all()') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('bind_retention_tenant(uuid)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('worker_active_organisations()') IS NOT NULL
-- MIGRATION-ASSERT: has_function_privilege('clinical_worker', 'worker_active_organisations()', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'worker_active_organisations()', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_web', 'tenant_session_terminate(uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'bind_retention_tenant(uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_worker', 'worker_job_bind(text,uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_worker', 'bind_system_tenant(uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'samples', 'SELECT')
-- MIGRATION-ASSERT: to_regprocedure('provisioning_may_insert(uuid,text)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('auth_role_assignments(uuid,uuid)') IS NOT NULL
-- MIGRATION-ASSERT: has_function_privilege('clinical_auth', 'auth_role_assignments(uuid,uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_auth', 'auth_recovery_request_details(uuid,uuid,uuid)', 'EXECUTE') AND NOT has_function_privilege('clinical_web', 'auth_recovery_request_details(uuid,uuid,uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'auth_role_assignments(uuid,uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_worker', 'auth_role_assignments(uuid,uuid)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_app', 'provisioning_may_insert(uuid,text)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'provisioning_may_insert(uuid,text)', 'EXECUTE')

-- ── 1. tenant-bound session administration ───────────────────────────────────────────────────────────────────────────────────────────

CREATE FUNCTION public.bound_principal() RETURNS TABLE (principal_kind TEXT, principal_id UUID)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT b.principal_kind, b.principal_id FROM clinical_private.tenant_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = pg_catalog.pg_current_xact_id()::text
$$;

-- the bound organisation and the acting Administrator, or an error. Internal: no application role executes it.
CREATE FUNCTION public._tenant_admin() RETURNS TABLE (org_id UUID, actor_id UUID)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_org UUID; v_kind TEXT; v_actor UUID;
BEGIN
    SELECT b.org_id, b.principal_kind, b.principal_id INTO v_org, v_kind, v_actor
      FROM clinical_private.tenant_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = pg_catalog.pg_current_xact_id()::text;
    IF v_org IS NULL OR v_kind IS DISTINCT FROM 'staff' OR v_actor IS NULL THEN
        RAISE EXCEPTION 'this transaction is not bound to a staff session' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.role_assignments r
                    WHERE r.user_id = v_actor AND r.org_id = v_org AND r.role = 'Administrator' AND r.revoked_at IS NULL) THEN
        RAISE EXCEPTION 'the bound principal is not an Administrator of this organisation' USING ERRCODE = '42501';
    END IF;
    RETURN QUERY SELECT v_org, v_actor;
END;
$$;
REVOKE ALL ON FUNCTION public._tenant_admin() FROM PUBLIC;

CREATE FUNCTION public.tenant_session_terminate(p_session UUID) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; n INTEGER;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    UPDATE public.sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.actor_id
     WHERE s.session_id = p_session AND s.org_id = a.org_id AND s.terminated_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n > 0;
END;
$$;

CREATE FUNCTION public.tenant_sessions_terminate_user(p_user UUID) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; n INTEGER;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    UPDATE public.sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.actor_id
     WHERE s.user_id = p_user AND s.org_id = a.org_id AND s.terminated_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

CREATE FUNCTION public.tenant_patient_sessions_terminate_login(p_login UUID) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; n INTEGER;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    UPDATE public.patient_sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.actor_id
     WHERE s.patient_login_id = p_login AND s.org_id = a.org_id AND s.terminated_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

CREATE FUNCTION public.tenant_sessions_terminate_all() RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; n INTEGER; m INTEGER;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    UPDATE public.sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.actor_id
     WHERE s.org_id = a.org_id AND s.terminated_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    UPDATE public.patient_sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.actor_id
     WHERE s.org_id = a.org_id AND s.terminated_at IS NULL;
    GET DIAGNOSTICS m = ROW_COUNT;
    RETURN n + m;
END;
$$;

-- replace one user's second factor atomically: the secret, the voiding of the old backup codes, the new code hashes
CREATE FUNCTION public.tenant_totp_enrol(p_user UUID, p_secret TEXT, p_enrolled_at TIMESTAMPTZ, p_code_hashes TEXT[]) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; n INTEGER;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    IF p_secret IS NULL OR p_enrolled_at IS NULL OR p_code_hashes IS NULL THEN
        RAISE EXCEPTION 'tenant_totp_enrol: secret, time and code hashes are required' USING ERRCODE = '22023';
    END IF;
    UPDATE public.users u
       SET totp_secret = p_secret, totp_enrolled_at = p_enrolled_at, totp_last_used_step = NULL, updated_at = p_enrolled_at
     WHERE u.user_id = p_user AND u.org_id = a.org_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'tenant_totp_enrol: no such user in the bound organisation' USING ERRCODE = '42501';
    END IF;
    UPDATE public.totp_backup_codes c SET used_at = p_enrolled_at
     WHERE c.user_id = p_user AND c.org_id = a.org_id AND c.used_at IS NULL;
    INSERT INTO public.totp_backup_codes (code_id, user_id, org_id, code_hash, created_at)
    SELECT pg_catalog.gen_random_uuid(), p_user, a.org_id, h, p_enrolled_at FROM pg_catalog.unnest(p_code_hashes) AS h;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

-- the patient a live patient session belongs to, read from the session row itself (request validation never reads the credential table).
-- Takes the token's SHA-256, like the other request-path functions, so the raw token never reaches the server.
CREATE FUNCTION public.session_patient_by_hash(p_hash BYTEA) RETURNS UUID
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT s.patient_id FROM public.patient_sessions s
     WHERE s.token_hash = p_hash AND s.terminated_at IS NULL AND s.org_id = public.bound_tenant()
$$;

-- ── worker jobs: a worker acts for ONE organisation per job, and a job's organisation never changes ─────────────────────────────────
-- Before this, `clinical_worker` could bind any organisation it named. Now it cannot call `bind_system_tenant` at all: it binds through
-- `worker_job_bind(job, org)`, which (1) records the first organisation a job key was bound to and refuses every later attempt to bind
-- that job to another one, (2) refuses a job that was ended, (3) refuses an organisation that is not active, and (4) writes an audit row when a
-- job is first bound. Job keys come from the job itself (`submission:<submission id>`; the periodic loops use `org:<org>:<UTC date>`), and
-- the submission's organisation comes from the API key that created it -- so a bug, a replay or a mixed-up job id cannot move work to another
-- tenant. WHAT THIS DOES NOT DO, stated plainly: a worker process that is fully compromised can still start a NEW job for any organisation;
-- only a job registry written by a different credential than the worker's (an intake role at the API) would stop that, and that is an
-- architecture decision recorded in docs/review/DATA11_APPLICATION_CUTOVER.md section 8.
CREATE TABLE IF NOT EXISTS clinical_private.worker_jobs (
    job_key       TEXT        PRIMARY KEY CHECK (octet_length(job_key) BETWEEN 1 AND 200),
    org_id        UUID        NOT NULL,
    first_bound_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    last_bound_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    ended_at       TIMESTAMPTZ
);
REVOKE ALL ON clinical_private.worker_jobs FROM PUBLIC, clinical_app, clinical_retention, clinical_web, clinical_worker, clinical_auth;

CREATE FUNCTION public.worker_job_bind(p_job TEXT, p_org UUID) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE j RECORD;
BEGIN
    IF p_job IS NULL OR pg_catalog.octet_length(p_job) NOT BETWEEN 1 AND 200 OR p_org IS NULL THEN
        RAISE EXCEPTION 'worker_job_bind: a job key and an organisation are required' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.organisations o WHERE o.org_id = p_org AND NOT o.disabled) THEN
        RAISE EXCEPTION 'worker_job_bind: no such active organisation' USING ERRCODE = '28000';
    END IF;
    -- INSERT first: two transactions binding the SAME new job key (job keys such as org:<org>:<UTC date> are shared by design) cannot both
    -- see "no row" and then both INSERT (a row lock cannot lock a row that does not exist: the loser used to fail with 23505).
    INSERT INTO clinical_private.worker_jobs (job_key, org_id) VALUES (p_job, p_org) ON CONFLICT (job_key) DO NOTHING;
    IF FOUND THEN
        INSERT INTO public.audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details)
        VALUES (p_org, NULL, pg_catalog.now(), 'System', 'worker_job_started', 'worker_job', p_job, 'success', '{"source": "worker_job_bind"}'::jsonb);
    ELSE
        SELECT w.org_id, w.ended_at INTO j FROM clinical_private.worker_jobs w WHERE w.job_key = p_job FOR UPDATE;
        IF j.org_id <> p_org THEN
            RAISE EXCEPTION 'worker_job_bind: this job belongs to another organisation' USING ERRCODE = '42501';
        END IF;
        IF j.ended_at IS NOT NULL THEN
            RAISE EXCEPTION 'worker_job_bind: this job has ended' USING ERRCODE = '42501';
        END IF;
        UPDATE clinical_private.worker_jobs w SET last_bound_at = pg_catalog.clock_timestamp() WHERE w.job_key = p_job;
    END IF;
    PERFORM public._tenant_bind(p_org, 'system', NULL);
    RETURN p_org;
END;
$$;

CREATE FUNCTION public.worker_job_end(p_job TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n INTEGER;
BEGIN
    UPDATE clinical_private.worker_jobs w SET ended_at = pg_catalog.clock_timestamp() WHERE w.job_key = p_job AND w.ended_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n > 0;
END;
$$;

-- the worker no longer binds an organisation of its own choosing
REVOKE EXECUTE ON FUNCTION public.bind_system_tenant(UUID) FROM clinical_worker;

-- after a SELF-SERVICE password change the authenticator ends the user's OTHER sessions (it holds no UPDATE on the session tables). Narrow on purpose:
-- one user (or one patient login) of one organisation, the calling session spared; nothing else can be ended through it.
CREATE FUNCTION public.auth_sessions_end_user(p_user UUID, p_org UUID, p_keep UUID) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n INTEGER;
BEGIN
    UPDATE public.sessions s SET terminated_at = pg_catalog.now(), terminated_by = p_user
     WHERE s.user_id = p_user AND s.org_id = p_org AND s.terminated_at IS NULL AND s.session_id IS DISTINCT FROM p_keep;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

CREATE FUNCTION public.auth_patient_sessions_end_login(p_login UUID, p_org UUID, p_keep UUID) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n INTEGER;
BEGIN
    UPDATE public.patient_sessions s SET terminated_at = pg_catalog.now(), terminated_by = p_login
     WHERE s.patient_login_id = p_login AND s.org_id = p_org AND s.terminated_at IS NULL AND s.session_id IS DISTINCT FROM p_keep;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

-- VF-14: the authenticator re-reads the CALLER'S roles for the credential routes that are gated by role (an Administrator resetting a password or
-- issuing / approving an MFA recovery code) and for the role named in an audit row. It holds no privilege on `role_assignments` (0022): this is the one
-- way it learns anything from that table, and it answers for ONE named user of ONE named organisation, never for a set of users or a table scan. The
-- result shape is exactly what `DataAccess.get_user_roles` returns, so the data-access layer reads it in place of the table when it runs as `auth`.
CREATE FUNCTION public.auth_role_assignments(p_user UUID, p_org UUID)
RETURNS TABLE (assignment_id UUID, user_id UUID, org_id UUID, role TEXT, assigned_by UUID, assigned_at TIMESTAMPTZ, basis TEXT)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT r.assignment_id, r.user_id, r.org_id, r.role, r.assigned_by, r.assigned_at, r.basis
      FROM public.role_assignments r
     WHERE r.org_id = p_org AND r.user_id = p_user AND r.revoked_at IS NULL
     ORDER BY r.assigned_at
$$;

-- VF-14 (found by the AUTH-15 / D-09 suite): approving an MFA recovery needs custodian 1's recorded identity-verification attestation, which is kept in
-- the `details` of the `mfa_recovery_requested` audit row. The authenticator holds no SELECT on `audit_log`; it reads exactly that one row through this
-- function (this organisation, this requester, this target, that action, success only) and nothing else of the trail.
CREATE FUNCTION public.auth_recovery_request_details(p_org UUID, p_requested_by UUID, p_target UUID) RETURNS JSONB
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT a.details FROM public.audit_log a
     WHERE a.org_id = p_org AND a.user_id = p_requested_by AND a.action = 'mfa_recovery_requested'
       AND a.outcome = 'success' AND a.resource_id = p_target::text
     ORDER BY a.log_id DESC LIMIT 1
$$;

-- ── 2. retention, bound per organisation ─────────────────────────────────────────────────────────────────────────────────────────────

CREATE FUNCTION public.bind_retention_tenant(p_org UUID) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organisations o WHERE o.org_id = p_org) THEN
        RAISE EXCEPTION 'bind_retention_tenant: no such organisation' USING ERRCODE = '28000';
    END IF;
    PERFORM public._tenant_bind(p_org, 'system', NULL);
    RETURN p_org;
END;
$$;

-- the worker's organisation list (it processes every organisation's queue by design; it binds one per transaction afterwards)
CREATE FUNCTION public.worker_active_organisations() RETURNS TABLE (org_id UUID)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT o.org_id FROM public.organisations o WHERE NOT o.disabled ORDER BY o.org_id
$$;

-- the scheduler's work list: (organisation, artefact class, days). Only configuration, no clinical row.
CREATE FUNCTION public.retention_policy_schedule() RETURNS TABLE (org_id UUID, artefact_class TEXT, retention_days INTEGER)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT p.org_id, p.artefact_class, p.retention_days FROM public.retention_policies p
$$;

REVOKE ALL ON FUNCTION public.bound_principal()                       FROM PUBLIC;
REVOKE ALL ON FUNCTION public.session_patient_by_hash(BYTEA)         FROM PUBLIC;
REVOKE ALL ON FUNCTION public.worker_job_bind(TEXT, UUID)            FROM PUBLIC;
REVOKE ALL ON FUNCTION public.worker_job_end(TEXT)                   FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_sessions_end_user(UUID, UUID, UUID) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_patient_sessions_end_login(UUID, UUID, UUID) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_role_assignments(UUID, UUID)       FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_recovery_request_details(UUID, UUID, UUID) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_session_terminate(UUID)          FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_sessions_terminate_user(UUID)    FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_patient_sessions_terminate_login(UUID) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_sessions_terminate_all()         FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_totp_enrol(UUID, TEXT, TIMESTAMPTZ, TEXT[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.bind_retention_tenant(UUID)             FROM PUBLIC;
REVOKE ALL ON FUNCTION public.retention_policy_schedule()             FROM PUBLIC;
REVOKE ALL ON FUNCTION public.worker_active_organisations()           FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.bound_principal()                       TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.session_patient_by_hash(BYTEA)         TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.worker_job_bind(TEXT, UUID)            TO clinical_worker;
GRANT EXECUTE ON FUNCTION public.worker_job_end(TEXT)                   TO clinical_worker;
GRANT EXECUTE ON FUNCTION public.auth_sessions_end_user(UUID, UUID, UUID) TO clinical_auth;
GRANT EXECUTE ON FUNCTION public.auth_patient_sessions_end_login(UUID, UUID, UUID) TO clinical_auth;
GRANT EXECUTE ON FUNCTION public.auth_role_assignments(UUID, UUID)       TO clinical_auth;
GRANT EXECUTE ON FUNCTION public.auth_recovery_request_details(UUID, UUID, UUID) TO clinical_auth;
GRANT EXECUTE ON FUNCTION public.tenant_session_terminate(UUID)          TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.tenant_sessions_terminate_user(UUID)    TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.tenant_patient_sessions_terminate_login(UUID) TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.tenant_sessions_terminate_all()         TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.tenant_totp_enrol(UUID, TEXT, TIMESTAMPTZ, TEXT[]) TO clinical_web, clinical_worker;
GRANT EXECUTE ON FUNCTION public.bind_retention_tenant(UUID)             TO clinical_retention;
GRANT EXECUTE ON FUNCTION public.retention_policy_schedule()             TO clinical_retention;
GRANT EXECUTE ON FUNCTION public.worker_active_organisations()           TO clinical_worker;
GRANT EXECUTE ON FUNCTION public.bound_tenant()                          TO clinical_retention;

-- ── 3. the legacy policies are dropped; retention gets a bound one ──────────────────────────────────────────────────────────────────

DO $$
DECLARE t TEXT;
BEGIN
    FOR t IN
        SELECT c.table_name FROM information_schema.columns c
          JOIN information_schema.tables x ON x.table_schema = c.table_schema AND x.table_name = c.table_name AND x.table_type = 'BASE TABLE'
         WHERE c.table_schema = 'public' AND c.column_name = 'org_id' AND c.table_name <> 'tenant_binding'
         ORDER BY 1
    LOOP
        EXECUTE format('DROP POLICY IF EXISTS legacy_app ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS legacy_retention ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS org_isolation ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS org_isolation_read ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS org_isolation_insert ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS retention_read ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS retention_insert ON public.%I', t);
        EXECUTE format('CREATE POLICY tenant_bound_retention ON public.%I FOR ALL TO clinical_retention USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()))', t);
    END LOOP;
END
$$;

-- ── 4. clinical_app: snapshot, revoke, then the provisioning INSERTs ────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS clinical_private.legacy_app_grants (
    relname   TEXT NOT NULL,
    relkind   "char" NOT NULL,
    attname   TEXT,
    privilege TEXT NOT NULL
);
REVOKE ALL ON clinical_private.legacy_app_grants FROM PUBLIC, clinical_app, clinical_retention, clinical_web, clinical_worker, clinical_auth;
DELETE FROM clinical_private.legacy_app_grants;

INSERT INTO clinical_private.legacy_app_grants (relname, relkind, attname, privilege)
SELECT c.relname, c.relkind, NULL, a.privilege_type
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace CROSS JOIN LATERAL aclexplode(c.relacl) a
 WHERE n.nspname = 'public' AND c.relkind IN ('r', 'S') AND a.grantee = 'clinical_app'::regrole
UNION ALL
SELECT c.relname, c.relkind, att.attname, a.privilege_type
  FROM pg_attribute att JOIN pg_class c ON c.oid = att.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
  CROSS JOIN LATERAL aclexplode(att.attacl) a
 WHERE n.nspname = 'public' AND c.relkind = 'r' AND att.attacl IS NOT NULL AND a.grantee = 'clinical_app'::regrole;

DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN SELECT DISTINCT relname, relkind, attname FROM clinical_private.legacy_app_grants
              WHERE relname <> 'schema_migrations' ORDER BY relname, attname NULLS FIRST
    LOOP
        IF r.attname IS NOT NULL THEN
            EXECUTE format('REVOKE ALL (%I) ON public.%I FROM clinical_app', r.attname, r.relname);
        ELSIF r.relkind = 'S' THEN
            EXECUTE format('REVOKE ALL ON SEQUENCE public.%I FROM clinical_app', r.relname);
        ELSE
            EXECUTE format('REVOKE ALL ON public.%I FROM clinical_app', r.relname);
        END IF;
    END LOOP;
END
$$;

-- INDEPENDENT-VERIFICATION FINDING (V1), fixed before this migration was applied anywhere. With `WITH CHECK (true)` on `users` and `role_assignments`
-- the INSERT-only provisioning credential could add a user, an ADMINISTRATOR assignment and a one-time enrolment-code hash to ANY EXISTING organisation, and
-- then enrol a second factor and log in as that Administrator (measured end to end through the HTTP application): a full takeover of the tenant, although
-- this migration describes the role as unable to "read or change any tenant's data". Provisioning legitimately creates a NEW organisation with its first user
-- and first Administrator assignment, so the two policies now admit a row only for an organisation that has none yet. The check cannot read those tables
-- as `clinical_app` (it holds no SELECT), hence a small definer function (the only privilege it gives `clinical_app` is the yes/no answer).
CREATE FUNCTION public.provisioning_may_insert(p_org UUID, p_what TEXT) RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT CASE p_what
        WHEN 'users'            THEN p_org IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.users u WHERE u.org_id = p_org)
        WHEN 'role_assignments' THEN p_org IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.role_assignments r WHERE r.org_id = p_org)
        ELSE false
    END
$$;
REVOKE ALL ON FUNCTION public.provisioning_may_insert(UUID, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.provisioning_may_insert(UUID, TEXT) TO clinical_app;

GRANT INSERT ON organisations, users, role_assignments, audit_log TO clinical_app;
GRANT USAGE  ON SEQUENCE audit_log_log_id_seq TO clinical_app;
CREATE POLICY provision_insert ON organisations    FOR INSERT TO clinical_app WITH CHECK (true);
CREATE POLICY provision_insert ON users            FOR INSERT TO clinical_app WITH CHECK (public.provisioning_may_insert(org_id, 'users'));
CREATE POLICY provision_insert ON role_assignments FOR INSERT TO clinical_app WITH CHECK (public.provisioning_may_insert(org_id, 'role_assignments'));
CREATE POLICY provision_insert ON audit_log        FOR INSERT TO clinical_app WITH CHECK (true);

-- ── 5. readiness: the history table, for the roles that now serve requests ─────────────────────────────────────────────────────────
-- schema.sql creates `schema_migrations` after this block on a fresh install and grants the same there; this covers an upgrade.

DO $$
BEGIN
    IF to_regclass('public.schema_migrations') IS NOT NULL THEN
        GRANT SELECT ON public.schema_migrations TO clinical_web, clinical_worker, clinical_auth;
    END IF;
END
$$;
