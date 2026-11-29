-- ROLLBACK of 0022_database_authenticated_tenant_isolation.sql. Restores the state after 0021 and removes what 0022 added. Touches no
-- clinical row. Sessions minted with a token hash lose their hash (they were only usable through the new binder); legacy sessions are
-- unaffected. The three roles are cluster-level objects and are left in place (revoke their LOGIN, or DROP ROLE them, per the runbook).
DO $$
DECLARE t TEXT;
BEGIN
    FOR t IN SELECT DISTINCT tablename FROM pg_policies WHERE schemaname = 'public'
              AND policyname IN ('tenant_bound', 'auth_all', 'legacy_app', 'legacy_retention')
    LOOP
        EXECUTE format('DROP POLICY IF EXISTS tenant_bound ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS auth_all ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS legacy_app ON public.%I', t);
        EXECUTE format('DROP POLICY IF EXISTS legacy_retention ON public.%I', t);
        -- 0021 enabled row-level security on exactly these four; every other table had none before 0022
        IF t NOT IN ('users', 'samples', 'exceptions', 'audit_log') THEN
            EXECUTE format('ALTER TABLE public.%I DISABLE ROW LEVEL SECURITY', t);
        END IF;
    END LOOP;
END
$$;

DROP FUNCTION IF EXISTS public.purge_tenant_binding();
DROP FUNCTION IF EXISTS public.mint_patient_session(UUID, UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT);
DROP FUNCTION IF EXISTS public.mint_session(UUID, UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT);
DROP FUNCTION IF EXISTS public.session_end(BYTEA);
DROP FUNCTION IF EXISTS public.session_end_by_hash(BYTEA);
DROP FUNCTION IF EXISTS public.session_touch_by_hash(BYTEA);
DROP FUNCTION IF EXISTS public.session_touch(BYTEA);
DROP FUNCTION IF EXISTS public.bind_system_tenant(UUID);
DROP FUNCTION IF EXISTS public.bind_tenant(BYTEA);
DROP FUNCTION IF EXISTS public.bind_tenant_by_hash(BYTEA);
DROP FUNCTION IF EXISTS public._tenant_bind(UUID, TEXT, UUID);
DROP FUNCTION IF EXISTS public.bound_tenant();
DROP TABLE IF EXISTS clinical_private.tenant_binding;
DROP SCHEMA IF EXISTS clinical_private;

DROP INDEX IF EXISTS public.patient_sessions_token_hash;
DROP INDEX IF EXISTS public.sessions_token_hash;
ALTER TABLE patient_sessions DROP COLUMN IF EXISTS token_hash;
ALTER TABLE sessions         DROP COLUMN IF EXISTS token_hash;
ALTER TABLE patient_logins DROP COLUMN IF EXISTS auth_verified_at;
ALTER TABLE users          DROP COLUMN IF EXISTS auth_verified_at;
ALTER TABLE users          DROP COLUMN IF EXISTS mfa_recovery_requested_at;
ALTER TABLE users          DROP COLUMN IF EXISTS mfa_recovery_requested_by;
ALTER TABLE users          DROP COLUMN IF EXISTS mfa_enrolment_code_expires_at;
ALTER TABLE users          DROP COLUMN IF EXISTS mfa_enrolment_code_hash;

DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r', 'S') LOOP
        EXECUTE format('REVOKE ALL ON %s public.%I FROM clinical_web, clinical_worker, clinical_auth',
                       (SELECT CASE relkind WHEN 'S' THEN 'SEQUENCE' ELSE 'TABLE' END FROM pg_class WHERE relname = r.relname AND relnamespace = 'public'::regnamespace), r.relname);
    END LOOP;
END
$$;
REVOKE USAGE ON SCHEMA public FROM clinical_web, clinical_worker, clinical_auth;
