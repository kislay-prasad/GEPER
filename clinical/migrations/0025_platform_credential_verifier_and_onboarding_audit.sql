-- clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql
-- ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
-- ONE COORDINATED MIGRATION FOR TWO FOUNDER DECISIONS OF 2026-12-02. ADDITIVE ON THE FROZEN 0024 (it edits no earlier migration and no earlier rollback).
-- GEPER prepares, tests and signs this package; the HOSPITAL DBA executes it and its rollback after hospital approval and ONLY AFTER 0024 HAS BEEN
-- INDEPENDENTLY ASSESSED. NOTHING HERE IS APPROVED OR ASSESSED, and no database but scratch ones has run it. Part A and part B are independent of each other
-- (neither reads what the other writes); they ship together because the founder decided one migration, and they are separated below so each is traceable.
--
--   PART A: ONB-51  the platform may read EXACTLY ONE hospital-side event, `invitation_accepted` of an INITIAL-ADMINISTRATOR invitation, through a
--                   data-minimised function (no user_id, no ip_address); the audit_log row policy is unchanged.
--   PART B: ONB-41  Option B. The platform service no longer reads or writes credential material. Password, backup-code and activation-code
--                   verification, the failed-attempt counters and the single-use marks move into SECURITY DEFINER functions; `clinical_platform` loses
--                   SELECT on `password_hash`, `totp_secret`, `activation_code_hash` and on the backup-code table, and UPDATE on the counters.
--
-- WHAT PART B DOES NOT DO (stated so it is not read as a box ticked): the authenticator (TOTP) secret is encrypted by a key the APPLICATION holds, so the
-- database cannot verify an authenticator code. The function that verifies the password therefore releases the ENCRYPTED secret, and only when the password
-- verified, the operator is active and the account is not locked. A stolen `clinical_platform` connection can no longer dump the hashes or the encrypted
-- secrets; it can still ask the database to check guesses (counted toward the lockout, exactly as the service's own guesses are). The plaintext password is
-- now a bind parameter of a statement the DATABASE executes: it must never be logged (`log_min_duration_statement`, `log_statement`, `pg_stat_statements`
-- with parameters, `auto_explain`); the hospital DBA checks that before go-live (docs/review/REMAINING_GAPS_EXECUTION_PLAN.md).
--
-- DATA PRESERVATION: no row of any table is rewritten except that ONE generated column (`activation_code_set`) is added to `platform_operators`. Every
-- existing bcrypt hash keeps verifying: `$2a$`, `$2y$` and `$2b$` (what the Python bcrypt library writes: pgcrypto's `crypt` reads `$2b$` as `$2a$`, a
-- prefix rewrite that does not change the result for a password of at most 72 bytes) and the AUTH-14 long-password form `$gs256$` (bcrypt of
-- base64(HMAC-SHA256 under the public domain key `geper.password.prehash.v1`), reproduced exactly with pgcrypto's `hmac`).
-- LOCK-OUT PREVENTION: 0025 is ONE transaction (the runner's); every grant it removes is replaced in the same transaction by the function that serves the
-- same read; the MIGRATION-ASSERT lines below fail the migration (and roll it back) if a replacement is missing or a privilege survived. The break-glass
-- CLI (`clinical/platform_bootstrap.py`) runs as the database OWNER and is untouched by these revokes (checked by test).
-- ROLLBACK: clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql restores the 0024 grants and policy.
-- ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

-- MIGRATION-ASSERT: to_regclass('platform_operators') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_operator_is_bound()') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_password_check(text,text,timestamptz)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_activation_check(text,text,timestamptz)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_current_password_ok(text)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_step_up_secret(timestamptz)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_bump_failure(uuid,integer,timestamptz)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_spend_totp_step(uuid,bigint)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_consume_backup_code(uuid,text)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_cred_mark_verified(uuid)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_initial_admin_acceptances(uuid,bigint,integer)') IS NOT NULL
-- MIGRATION-ASSERT: has_function_privilege('clinical_platform', 'platform_initial_admin_acceptances(uuid,bigint,integer)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_platform', 'platform_cred_password_check(text,text,timestamptz)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_platform', 'platform_cred_consume_backup_code(uuid,text)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_platform', 'platform_operators', 'password_hash', 'SELECT')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_platform', 'platform_operators', 'totp_secret', 'SELECT')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_platform', 'platform_operators', 'activation_code_hash', 'SELECT')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_platform', 'platform_operator_backup_codes', 'SELECT')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_platform', 'platform_operators', 'failed_login_attempts', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_platform', 'platform_operators', 'email', 'SELECT')

-- ══ PART A — ONB-51 (DATA-MINIMISED: a function, NOT a wider row policy) ═══════════════════════════════════════════════════════════════════════════
-- The hospital-side `invitation_accepted` row (written by `auth_invitation_activate`, actor_role NULL, in the hospital's organisation) was invisible to the
-- operator who issued the invitation. A row policy cannot restrict COLUMNS, and `audit_log` is column-granted table-wide, so widening `platform_read` would
-- have exposed the row's `user_id` and `ip_address` (the new administrator's identifiers) as well. The workflow ("did the hospital's first administrator accept?")
-- needs neither, so the `platform_read` policy is LEFT EXACTLY AS 0024 MADE IT and the one event is served by a definer function that returns ONLY
-- (log_id, org_id, timestamp, invitation_id, outcome): `log_id` lets the hospital's own DBA / auditor find the full row. Rows qualify only when
-- action = 'invitation_accepted', resource_type = 'staff_invitation', actor_role IS NULL and resource_id names a staff_invitations row of the SAME
-- organisation whose purpose is 'initial_administrator'. Outside a transaction bound to an active operator it returns NO rows. EXECUTE: clinical_platform.
CREATE FUNCTION public.platform_initial_admin_acceptances(p_org_id UUID DEFAULT NULL, p_before_log_id BIGINT DEFAULT NULL, p_limit INTEGER DEFAULT 100)
RETURNS TABLE (log_id BIGINT, org_id UUID, "timestamp" TIMESTAMPTZ, invitation_id UUID, outcome TEXT)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT a.log_id, a.org_id, a."timestamp", i.invitation_id, a.outcome
      FROM public.audit_log a
      JOIN public.staff_invitations i ON i.invitation_id::text = a.resource_id AND i.org_id = a.org_id AND i.purpose = 'initial_administrator'
     WHERE public.platform_operator_is_bound()
       AND a.actor_role IS NULL AND a.action = 'invitation_accepted' AND a.resource_type = 'staff_invitation'
       AND (p_org_id IS NULL OR a.org_id = p_org_id)
       AND (p_before_log_id IS NULL OR a.log_id < p_before_log_id)
     ORDER BY a.log_id DESC
     LIMIT CASE WHEN COALESCE(p_limit, 100) < 1 THEN 1 WHEN p_limit > 500 THEN 500 ELSE COALESCE(p_limit, 100) END
$$;
REVOKE ALL ON FUNCTION public.platform_initial_admin_acceptances(UUID, BIGINT, INTEGER) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.platform_initial_admin_acceptances(UUID, BIGINT, INTEGER) TO clinical_platform;

-- ══ PART B — ONB-41 (Option B) ════════════════════════════════════════════════════════════════════════════════════════════════════════════
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- the one non-secret fact the service still needs about the activation code: whether one is set (the column itself stops being readable)
ALTER TABLE platform_operators ADD COLUMN activation_code_set BOOLEAN GENERATED ALWAYS AS (activation_code_hash IS NOT NULL) STORED;

-- the bcrypt comparison, once, for every credential kind. NOT granted to anyone: only the functions below call it. It never raises (a malformed stored
-- value is "no match") and a candidate longer than 72 bytes against a plain bcrypt hash is refused after the same amount of work (no silent truncation).
CREATE FUNCTION public._platform_bcrypt_matches(p_plain TEXT, p_stored TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_tail TEXT; v_cand TEXT; v_out TEXT;
BEGIN
    IF p_plain IS NULL OR p_stored IS NULL OR p_stored = '' THEN RETURN FALSE; END IF;
    IF pg_catalog.left(p_stored, 7) = '$gs256$' THEN
        v_tail := pg_catalog.substr(p_stored, 8);
        v_cand := pg_catalog.encode(public.hmac(pg_catalog.convert_to(p_plain, 'UTF8'), 'geper.password.prehash.v1'::bytea, 'sha256'), 'base64');
    ELSE
        v_tail := p_stored;
        v_cand := p_plain;
        IF pg_catalog.octet_length(pg_catalog.convert_to(p_plain, 'UTF8')) > 72 THEN
            PERFORM public.crypt('x', CASE WHEN pg_catalog.left(v_tail, 4) IN ('$2b$', '$2y$') THEN '$2a$' || pg_catalog.substr(v_tail, 5) ELSE v_tail END);  -- the same work as a real check; the answer is no
            RETURN FALSE;
        END IF;
    END IF;
    -- pgcrypto reads $2a$; the Python library writes $2b$ and some tools $2y$: the algorithm is the same for a password of at most 72 bytes, so the prefix
    -- is normalised on BOTH sides of the comparison (pgcrypto may rewrite it on output)
    IF pg_catalog.left(v_tail, 4) IN ('$2b$', '$2y$') THEN v_tail := '$2a$' || pg_catalog.substr(v_tail, 5); END IF;
    v_out := public.crypt(v_cand, v_tail);
    IF pg_catalog.left(v_out, 4) IN ('$2b$', '$2y$') THEN v_out := '$2a$' || pg_catalog.substr(v_out, 5); END IF;
    RETURN v_out = v_tail;
EXCEPTION WHEN OTHERS THEN
    RETURN FALSE;
END;
$$;

-- the work an unknown address (or a locked / password-less operator, or an operator with no backup code left) must still cost: ONE bcrypt operation at the cost
-- the most recently set operator password has (what the service's hasher currently produces; 12 when there is none), so the answer's time does not say which case it was.
-- The result is discarded. It never touches a credential: the candidate is hashed with a fresh salt.
CREATE FUNCTION public._platform_equalise(p_plain TEXT) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_cost INTEGER;
BEGIN
    SELECT pg_catalog.substring(x.password_hash, '^\$2[abxy]\$([0-9][0-9])\$')::integer INTO v_cost
      FROM public.platform_operators x WHERE x.password_hash LIKE '$2%' ORDER BY x.password_changed_at DESC NULLS LAST, x.updated_at DESC LIMIT 1;
    PERFORM public.crypt(COALESCE(p_plain, ''), public.gen_salt('bf', COALESCE(v_cost, 12)));
EXCEPTION WHEN OTHERS THEN
    PERFORM public.crypt(COALESCE(p_plain, ''), public.gen_salt('bf', 12));
END;
$$;

-- LOGIN, PART 1: the password. Returns facts, never a hash. The encrypted authenticator secret is released ONLY when the password verified, the operator is
-- active and the account is not locked at `p_now` (the service's clock, as for the lockout it computes). Exactly one bcrypt comparison on every path.
CREATE FUNCTION public.platform_cred_password_check(p_email TEXT, p_password TEXT, p_now TIMESTAMPTZ)
RETURNS TABLE (operator_id UUID, status TEXT, locked_until TIMESTAMPTZ, has_password BOOLEAN, password_ok BOOLEAN, second_factor_enrolled BOOLEAN, totp_secret TEXT)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
DECLARE o RECORD; v_ok BOOLEAN; v_locked BOOLEAN;
BEGIN
    SELECT x.operator_id, x.status, x.locked_until, x.password_hash, x.totp_secret INTO o FROM public.platform_operators x WHERE x.email = p_email;
    IF NOT FOUND THEN
        PERFORM public._platform_equalise(p_password);
        RETURN;
    END IF;
    v_locked := o.locked_until IS NOT NULL AND o.locked_until > p_now;
    IF v_locked OR o.password_hash IS NULL OR o.password_hash = '' THEN
        PERFORM public._platform_equalise(p_password);   -- one comparison, whatever the reason
        v_ok := FALSE;
    ELSE
        v_ok := public._platform_bcrypt_matches(p_password, o.password_hash);
    END IF;
    RETURN QUERY SELECT o.operator_id, o.status, o.locked_until, (o.password_hash IS NOT NULL AND o.password_hash <> ''), v_ok, (o.totp_secret IS NOT NULL),
        CASE WHEN v_ok AND o.status = 'active' AND NOT v_locked THEN o.totp_secret ELSE NULL END;
END;
$$;

-- ACTIVATION: verifies the activation code of the operator named by the address. `eligible` is the service's rule (not locked, activatable status, a code
-- set and not expired); `code_ok` is true only when eligible AND the code matches; `fingerprint` (SHA-256 of the stored hash, the value the sealed
-- enrolment ticket binds to) is released only when code_ok. One bcrypt comparison on every path.
CREATE FUNCTION public.platform_cred_activation_check(p_email TEXT, p_code TEXT, p_now TIMESTAMPTZ)
RETURNS TABLE (operator_id UUID, email TEXT, eligible BOOLEAN, code_ok BOOLEAN, fingerprint TEXT)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
DECLARE o RECORD; v_eligible BOOLEAN; v_ok BOOLEAN := FALSE;
BEGIN
    SELECT x.operator_id, x.email, x.status, x.locked_until, x.bootstrap_origin, x.approved_by, x.totp_secret, x.activation_code_hash, x.activation_code_expires_at
      INTO o FROM public.platform_operators x WHERE x.email = p_email;
    IF NOT FOUND THEN
        PERFORM public._platform_equalise(p_code);
        RETURN;
    END IF;
    v_eligible := NOT (o.locked_until IS NOT NULL AND o.locked_until > p_now)
        AND ((o.status = 'pending_activation' AND (o.bootstrap_origin OR o.approved_by IS NOT NULL)) OR (o.status = 'active' AND o.totp_secret IS NULL))
        AND o.activation_code_hash IS NOT NULL AND o.activation_code_expires_at IS NOT NULL AND o.activation_code_expires_at > p_now;
    IF v_eligible THEN
        v_ok := public._platform_bcrypt_matches(p_code, o.activation_code_hash);
    ELSE
        PERFORM public._platform_equalise(p_code);
    END IF;
    RETURN QUERY SELECT o.operator_id, o.email, v_eligible, v_ok,
        CASE WHEN v_ok THEN pg_catalog.encode(public.digest(pg_catalog.convert_to(o.activation_code_hash, 'UTF8'), 'sha256'), 'hex') ELSE NULL END;
END;
$$;

-- CHANGE PASSWORD: is this the bound operator's current password? (no hash leaves; the caller counts a miss with platform_cred_bump_failure)
CREATE FUNCTION public.platform_cred_current_password_ok(p_password TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_op UUID; v_hash TEXT;
BEGIN
    SELECT b.operator_id INTO v_op FROM public._platform_operator() b;
    SELECT x.password_hash INTO v_hash FROM public.platform_operators x WHERE x.operator_id = v_op;
    IF v_hash IS NULL OR v_hash = '' THEN
        PERFORM public._platform_equalise(p_password);
        RETURN FALSE;
    END IF;
    RETURN public._platform_bcrypt_matches(p_password, v_hash);
END;
$$;

-- STEP-UP: the encrypted authenticator secret of the BOUND operator, released only while active, enrolled and not locked
CREATE FUNCTION public.platform_cred_step_up_secret(p_now TIMESTAMPTZ) RETURNS TEXT
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_op UUID; o RECORD;
BEGIN
    SELECT b.operator_id INTO v_op FROM public._platform_operator() b;
    SELECT x.totp_secret, x.locked_until INTO o FROM public.platform_operators x WHERE x.operator_id = v_op AND x.status = 'active';
    IF NOT FOUND OR o.totp_secret IS NULL OR (o.locked_until IS NOT NULL AND o.locked_until > p_now) THEN RETURN NULL; END IF;
    RETURN o.totp_secret;
END;
$$;

-- the failed-attempt counter and the lockout (same arithmetic the service used: lock at `p_max` consecutive failures until `p_lock_until`)
CREATE FUNCTION public.platform_cred_bump_failure(p_operator UUID, p_max INTEGER, p_lock_until TIMESTAMPTZ) RETURNS VOID
LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    UPDATE public.platform_operators SET failed_login_attempts = failed_login_attempts + 1,
        locked_until = CASE WHEN failed_login_attempts + 1 >= p_max THEN p_lock_until ELSE locked_until END, updated_at = pg_catalog.now()
     WHERE operator_id = p_operator
$$;

-- the single-use rule for an authenticator step (RFC 6238 5.2): accepted only if newer than the last accepted FOR THIS OPERATOR
CREATE FUNCTION public.platform_cred_spend_totp_step(p_operator UUID, p_step BIGINT) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n INTEGER;
BEGIN
    UPDATE public.platform_operators SET totp_last_used_step = p_step, updated_at = pg_catalog.now()
     WHERE operator_id = p_operator AND (totp_last_used_step IS NULL OR totp_last_used_step < p_step);
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n = 1;
END;
$$;

-- a backup code: every unused code of the operator is compared (the same work whichever matches), the first match is consumed
CREATE FUNCTION public.platform_cred_consume_backup_code(p_operator UUID, p_code TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE r RECORD; v_match UUID; v_seen BOOLEAN := FALSE; n INTEGER;
BEGIN
    FOR r IN SELECT c.code_id, c.code_hash FROM public.platform_operator_backup_codes c WHERE c.operator_id = p_operator AND c.used_at IS NULL ORDER BY c.created_at LOOP
        v_seen := TRUE;
        IF public._platform_bcrypt_matches(p_code, r.code_hash) AND v_match IS NULL THEN v_match := r.code_id; END IF;
    END LOOP;
    IF NOT v_seen THEN PERFORM public._platform_equalise(p_code); END IF;
    IF v_match IS NULL THEN RETURN FALSE; END IF;
    UPDATE public.platform_operator_backup_codes SET used_at = pg_catalog.now() WHERE code_id = v_match AND used_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n = 1;
END;
$$;

-- the single-use "just authenticated" mark that `platform_mint_session` and `platform_operator_activate` demand
CREATE FUNCTION public.platform_cred_mark_verified(p_operator UUID) RETURNS VOID
LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$ UPDATE public.platform_operators SET auth_verified_at = pg_catalog.now(), updated_at = pg_catalog.now() WHERE operator_id = p_operator $$;

REVOKE ALL ON FUNCTION public._platform_bcrypt_matches(TEXT, TEXT)                      FROM PUBLIC;
REVOKE ALL ON FUNCTION public._platform_equalise(TEXT)                                  FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_password_check(TEXT, TEXT, TIMESTAMPTZ)     FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_activation_check(TEXT, TEXT, TIMESTAMPTZ)   FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_current_password_ok(TEXT)                   FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_step_up_secret(TIMESTAMPTZ)                 FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_bump_failure(UUID, INTEGER, TIMESTAMPTZ)    FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_spend_totp_step(UUID, BIGINT)               FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_consume_backup_code(UUID, TEXT)             FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_cred_mark_verified(UUID)                         FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.platform_cred_password_check(TEXT, TEXT, TIMESTAMPTZ)   TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_cred_activation_check(TEXT, TEXT, TIMESTAMPTZ) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_cred_current_password_ok(TEXT)                 TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_cred_step_up_secret(TIMESTAMPTZ)               TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_cred_bump_failure(UUID, INTEGER, TIMESTAMPTZ)  TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_cred_spend_totp_step(UUID, BIGINT)             TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_cred_consume_backup_code(UUID, TEXT)           TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_cred_mark_verified(UUID)                       TO clinical_platform;

-- THE REVOKES, last, after every replacement exists. The table-wide SELECT becomes a column list without the three secrets; the backup-code table and
-- the five counter columns are no longer reachable at all. Row policies `platform_all` stay (they only ever applied to the privileges that remain).
REVOKE SELECT ON platform_operators FROM clinical_platform;
DO $$
DECLARE v_cols TEXT;
BEGIN
    SELECT pg_catalog.string_agg(pg_catalog.quote_ident(a.attname), ', ' ORDER BY a.attnum) INTO v_cols
      FROM pg_catalog.pg_attribute a
     WHERE a.attrelid = 'public.platform_operators'::regclass AND a.attnum > 0 AND NOT a.attisdropped
       AND a.attname NOT IN ('password_hash', 'totp_secret', 'activation_code_hash');
    EXECUTE pg_catalog.format('GRANT SELECT (%s) ON public.platform_operators TO clinical_platform', v_cols);
END
$$;
REVOKE UPDATE (failed_login_attempts, locked_until, auth_verified_at, totp_last_used_step, updated_at) ON platform_operators FROM clinical_platform;
REVOKE SELECT (code_id, operator_id, code_hash, created_at, used_at) ON platform_operator_backup_codes FROM clinical_platform;
REVOKE UPDATE (used_at) ON platform_operator_backup_codes FROM clinical_platform;
