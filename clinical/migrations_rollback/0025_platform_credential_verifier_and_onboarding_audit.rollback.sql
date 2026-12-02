-- ROLLBACK of 0025_platform_credential_verifier_and_onboarding_audit.sql. Restores the catalogue to the state after 0024 (privileges and policy included) and
-- touches no row except that it drops the one generated column `activation_code_set`. Run it BEFORE any rollback of 0024.
-- IMPORTANT: roll back the APPLICATION to the 0024-era platform service FIRST (or at the same time): the 0025-era service calls the functions dropped here
-- and the 0024-era service reads the credential columns restored here. Break-glass: the CLI runs as the database owner and is unaffected either way.

-- PART B: restore the 0024 grants exactly, then drop what 0025 added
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

-- PART A: the 0024 policy, byte for byte
DROP POLICY IF EXISTS platform_read ON audit_log;
CREATE POLICY platform_read ON audit_log FOR SELECT TO clinical_platform
    USING (actor_role IN ('PlatformOperator', 'PlatformBootstrap') AND (SELECT public.platform_operator_is_bound()));
