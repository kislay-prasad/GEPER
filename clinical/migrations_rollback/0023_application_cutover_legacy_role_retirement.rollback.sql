-- ROLLBACK of 0023_application_cutover_legacy_role_retirement.sql. Restores the state after 0022: the legacy roles regain the privileges
-- snapshotted in clinical_private.legacy_app_grants and the permissive legacy / 0021 policies; the 0023 functions and policies are removed.
-- Touches no clinical row. NOTE: rolling this back re-opens the legacy roles' tenant bypass; do it only to restore a pre-cutover application.
DO $$
DECLARE t TEXT;
BEGIN
    FOR t IN
        SELECT c.table_name FROM information_schema.columns c
          JOIN information_schema.tables x ON x.table_schema = c.table_schema AND x.table_name = c.table_name AND x.table_type = 'BASE TABLE'
         WHERE c.table_schema = 'public' AND c.column_name = 'org_id' AND c.table_name <> 'tenant_binding'
         ORDER BY 1
    LOOP
        EXECUTE format('DROP POLICY IF EXISTS tenant_bound_retention ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS provision_insert ON public.%I', t);
        IF t NOT IN ('users', 'samples', 'exceptions', 'audit_log') THEN
            EXECUTE format('CREATE POLICY legacy_app ON public.%I FOR ALL TO clinical_app USING (true) WITH CHECK (true)', t);
        END IF;
        IF t NOT IN ('users', 'audit_log') THEN
            EXECUTE format('CREATE POLICY legacy_retention ON public.%I FOR ALL TO clinical_retention USING (true) WITH CHECK (true)', t);
        END IF;
    END LOOP;
END
$$;

CREATE POLICY org_isolation ON users      FOR ALL TO clinical_app
    USING (public.org_context() IS NULL OR org_id = public.org_context())
    WITH CHECK (public.org_context() IS NULL OR org_id = public.org_context());
CREATE POLICY org_isolation ON samples    FOR ALL TO clinical_app
    USING (public.org_context() IS NULL OR org_id = public.org_context())
    WITH CHECK (public.org_context() IS NULL OR org_id = public.org_context());
CREATE POLICY org_isolation ON exceptions FOR ALL TO clinical_app
    USING (public.org_context() IS NULL OR org_id = public.org_context())
    WITH CHECK (public.org_context() IS NULL OR org_id = public.org_context());
CREATE POLICY org_isolation_read   ON audit_log FOR SELECT TO clinical_app
    USING (public.org_context() IS NULL OR org_id = public.org_context());
CREATE POLICY org_isolation_insert ON audit_log FOR INSERT TO clinical_app
    WITH CHECK (public.org_context() IS NULL OR org_id IS NULL OR org_id = public.org_context());
CREATE POLICY retention_read   ON users     FOR SELECT TO clinical_retention USING (true);
CREATE POLICY retention_insert ON audit_log FOR INSERT TO clinical_retention WITH CHECK (true);

-- restore clinical_app exactly from the snapshot (after clearing what 0023 granted it)
DO $$
DECLARE r RECORD;
BEGIN
    REVOKE ALL ON organisations, users, role_assignments, audit_log FROM clinical_app;
    REVOKE ALL ON SEQUENCE audit_log_log_id_seq FROM clinical_app;
    FOR r IN SELECT relname, relkind, attname, privilege FROM clinical_private.legacy_app_grants ORDER BY relname, attname NULLS FIRST
    LOOP
        IF r.attname IS NOT NULL THEN
            EXECUTE format('GRANT %s (%I) ON public.%I TO clinical_app', r.privilege, r.attname, r.relname);
        ELSIF r.relkind = 'S' THEN
            EXECUTE format('GRANT %s ON SEQUENCE public.%I TO clinical_app', r.privilege, r.relname);
        ELSE
            EXECUTE format('GRANT %s ON public.%I TO clinical_app', r.privilege, r.relname);
        END IF;
    END LOOP;
END
$$;
DROP TABLE IF EXISTS clinical_private.legacy_app_grants;

DO $$
BEGIN
    IF to_regclass('public.schema_migrations') IS NOT NULL THEN
        REVOKE SELECT ON public.schema_migrations FROM clinical_web, clinical_worker, clinical_auth;
    END IF;
END
$$;

DROP FUNCTION IF EXISTS public.provisioning_may_insert(UUID, TEXT);
DROP FUNCTION IF EXISTS public.worker_active_organisations();
DROP FUNCTION IF EXISTS public.auth_recovery_request_details(UUID, UUID, UUID);
DROP FUNCTION IF EXISTS public.auth_role_assignments(UUID, UUID);
DROP FUNCTION IF EXISTS public.auth_patient_sessions_end_login(UUID, UUID, UUID);
DROP FUNCTION IF EXISTS public.auth_sessions_end_user(UUID, UUID, UUID);
DROP FUNCTION IF EXISTS public.session_patient_by_hash(BYTEA);
DROP FUNCTION IF EXISTS public.worker_job_end(TEXT);
DROP FUNCTION IF EXISTS public.worker_job_bind(TEXT, UUID);
DROP TABLE IF EXISTS clinical_private.worker_jobs;
GRANT EXECUTE ON FUNCTION public.bind_system_tenant(UUID) TO clinical_worker;
DROP FUNCTION IF EXISTS public.retention_policy_schedule();
DROP FUNCTION IF EXISTS public.bind_retention_tenant(UUID);
DROP FUNCTION IF EXISTS public.tenant_totp_enrol(UUID, TEXT, TIMESTAMPTZ, TEXT[]);
DROP FUNCTION IF EXISTS public.tenant_sessions_terminate_all();
DROP FUNCTION IF EXISTS public.tenant_patient_sessions_terminate_login(UUID);
DROP FUNCTION IF EXISTS public.tenant_sessions_terminate_user(UUID);
DROP FUNCTION IF EXISTS public.tenant_session_terminate(UUID);
DROP FUNCTION IF EXISTS public._tenant_admin();
DROP FUNCTION IF EXISTS public.bound_principal();
REVOKE EXECUTE ON FUNCTION public.bound_tenant() FROM clinical_retention;
