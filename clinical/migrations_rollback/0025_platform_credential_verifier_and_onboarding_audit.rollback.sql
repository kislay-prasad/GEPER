-- ROLLBACK of 0025_platform_credential_verifier_and_onboarding_audit.sql. Restores the catalogue to the state after 0024 (privileges included) and
-- touches no row except that it drops the one generated column `activation_code_set`. Run it BEFORE any rollback of 0024.
-- IMPORTANT: roll back the APPLICATION to the 0024-era platform service FIRST (or at the same time): the 0025-era service calls the functions dropped here
-- and the 0024-era service reads the credential columns restored here. Break-glass: the CLI runs as the database owner and is unaffected either way.

-- PART B: restore the 0024 grants exactly, then drop what 0025 added
-- 0025 left per-COLUMN SELECT entries on platform_operators: clear them first so that only the 0024 table-level grant remains (the catalogue then equals the state after 0024)
DO $rb$
DECLARE c TEXT;
BEGIN
    FOR c IN SELECT a.attname FROM pg_attribute a WHERE a.attrelid = 'public.platform_operators'::regclass AND a.attnum > 0 AND NOT a.attisdropped LOOP
        EXECUTE format('REVOKE SELECT (%I) ON public.platform_operators FROM clinical_platform', c);
    END LOOP;
END
$rb$;
GRANT SELECT ON platform_operators TO clinical_platform;
GRANT UPDATE (failed_login_attempts, locked_until, auth_verified_at, totp_last_used_step, updated_at) ON platform_operators TO clinical_platform;
GRANT SELECT (code_id, operator_id, code_hash, created_at, used_at) ON platform_operator_backup_codes TO clinical_platform;
GRANT UPDATE (used_at) ON platform_operator_backup_codes TO clinical_platform;
DROP FUNCTION IF EXISTS public.platform_cred_mark_verified(UUID);
DROP FUNCTION IF EXISTS public.platform_cred_consume_backup_code(UUID, TEXT);
DROP FUNCTION IF EXISTS public.platform_cred_spend_totp_step(UUID, BIGINT);
DROP FUNCTION IF EXISTS public.platform_cred_bump_failure(UUID, INTEGER, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_cred_step_up_secret(TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_cred_current_password_ok(TEXT);
DROP FUNCTION IF EXISTS public.platform_cred_activation_check(TEXT, TEXT, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_cred_password_check(TEXT, TEXT, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public._platform_equalise(TEXT);
DROP FUNCTION IF EXISTS public._platform_bcrypt_matches(TEXT, TEXT);
ALTER TABLE platform_operators DROP COLUMN IF EXISTS activation_code_set;

-- PART A: ONB-51 added only a function (the audit_log policy was never changed)
DROP FUNCTION IF EXISTS public.platform_initial_admin_acceptances(UUID, BIGINT, INTEGER);
