-- clinical/migrations/0024_platform_operators_and_onboarding.sql
-- ─────────────────────────────────────────────────────────────────
-- HOSPITAL ONBOARDING (design: docs/review/ONBOARDING_DESIGN.md sections 2a, 2b, 2d, 2f; work package WP1; its authoritative SQL contract is section 7 of that
-- document and the deviations from 2b are section 8). ADDITIVE: it edits none of migrations
-- 0001-0023 and none of their rollbacks. GEPER prepares, tests and signs this package; the HOSPITAL DBA executes it and its rollback after
-- hospital approval and after the independent security assessment. NOTHING HERE IS APPROVED OR ASSESSED, and no database but scratch ones has run it.
--
-- WHAT THIS ADDS
--   1. A SIXTH ROLE, `clinical_platform` (NOLOGIN here; the DBA grants LOGIN): the operator plane of the PLATFORM that onboards hospitals. It holds
--      NO privilege on any clinical or credential table of a hospital (not patients, users, sessions, role_assignments, reports ...). Its table reach
--      is: the non-secret columns of `organisations`, the `platform_*` tables, the initial-administrator rows of `staff_invitations` (never the token
--      hash) and the audit rows operators wrote. Every write to tenant-owned rows happens inside a SECURITY DEFINER `platform_*` function whose ACTOR
--      comes from `clinical_private.operator_binding` (written only by `platform_bind_session`), never from an argument: an unbound call fails
--      closed with SQLSTATE 42501. SO IS EVERY READ OF THOSE THREE TABLES (WP1b amendment): the row policies `platform_read` (organisations, audit_log) and
--      `platform_initial_administrator` (staff_invitations) require `platform_operator_is_bound()`, a STABLE definer predicate true only inside a transaction
--      bound to an ACTIVE operator; an unbound SELECT as `clinical_platform` returns zero rows. The operator tables themselves (`platform_operators`,
--      `platform_operator_backup_codes`) and `schema_migrations` stay readable without a binding: see the ACCEPTED RESIDUAL below.
--   2. THE OPERATOR NAMESPACE: `platform_operators`, `platform_operator_backup_codes`, `platform_sessions` (no `org_id`; exempt from organisation
--      scoping), and `clinical_private.operator_binding` (the (backend pid, transaction id) -> operator binding, the twin of `tenant_binding`).
--   3. THE ORGANISATION PROFILE: additive columns on `organisations` (identifier `org_code`, `status` kept in step with the authoritative `disabled`
--      by a trigger, address / contact / authorised contact / deployment metadata, provenance). Every existing INSERT stays valid (all new columns
--      have defaults) and every existing reader of `disabled` is unchanged. `clinical_web` and `clinical_worker` LOSE their table-wide INSERT/UPDATE
--      on `organisations` (a tightening: without it every new column would be writable by the request role, the same class of finding as V1 at
--      0022) and keep SELECT on the non-operator columns; `clinical_web` keeps UPDATE (disabled) only (the one write the application makes).
--   4. STAFF INVITATIONS: `staff_invitations` (hashed one-time token, purpose initial_administrator | staff_member | password_reset, expiry, revocation,
--      ONE ACTIVE INVITATION PER ORGANISATION AND E-MAIL, created_by, accepted_by/at, row-level security like every organisation table). Written only by
--      definer functions; the request role can read it without the token hash.
--   5. 38 NEW SECURITY DEFINER FUNCTIONS (30 granted to a role, 8 internal helpers no role may execute; all `SET search_path = pg_catalog, public,
--      pg_temp`, EXECUTE revoked from PUBLIC and granted per role): the
--      `platform_*` functions (clinical_platform), `tenant_invitation_*` / `tenant_password_reset_invite` / `tenant_organisation_update_profile`
--      (clinical_web), `auth_invitation_*` / `auth_password_reset_complete` (clinical_auth). Each writes its own audit row inside the function (actor
--      role 'PlatformOperator' for operator acts); no audit detail carries a secret, a token or a hash (checked by the audit helper).
--   6. THREE ADDITIVE TRIGGER FUNCTIONS (four triggers): `organisations` (status/disabled in step, `org_code` immutable, tenant roles cannot reactivate),
--      `sessions` / `patient_sessions` (no new session for an organisation that is not active: defence in depth for `mint_session`, which does not check
--      the organisation) and `role_assignments` (no Approver self-grant by an application role: the database backstop for SelfRoleGrantError).
--   7. A LOOKUP INDEX for organisation-aware login, `users (lower(email))`, and the UNIQUE index `users (org_id, lower(email))` that makes the lookup
--      unambiguous within an organisation. The unique index REFUSES THE MIGRATION (changing nothing) if an organisation already holds two accounts whose
--      e-mail differs only in letter case. Run the read-only preflight first: `python -m clinical.migrate --preflight`, or its detail form
--      `python -m clinical.migration_preflight --details 24` (identifiers and counts only, never an address). Scratch and new hospital databases are empty.
--
-- WHAT THIS DOES NOT DO. No application code uses any of it yet (the platform app, the tenant invitation routes and the login resolution are separate
-- work packages). It changes no clinical row and no existing column. ACCEPTED RESIDUAL, stated plainly: `clinical_platform` both verifies operator
-- credentials and mints operator sessions (one role, one small separate service): a compromise of that service is a compromise of the operator
-- namespace and of the platform's definer functions (register / suspend organisations, issue initial-administrator invitations), NOT of tenant clinical
-- data. The residual is exactly this and it cannot be tied to the binding: login, activation and the failure counters read and update the operator row
-- and its backup-code hashes BEFORE any session exists (nothing is bound yet), so `platform_operators` and `platform_operator_backup_codes` keep the
-- policy `platform_all` (true); `schema_migrations` (version names and checksums, no secret) is read by the unauthenticated /readyz probe. Every OTHER
-- read the platform role has is bound (above). `clinical_auth` gains EXECUTE on three functions: with a token whose hash exists it can activate that invitation (it cannot read the table or
-- create a token). WHEN THE INVITER IS A PLATFORM OPERATOR AND DELIVERY IS HAND-OVER, the operator holds a token that activates the hospital's first
-- Administrator account: detectable (audit rows record the activation), not prevented by software.
--
-- ROLLBACK: clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql. DESTRUCTIVE for the NEW tables: it discards every
-- operator, operator session, backup code and invitation; organisations registered through the platform keep their rows (only the added columns go).
-- Take a backup first. The cluster-level role `clinical_platform` is left in place (revoke its LOGIN or DROP ROLE it per the runbook).
--
-- MIGRATION-ASSERT: to_regprocedure('platform_bind_session(bytea)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('platform_register_organisation(text,text,jsonb)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('auth_invitation_activate(bytea,text,text,bigint,text[],text,inet)') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('tenant_invitation_create(text,bytea,text[],text,interval)') IS NOT NULL
-- MIGRATION-ASSERT: has_function_privilege('clinical_platform', 'platform_bind_session(bytea)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_web', 'tenant_invitation_create(text,bytea,text[],text,interval)', 'EXECUTE')
-- MIGRATION-ASSERT: has_function_privilege('clinical_auth', 'auth_invitation_lookup(bytea)', 'EXECUTE')
-- MIGRATION-ASSERT: to_regprocedure('platform_operator_is_bound()') IS NOT NULL AND has_function_privilege('clinical_platform', 'platform_operator_is_bound()', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'platform_operator_is_bound()', 'EXECUTE') AND NOT has_function_privilege('clinical_worker', 'platform_operator_is_bound()', 'EXECUTE') AND NOT has_function_privilege('clinical_auth', 'platform_operator_is_bound()', 'EXECUTE') AND NOT has_function_privilege('clinical_app', 'platform_operator_is_bound()', 'EXECUTE') AND NOT has_function_privilege('clinical_retention', 'platform_operator_is_bound()', 'EXECUTE')
-- MIGRATION-ASSERT: (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND policyname IN ('platform_read', 'platform_initial_administrator') AND roles = '{clinical_platform}' AND cmd = 'SELECT' AND qual LIKE '%platform_operator_is_bound%') = 3
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_web', 'platform_bind_session(bytea)', 'EXECUTE') AND NOT has_function_privilege('clinical_auth', 'platform_bind_session(bytea)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_platform', 'bind_tenant_by_hash(bytea)', 'EXECUTE') AND NOT has_function_privilege('clinical_platform', 'mint_session(uuid,uuid,bytea,interval,integer,inet,text)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_function_privilege('clinical_platform', 'auth_invitation_activate(bytea,text,text,bigint,text[],text,inet)', 'EXECUTE') AND NOT has_function_privilege('clinical_platform', 'tenant_invitation_create(text,bytea,text[],text,interval)', 'EXECUTE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_platform', 'patients', 'SELECT') AND NOT has_any_column_privilege('clinical_platform', 'patients', 'SELECT')
-- MIGRATION-ASSERT: NOT has_any_column_privilege('clinical_platform', 'users', 'SELECT') AND NOT has_any_column_privilege('clinical_platform', 'sessions', 'SELECT') AND NOT has_any_column_privilege('clinical_platform', 'role_assignments', 'SELECT')
-- MIGRATION-ASSERT: NOT has_any_column_privilege('clinical_platform', 'reports', 'SELECT') AND NOT has_any_column_privilege('clinical_platform', 'totp_backup_codes', 'SELECT') AND NOT has_any_column_privilege('clinical_platform', 'patient_logins', 'SELECT')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_platform', 'staff_invitations', 'token_hash', 'SELECT') AND NOT has_any_column_privilege('clinical_platform', 'staff_invitations', 'UPDATE') AND NOT has_any_column_privilege('clinical_platform', 'organisations', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_any_column_privilege('clinical_platform', 'platform_sessions', 'SELECT') AND NOT has_any_column_privilege('clinical_platform', 'platform_operators', 'INSERT')
-- MIGRATION-ASSERT: NOT has_schema_privilege('clinical_platform', 'clinical_private', 'USAGE') AND NOT has_schema_privilege('clinical_web', 'clinical_private', 'USAGE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_web', 'organisations', 'INSERT') AND NOT has_table_privilege('clinical_worker', 'organisations', 'INSERT') AND NOT has_table_privilege('clinical_web', 'organisations', 'UPDATE') AND NOT has_table_privilege('clinical_worker', 'organisations', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_web', 'organisations', 'disabled', 'UPDATE') AND NOT has_column_privilege('clinical_web', 'organisations', 'status', 'UPDATE') AND NOT has_column_privilege('clinical_worker', 'organisations', 'disabled', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_web', 'organisations', 'deployment_notes', 'SELECT') AND NOT has_column_privilege('clinical_worker', 'organisations', 'deployment_notes', 'SELECT')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_web', 'staff_invitations', 'token_hash', 'SELECT') AND NOT has_table_privilege('clinical_worker', 'staff_invitations', 'SELECT') AND NOT has_any_column_privilege('clinical_auth', 'staff_invitations', 'SELECT')
-- MIGRATION-ASSERT: has_column_privilege('clinical_auth', 'organisations', 'status', 'SELECT') AND NOT has_table_privilege('clinical_app', 'staff_invitations', 'SELECT')
-- MIGRATION-ASSERT: (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND tablename = 'staff_invitations' AND policyname = 'tenant_bound' AND 'clinical_web' = ANY (roles)) = 1
-- MIGRATION-ASSERT: (SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND policyname = 'tenant_bound' AND 'clinical_web' = ANY (roles)) = (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attname = 'org_id' AND NOT a.attisdropped AND a.attnum > 0)
-- MIGRATION-ASSERT: (SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal AND c.relnamespace = 'public'::regnamespace AND t.tgname IN ('trg_organisations_maintain', 'trg_sessions_org_active', 'trg_patient_sessions_org_active', 'trg_role_assignments_no_self_approver')) = 4
-- MIGRATION-ASSERT: EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'clinical_private' AND c.relname = 'operator_binding' AND NOT has_table_privilege('clinical_platform', c.oid, 'SELECT') AND NOT has_table_privilege('clinical_web', c.oid, 'SELECT'))
-- MIGRATION-ASSERT: to_regclass('public.users_org_lower_email_unique') IS NOT NULL AND to_regclass('public.users_lower_email') IS NOT NULL

-- ── 1. the sixth role ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

DO $$
DECLARE r TEXT;
BEGIN
    FOREACH r IN ARRAY ARRAY['clinical_platform'] LOOP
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

GRANT USAGE ON SCHEMA public TO clinical_platform;

-- ── 2. the operator namespace: no org_id, no tenant row ──────────────────────────────────────────────────────────────────────────

CREATE TABLE platform_operators (
    operator_id                UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    email                      TEXT        NOT NULL CHECK (char_length(email) BETWEEN 3 AND 320 AND email = lower(btrim(email))),
    display_name               TEXT        NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 200),
    role                       TEXT        NOT NULL CHECK (role IN ('operator', 'operator_admin')),
    status                     TEXT        NOT NULL DEFAULT 'pending_activation' CHECK (status IN ('pending_activation', 'active', 'disabled')),
    password_hash              TEXT,
    password_changed_at        TIMESTAMPTZ,
    totp_secret                TEXT,
    totp_enrolled_at           TIMESTAMPTZ,
    totp_last_used_step        BIGINT,
    failed_login_attempts      INTEGER     NOT NULL DEFAULT 0 CHECK (failed_login_attempts >= 0),
    locked_until               TIMESTAMPTZ,
    auth_verified_at           TIMESTAMPTZ,
    activation_code_hash       TEXT,
    activation_code_expires_at TIMESTAMPTZ,
    bootstrap_origin           BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by                 UUID        REFERENCES platform_operators (operator_id),
    approved_by                UUID        REFERENCES platform_operators (operator_id),
    approved_at                TIMESTAMPTZ,
    disabled_at                TIMESTAMPTZ,
    disabled_by                UUID        REFERENCES platform_operators (operator_id),
    disabled_reason            TEXT        CHECK (disabled_reason IS NULL OR char_length(disabled_reason) <= 500),
    recovery_requested_by      UUID        REFERENCES platform_operators (operator_id),
    recovery_requested_at      TIMESTAMPTZ,
    CONSTRAINT platform_operators_email_unique UNIQUE (email),
    -- an operator created by the two-custodian bootstrap has no creator; every other operator has one
    CONSTRAINT platform_operators_creator_known CHECK (bootstrap_origin = (created_by IS NULL)),
    -- two-person rule: nobody approves themselves and the approver is not the proposer
    CONSTRAINT platform_operators_two_person CHECK (approved_by IS NULL OR (approved_by <> operator_id AND approved_by IS DISTINCT FROM created_by)),
    CONSTRAINT platform_operators_approval_complete CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
    CONSTRAINT platform_operators_active_has_password CHECK (status = 'pending_activation' OR password_hash IS NOT NULL OR status = 'disabled'),
    CONSTRAINT platform_operators_totp_complete CHECK ((totp_secret IS NULL) = (totp_enrolled_at IS NULL)),
    CONSTRAINT platform_operators_disabled_complete CHECK ((status = 'disabled') = (disabled_at IS NOT NULL AND disabled_by IS NOT NULL)),
    CONSTRAINT platform_operators_activation_complete CHECK ((activation_code_hash IS NULL) = (activation_code_expires_at IS NULL)),
    CONSTRAINT platform_operators_recovery_complete CHECK ((recovery_requested_by IS NULL) = (recovery_requested_at IS NULL))
);

CREATE TABLE platform_operator_backup_codes (
    code_id     UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    operator_id UUID        NOT NULL REFERENCES platform_operators (operator_id),
    code_hash   TEXT        NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    used_at     TIMESTAMPTZ
);
CREATE INDEX platform_operator_backup_codes_operator ON platform_operator_backup_codes (operator_id) WHERE used_at IS NULL;

CREATE TABLE platform_sessions (
    session_id           UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    operator_id          UUID        NOT NULL REFERENCES platform_operators (operator_id),
    token_hash           BYTEA       NOT NULL CHECK (octet_length(token_hash) = 32),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at           TIMESTAMPTZ NOT NULL,
    last_activity_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    idle_timeout_minutes INTEGER     NOT NULL DEFAULT 15 CHECK (idle_timeout_minutes BETWEEN 1 AND 60),
    terminated_at        TIMESTAMPTZ,
    terminated_by        UUID        REFERENCES platform_operators (operator_id),
    ip_address           INET,
    user_agent           TEXT,
    CONSTRAINT platform_sessions_token_hash_unique UNIQUE (token_hash),
    CONSTRAINT platform_sessions_termination_complete CHECK ((terminated_at IS NULL) = (terminated_by IS NULL)),
    CONSTRAINT platform_sessions_lifetime CHECK (expires_at > created_at AND expires_at <= created_at + INTERVAL '8 hours')
);
CREATE INDEX platform_sessions_live ON platform_sessions (operator_id) WHERE terminated_at IS NULL;

-- the binding: written only by the definer functions below, in the schema no application role can open (the twin of tenant_binding, 0022)
CREATE TABLE IF NOT EXISTS clinical_private.operator_binding (
    backend_pid INTEGER     NOT NULL,
    xact_id     TEXT        NOT NULL,
    operator_id UUID        NOT NULL,
    session_id  UUID        NOT NULL,
    bound_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (backend_pid, xact_id)
);
REVOKE ALL ON clinical_private.operator_binding FROM PUBLIC, clinical_app, clinical_retention, clinical_web, clinical_worker, clinical_auth, clinical_platform;

-- ── 3. organisations: profile, status, provenance (every new column has a default: existing INSERTs stay valid) ──────────────────────

ALTER TABLE organisations ADD COLUMN org_code TEXT NOT NULL DEFAULT ('org-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 12));
ALTER TABLE organisations ADD COLUMN status   TEXT NOT NULL DEFAULT 'active';
ALTER TABLE organisations ADD COLUMN address_line1            TEXT;
ALTER TABLE organisations ADD COLUMN address_line2            TEXT;
ALTER TABLE organisations ADD COLUMN city                     TEXT;
ALTER TABLE organisations ADD COLUMN region                   TEXT;
ALTER TABLE organisations ADD COLUMN postal_code              TEXT;
ALTER TABLE organisations ADD COLUMN country                  CHAR(2);
ALTER TABLE organisations ADD COLUMN phone                    TEXT;
ALTER TABLE organisations ADD COLUMN general_email            TEXT;
ALTER TABLE organisations ADD COLUMN authorised_contact_name  TEXT;
ALTER TABLE organisations ADD COLUMN authorised_contact_email TEXT;
ALTER TABLE organisations ADD COLUMN authorised_contact_phone TEXT;
ALTER TABLE organisations ADD COLUMN external_reference       TEXT;
ALTER TABLE organisations ADD COLUMN deployment_label         TEXT;
ALTER TABLE organisations ADD COLUMN deployment_notes         TEXT;
ALTER TABLE organisations ADD COLUMN registration_channel     TEXT NOT NULL DEFAULT 'legacy';
ALTER TABLE organisations ADD COLUMN created_by_operator      UUID REFERENCES platform_operators (operator_id);
ALTER TABLE organisations ADD COLUMN updated_at               TIMESTAMPTZ;
ALTER TABLE organisations ADD COLUMN updated_by_kind          TEXT;
ALTER TABLE organisations ADD COLUMN updated_by               UUID;
ALTER TABLE organisations ADD COLUMN status_changed_at        TIMESTAMPTZ;
ALTER TABLE organisations ADD COLUMN status_changed_by_operator UUID REFERENCES platform_operators (operator_id);
ALTER TABLE organisations ADD COLUMN status_reason            TEXT;
ALTER TABLE organisations ADD COLUMN reactivation_requested_by UUID REFERENCES platform_operators (operator_id);
ALTER TABLE organisations ADD COLUMN reactivation_requested_at TIMESTAMPTZ;
ALTER TABLE organisations ADD COLUMN reactivation_reason       TEXT;

-- existing rows: an organisation already disabled is 'suspended' (the one state `disabled` expressed), and its last-change time is its creation
UPDATE organisations SET status = 'suspended' WHERE disabled;
UPDATE organisations SET updated_at = created_at;
ALTER TABLE organisations ALTER COLUMN updated_at SET DEFAULT now();
ALTER TABLE organisations ALTER COLUMN updated_at SET NOT NULL;

ALTER TABLE organisations ADD CONSTRAINT organisations_org_code_format CHECK (char_length(org_code) BETWEEN 3 AND 64 AND org_code ~ '^[a-z0-9]+(-[a-z0-9]+)*$');
ALTER TABLE organisations ADD CONSTRAINT organisations_status_known CHECK (status IN ('pending', 'active', 'suspended'));
-- the authoritative `disabled` and the descriptive `status` can never disagree (the trigger below keeps them in step, whichever the writer changed)
ALTER TABLE organisations ADD CONSTRAINT organisations_status_matches_disabled CHECK (disabled = (status <> 'active'));
ALTER TABLE organisations ADD CONSTRAINT organisations_registration_channel_known CHECK (registration_channel IN ('legacy', 'provision_cli', 'platform_operator'));
ALTER TABLE organisations ADD CONSTRAINT organisations_platform_channel_has_operator CHECK (registration_channel <> 'platform_operator' OR created_by_operator IS NOT NULL);
ALTER TABLE organisations ADD CONSTRAINT organisations_updated_by_kind_known CHECK (updated_by_kind IS NULL OR updated_by_kind IN ('operator', 'administrator', 'provisioning', 'system'));
ALTER TABLE organisations ADD CONSTRAINT organisations_country_code CHECK (country IS NULL OR country ~ '^[A-Z]{2}$');
ALTER TABLE organisations ADD CONSTRAINT organisations_name_length CHECK (char_length(name) BETWEEN 1 AND 200);
ALTER TABLE organisations ADD CONSTRAINT organisations_profile_lengths CHECK (
    (address_line1 IS NULL OR char_length(address_line1) <= 200) AND (address_line2 IS NULL OR char_length(address_line2) <= 200)
    AND (city IS NULL OR char_length(city) <= 100) AND (region IS NULL OR char_length(region) <= 100)
    AND (postal_code IS NULL OR char_length(postal_code) <= 20) AND (phone IS NULL OR char_length(phone) <= 40)
    AND (general_email IS NULL OR char_length(general_email) <= 320) AND (authorised_contact_name IS NULL OR char_length(authorised_contact_name) <= 200)
    AND (authorised_contact_email IS NULL OR char_length(authorised_contact_email) <= 320) AND (authorised_contact_phone IS NULL OR char_length(authorised_contact_phone) <= 40)
    AND (external_reference IS NULL OR char_length(external_reference) <= 200) AND (deployment_label IS NULL OR char_length(deployment_label) <= 100)
    AND (deployment_notes IS NULL OR char_length(deployment_notes) <= 2000) AND (status_reason IS NULL OR char_length(status_reason) <= 500)
    AND (reactivation_reason IS NULL OR char_length(reactivation_reason) <= 500)
);
ALTER TABLE organisations ADD CONSTRAINT organisations_reactivation_complete CHECK ((reactivation_requested_by IS NULL) = (reactivation_requested_at IS NULL));

-- "organisation identifier": unique, case-insensitively (the format check already forces lower case). `org_id` stays the key.
CREATE UNIQUE INDEX organisations_org_code_unique ON organisations (lower(org_code));
-- duplicate prevention ONLY on the platform path (the test fixtures and the CLI legitimately create same-named organisations)
CREATE UNIQUE INDEX organisations_platform_name_unique ON organisations (lower(btrim(name))) WHERE registration_channel = 'platform_operator';

-- Trigger 1 of 3. Keeps `status` and `disabled` in step (whichever the writer changed; `status` wins when both changed), makes `org_code` immutable,
-- stamps `updated_at` and `status_changed_at`, and refuses the tenant roles the one transition only an operator may make (a suspended organisation
-- becoming active again). `current_user` is the invoking role; inside a definer function it is the function owner.
CREATE FUNCTION public.organisations_maintain() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'active' THEN
            NEW.disabled := TRUE;
        ELSIF NEW.disabled THEN
            NEW.status := 'suspended';
        END IF;
        IF NEW.status <> 'active' AND NEW.status_changed_at IS NULL THEN
            NEW.status_changed_at := pg_catalog.now();
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.org_code IS DISTINCT FROM OLD.org_code THEN
        RAISE EXCEPTION 'organisations.org_code is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        NEW.disabled := (NEW.status <> 'active');
    ELSIF NEW.disabled IS DISTINCT FROM OLD.disabled THEN
        IF NEW.disabled THEN
            NEW.status := CASE WHEN OLD.status = 'pending' THEN 'pending' ELSE 'suspended' END;
        ELSE
            NEW.status := 'active';
        END IF;
    END IF;
    IF (NEW.status IS DISTINCT FROM OLD.status OR NEW.disabled IS DISTINCT FROM OLD.disabled) AND NEW.status = 'active' AND OLD.status <> 'active'
       AND current_user IN ('clinical_web', 'clinical_worker', 'clinical_auth', 'clinical_app', 'clinical_retention') THEN
        RAISE EXCEPTION 'an organisation can be made active again only by the platform' USING ERRCODE = '42501';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        NEW.status_changed_at := pg_catalog.now();
    END IF;
    NEW.updated_at := pg_catalog.now();
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_organisations_maintain BEFORE INSERT OR UPDATE ON organisations
    FOR EACH ROW EXECUTE FUNCTION public.organisations_maintain();

-- Trigger 2 of 3. A session can only be created for an ACTIVE organisation (mint_session / mint_patient_session do not check it: the application does).
CREATE FUNCTION public.sessions_require_active_organisation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organisations o WHERE o.org_id = NEW.org_id AND o.status = 'active') THEN
        RAISE EXCEPTION 'no session can be created for an organisation that is not active' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_sessions_org_active         BEFORE INSERT ON sessions         FOR EACH ROW EXECUTE FUNCTION public.sessions_require_active_organisation();
CREATE TRIGGER trg_patient_sessions_org_active BEFORE INSERT ON patient_sessions FOR EACH ROW EXECUTE FUNCTION public.sessions_require_active_organisation();

-- Trigger 3 of 3. The database backstop for SelfRoleGrantError: an APPLICATION role cannot insert an Approver assignment whose assigner is the assignee.
-- (The owner, a DBA and the definer functions are not application roles; provisioning's Administrator self-assignment is another role value.)
CREATE FUNCTION public.role_assignments_no_self_approver() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF NEW.role = 'Approver' AND NEW.assigned_by = NEW.user_id
       AND current_user IN ('clinical_web', 'clinical_worker', 'clinical_auth', 'clinical_app', 'clinical_platform') THEN
        RAISE EXCEPTION 'an Approver assignment cannot be made by the person it is made for' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_role_assignments_no_self_approver BEFORE INSERT ON role_assignments
    FOR EACH ROW EXECUTE FUNCTION public.role_assignments_no_self_approver();

-- ── 4. staff invitations ──────────────────────────────────────────────────────────────────────────────────────────────────────────

CREATE TABLE staff_invitations (
    invitation_id      UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id             UUID        NOT NULL REFERENCES organisations (org_id),
    email              TEXT        NOT NULL CHECK (char_length(email) BETWEEN 3 AND 320 AND email = btrim(email) AND email ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'),
    email_key          TEXT        GENERATED ALWAYS AS (lower(email)) STORED,
    purpose            TEXT        NOT NULL CHECK (purpose IN ('initial_administrator', 'staff_member', 'password_reset')),
    target_user_id     UUID,
    proposed_roles     TEXT[]      NOT NULL DEFAULT '{}',
    approver_basis     TEXT        CHECK (approver_basis IS NULL OR char_length(btrim(approver_basis)) BETWEEN 1 AND 500),
    token_hash         BYTEA       NOT NULL CHECK (octet_length(token_hash) = 32),
    status             TEXT        NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'revoked', 'expired')),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_user     UUID,
    created_by_operator UUID       REFERENCES platform_operators (operator_id),
    expires_at         TIMESTAMPTZ NOT NULL,
    last_sent_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    resend_count       INTEGER     NOT NULL DEFAULT 0 CHECK (resend_count >= 0),
    accepted_at        TIMESTAMPTZ,
    accepted_user_id   UUID,
    revoked_at         TIMESTAMPTZ,
    revoked_by_user     UUID,
    revoked_by_operator UUID       REFERENCES platform_operators (operator_id),
    CONSTRAINT staff_invitations_token_hash_unique UNIQUE (token_hash),
    -- an invitation is created by exactly one actor: an operator (initial administrator) or a hospital Administrator (everything else)
    CONSTRAINT staff_invitations_one_creator CHECK ((created_by_user IS NULL) <> (created_by_operator IS NULL)),
    CONSTRAINT staff_invitations_creator_matches_purpose CHECK ((purpose = 'initial_administrator') = (created_by_operator IS NOT NULL)),
    CONSTRAINT staff_invitations_target_matches_purpose CHECK ((purpose = 'password_reset') = (target_user_id IS NOT NULL)),
    CONSTRAINT staff_invitations_roles_known CHECK (proposed_roles <@ ARRAY['Orderer', 'Lab technician', 'Interpreter', 'Approver', 'Administrator', 'Auditor', 'Legal and Privacy']::text[]),
    CONSTRAINT staff_invitations_roles_match_purpose CHECK (
        CASE purpose WHEN 'initial_administrator' THEN proposed_roles = ARRAY['Administrator']::text[]
                     WHEN 'password_reset' THEN cardinality(proposed_roles) = 0
                     ELSE TRUE END),
    CONSTRAINT staff_invitations_approver_needs_basis CHECK (NOT ('Approver' = ANY (proposed_roles)) OR approver_basis IS NOT NULL),
    CONSTRAINT staff_invitations_basis_only_for_approver CHECK (approver_basis IS NULL OR 'Approver' = ANY (proposed_roles)),
    -- at most 14 days from the last (re)send; at least one second
    CONSTRAINT staff_invitations_expiry_bounded CHECK (last_sent_at >= created_at AND expires_at > last_sent_at AND expires_at <= last_sent_at + INTERVAL '14 days'),
    CONSTRAINT staff_invitations_accepted_complete CHECK ((status = 'accepted') = (accepted_at IS NOT NULL AND accepted_user_id IS NOT NULL) AND (status = 'accepted' OR (accepted_at IS NULL AND accepted_user_id IS NULL))),
    CONSTRAINT staff_invitations_revoked_complete CHECK ((status = 'revoked') = (revoked_at IS NOT NULL) AND (status = 'revoked' OR (revoked_by_user IS NULL AND revoked_by_operator IS NULL))),
    CONSTRAINT staff_invitations_revoker_is_one CHECK (status <> 'revoked' OR ((revoked_by_user IS NULL) <> (revoked_by_operator IS NULL))),
    CONSTRAINT staff_invitations_creator_user_fk  FOREIGN KEY (org_id, created_by_user)  REFERENCES users (org_id, user_id),
    CONSTRAINT staff_invitations_target_user_fk   FOREIGN KEY (org_id, target_user_id)   REFERENCES users (org_id, user_id),
    CONSTRAINT staff_invitations_accepted_user_fk FOREIGN KEY (org_id, accepted_user_id) REFERENCES users (org_id, user_id),
    CONSTRAINT staff_invitations_revoker_user_fk  FOREIGN KEY (org_id, revoked_by_user)  REFERENCES users (org_id, user_id)
);
-- ONE ACTIVE INVITATION PER ORGANISATION AND E-MAIL ADDRESS (every purpose). An expired-but-unswept row still holds the slot until the next
-- invite / resend for that address marks it 'expired' (the definer functions do that first); expiry is also derived for every read.
CREATE UNIQUE INDEX staff_invitations_one_pending_per_email ON staff_invitations (org_id, email_key) WHERE status = 'pending';
CREATE INDEX staff_invitations_org ON staff_invitations (org_id, created_at);

-- ── 5. login resolution: the lookup index, and the uniqueness it relies on (REFUSES if case-only duplicates exist; changes nothing then) ──

DO $$
DECLARE n BIGINT;
BEGIN
    SELECT count(*) INTO n FROM (SELECT 1 FROM users WHERE NOT is_system_account GROUP BY org_id, lower(email) HAVING count(*) > 1) d;
    IF n > 0 THEN
        RAISE EXCEPTION '0024 refused: % organisation/e-mail group(s) hold two or more accounts whose e-mail differs only in letter case; resolve them (data owner) and rerun. Run python -m clinical.migration_preflight --details 24 for the identifiers.', n
            USING ERRCODE = '23505';
    END IF;
END
$$;
CREATE INDEX users_lower_email ON users (lower(email)) WHERE NOT is_system_account;
CREATE UNIQUE INDEX users_org_lower_email_unique ON users (org_id, lower(email)) WHERE NOT is_system_account;

-- ── 6. internal helpers: no application role executes them ──────────────────────────────────────────────────────────────────────

-- one operator per transaction, bound only from a live platform session (the twin of _tenant_bind)
CREATE FUNCTION public._operator_bind(p_operator UUID, p_session UUID) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_xid  TEXT := pg_catalog.pg_current_xact_id()::text;
    v_prev UUID;
BEGIN
    SELECT b.operator_id INTO v_prev FROM clinical_private.operator_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = v_xid;
    IF v_prev IS NOT NULL AND v_prev <> p_operator THEN
        RAISE EXCEPTION 'this transaction is already bound to another operator' USING ERRCODE = '42501';
    END IF;
    IF v_prev IS NULL THEN
        -- IN-BAND CLEAN-UP: a backend runs one transaction at a time, so any OTHER row of this backend is from a finished transaction
        DELETE FROM clinical_private.operator_binding b WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id <> v_xid;
        INSERT INTO clinical_private.operator_binding (backend_pid, xact_id, operator_id, session_id)
        VALUES (pg_catalog.pg_backend_pid(), v_xid, p_operator, p_session);
    END IF;
END;
$$;

-- the bound, ACTIVE operator, or 42501. The ONLY source of an operator's identity inside every platform function.
CREATE FUNCTION public._platform_operator() RETURNS TABLE (operator_id UUID, role TEXT)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
DECLARE v_op UUID; v_role TEXT; v_status TEXT;
BEGIN
    SELECT b.operator_id INTO v_op FROM clinical_private.operator_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = pg_catalog.pg_current_xact_id()::text;
    IF v_op IS NULL THEN
        RAISE EXCEPTION 'this transaction is not bound to a platform operator' USING ERRCODE = '42501';
    END IF;
    SELECT o.role, o.status INTO v_role, v_status FROM public.platform_operators o WHERE o.operator_id = v_op;
    IF NOT FOUND OR v_status <> 'active' THEN
        RAISE EXCEPTION 'the bound platform operator is not active' USING ERRCODE = '42501';
    END IF;
    RETURN QUERY SELECT v_op, v_role;
END;
$$;

CREATE FUNCTION public._platform_operator_admin() RETURNS TABLE (operator_id UUID, role TEXT)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
DECLARE a RECORD;
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF a.role <> 'operator_admin' THEN
        RAISE EXCEPTION 'this act needs an operator_admin' USING ERRCODE = '42501';
    END IF;
    RETURN QUERY SELECT a.operator_id, a.role;
END;
$$;

-- THE ONE WAY a platform function writes an audit row. The details object may not carry a key that names a secret (a defence in depth: no function
-- passes one), so a later edit that puts a token, hash, code or password into an audit row fails here instead of reaching an append-only table.
CREATE FUNCTION public._platform_audit(
    p_org UUID, p_actor UUID, p_actor_role TEXT, p_action TEXT, p_resource_type TEXT, p_resource_id TEXT, p_outcome TEXT, p_details JSONB, p_ip INET
) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_details JSONB := COALESCE(p_details, '{}'::jsonb);
BEGIN
    IF pg_catalog.jsonb_path_exists(v_details, '$.** ? (@.type() == "object").keyvalue() ? (@.key like_regex "(passw|secret|token|hash|backup|totp|enrol|activation|credential)" flag "i")', '{}'::jsonb, TRUE) THEN
        RAISE EXCEPTION 'an audit detail may not carry a key that names a secret' USING ERRCODE = '22023';
    END IF;
    INSERT INTO public.audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details, ip_address)
    VALUES (p_org, p_actor, pg_catalog.now(), p_actor_role, p_action, p_resource_type, p_resource_id, p_outcome, v_details, p_ip);
END;
$$;

-- an invitation whose time has passed stops holding the "one active invitation per address" slot
CREATE FUNCTION public._invitation_expire_stale(p_org UUID, p_email_key TEXT) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n INTEGER;
BEGIN
    UPDATE public.staff_invitations i SET status = 'expired'
     WHERE i.org_id = p_org AND i.email_key = p_email_key AND i.status = 'pending' AND i.expires_at <= pg_catalog.now();
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

-- applies a profile patch (only the keys present; JSON null clears) to ONE organisation inside the caller's transaction and returns the audit-ready
-- change set. The caller supplies the allow-list of keys; anything else is refused. Authorised-contact fields are personal data: their NAMES are
-- recorded as changed, never their values.
CREATE FUNCTION public._organisation_apply_patch(p_org UUID, p_patch JSONB, p_allowed TEXT[], p_kind TEXT, p_actor UUID, p_expected TIMESTAMPTZ)
RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_old public.organisations%ROWTYPE;
    v_new public.organisations%ROWTYPE;
    v_key TEXT;
    v_changes JSONB := '{}'::jsonb;
    v_o JSONB; v_n JSONB;
    v_changed BOOLEAN := FALSE;
BEGIN
    IF p_patch IS NULL OR pg_catalog.jsonb_typeof(p_patch) <> 'object' THEN
        RAISE EXCEPTION 'field_patch_invalid: the patch must be a JSON object' USING ERRCODE = '22023';
    END IF;
    FOR v_key IN SELECT k FROM pg_catalog.jsonb_object_keys(p_patch) k LOOP
        IF NOT (v_key = ANY (p_allowed)) THEN
            RAISE EXCEPTION 'field_not_editable: %', v_key USING ERRCODE = '22023';
        END IF;
        IF pg_catalog.jsonb_typeof(p_patch -> v_key) NOT IN ('string', 'null') THEN
            RAISE EXCEPTION 'field_patch_invalid: % must be a string or null', v_key USING ERRCODE = '22023';
        END IF;
    END LOOP;
    -- WP1b: the two columns whose limit is a TYPE, not a CHECK, would raise 22001 (value too long) or 23502 (null name) instead of the CHECK refusal every
    -- other field-length violation gives (23514, the constraint named): `country` is char(2) and `name` is NOT NULL. Refused HERE, as 23514 naming the
    -- very constraint that already refuses a lower-case country (`organisations_country_code`) and a name outside 1..200 (`organisations_name_length`).
    IF pg_catalog.char_length(NULLIF(pg_catalog.btrim(p_patch ->> 'country'), '')) > 2 THEN
        RAISE EXCEPTION 'new row for relation "organisations" violates check constraint "organisations_country_code"'
            USING ERRCODE = '23514', CONSTRAINT = 'organisations_country_code', TABLE = 'organisations', SCHEMA = 'public';
    END IF;
    IF pg_catalog.jsonb_exists(p_patch, 'name') AND NULLIF(pg_catalog.btrim(p_patch ->> 'name'), '') IS NULL THEN
        RAISE EXCEPTION 'new row for relation "organisations" violates check constraint "organisations_name_length"'
            USING ERRCODE = '23514', CONSTRAINT = 'organisations_name_length', TABLE = 'organisations', SCHEMA = 'public';
    END IF;
    SELECT * INTO v_old FROM public.organisations o WHERE o.org_id = p_org FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such organisation' USING ERRCODE = 'P0002';
    END IF;
    IF p_expected IS NOT NULL AND v_old.updated_at IS DISTINCT FROM p_expected THEN
        RAISE EXCEPTION 'stale_organisation: the organisation changed since it was read' USING ERRCODE = '40001';
    END IF;
    -- a patch that changes nothing writes nothing (no `updated_at` movement, no `updated_by`, no audit row for the caller to write)
    FOR v_key IN SELECT k FROM pg_catalog.jsonb_object_keys(p_patch) k LOOP
        IF (pg_catalog.to_jsonb(v_old) ->> v_key) IS DISTINCT FROM NULLIF(pg_catalog.btrim(p_patch ->> v_key), '') THEN
            v_changed := TRUE;
        END IF;
    END LOOP;
    IF NOT v_changed THEN
        RETURN pg_catalog.jsonb_build_object('changes', '{}'::jsonb, 'updated_at', v_old.updated_at);
    END IF;
    UPDATE public.organisations o SET
        name                     = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'name') THEN pg_catalog.btrim(p_patch ->> 'name') ELSE o.name END,
        address_line1            = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'address_line1') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'address_line1'), '') ELSE o.address_line1 END,
        address_line2            = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'address_line2') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'address_line2'), '') ELSE o.address_line2 END,
        city                     = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'city') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'city'), '') ELSE o.city END,
        region                   = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'region') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'region'), '') ELSE o.region END,
        postal_code              = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'postal_code') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'postal_code'), '') ELSE o.postal_code END,
        country                  = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'country') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'country'), '') ELSE o.country END,
        phone                    = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'phone') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'phone'), '') ELSE o.phone END,
        general_email            = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'general_email') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'general_email'), '') ELSE o.general_email END,
        authorised_contact_name  = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'authorised_contact_name') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'authorised_contact_name'), '') ELSE o.authorised_contact_name END,
        authorised_contact_email = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'authorised_contact_email') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'authorised_contact_email'), '') ELSE o.authorised_contact_email END,
        authorised_contact_phone = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'authorised_contact_phone') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'authorised_contact_phone'), '') ELSE o.authorised_contact_phone END,
        external_reference       = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'external_reference') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'external_reference'), '') ELSE o.external_reference END,
        deployment_label         = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'deployment_label') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'deployment_label'), '') ELSE o.deployment_label END,
        deployment_notes         = CASE WHEN pg_catalog.jsonb_exists(p_patch, 'deployment_notes') THEN NULLIF(pg_catalog.btrim(p_patch ->> 'deployment_notes'), '') ELSE o.deployment_notes END,
        updated_by_kind          = p_kind,
        updated_by               = p_actor
     WHERE o.org_id = p_org
    RETURNING * INTO v_new;
    FOR v_key IN SELECT k FROM pg_catalog.jsonb_object_keys(p_patch) k LOOP
        v_o := pg_catalog.to_jsonb(v_old) -> v_key;
        v_n := pg_catalog.to_jsonb(v_new) -> v_key;
        IF v_o IS DISTINCT FROM v_n THEN
            IF v_key LIKE 'authorised\_contact\_%' THEN
                v_changes := v_changes || pg_catalog.jsonb_build_object(v_key, pg_catalog.jsonb_build_object('changed', TRUE));
            ELSE
                v_changes := v_changes || pg_catalog.jsonb_build_object(v_key, pg_catalog.jsonb_build_object('old', v_o, 'new', v_n));
            END IF;
        END IF;
    END LOOP;
    RETURN pg_catalog.jsonb_build_object('changes', v_changes, 'updated_at', v_new.updated_at);
END;
$$;

-- maintenance only (a DBA runs it, like purge_tenant_binding): a binding whose backend is gone, or older than a day
CREATE FUNCTION public.purge_operator_binding() RETURNS BIGINT
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n BIGINT;
BEGIN
    DELETE FROM clinical_private.operator_binding b
     WHERE b.bound_at < pg_catalog.clock_timestamp() - INTERVAL '1 day'
        OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_stat_activity a WHERE a.pid = b.backend_pid);
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

-- ── 7. PLATFORM FUNCTIONS (EXECUTE: clinical_platform only) ───────────────────────────────────────────────────────────────────────
-- Error vocabulary (SQLSTATE: meaning): 42501 not bound / not allowed; 28000 no live session or no valid token; 22023 invalid argument (the message
-- starts with a stable token such as field_not_editable:); 23505 duplicate (constraint named in the diagnostics); P0002 no such row; 55000 wrong state;
-- 40001 stale organisation.

-- WP1b: the predicate of the platform's READ policies (organisations, audit_log, staff_invitations): TRUE only inside a transaction that is bound to an
-- operator who is STILL active (the same two facts `_platform_operator()` demands before any platform mutation), FALSE otherwise. It never raises: an
-- unbound read is zero rows, not an error, exactly like the tenant policies' `bound_tenant()` for an unbound request role. It reads the binding by
-- (backend pid, transaction id), so a binding left by an earlier transaction of the same connection never counts; it returns a boolean and discloses
-- nothing. EXECUTE: clinical_platform only (a policy expression runs with the privileges of the invoking role).
CREATE FUNCTION public.platform_operator_is_bound() RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM clinical_private.operator_binding b JOIN public.platform_operators o ON o.operator_id = b.operator_id
         WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = pg_catalog.pg_current_xact_id()::text AND o.status = 'active'
    )
$$;

-- live-session bind: the ONLY way a transaction acquires an operator identity. Takes the SHA-256 of the cookie token (the raw token never reaches the server)
CREATE FUNCTION public.platform_bind_session(p_hash BYTEA) RETURNS TABLE (operator_id UUID, role TEXT, session_id UUID)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
DECLARE r RECORD;
BEGIN
    IF p_hash IS NULL OR pg_catalog.octet_length(p_hash) <> 32 THEN
        RAISE EXCEPTION 'platform_bind_session: no live session' USING ERRCODE = '28000';
    END IF;
    SELECT s.operator_id AS op, s.session_id AS sid, o.role AS rl INTO r
      FROM public.platform_sessions s JOIN public.platform_operators o ON o.operator_id = s.operator_id
     WHERE s.token_hash = p_hash AND s.terminated_at IS NULL AND s.expires_at > pg_catalog.now()
       AND s.last_activity_at + pg_catalog.make_interval(mins => s.idle_timeout_minutes) > pg_catalog.now()
       AND o.status = 'active';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'platform_bind_session: no live session' USING ERRCODE = '28000';
    END IF;
    PERFORM public._operator_bind(r.op, r.sid);
    RETURN QUERY SELECT r.op, r.rl, r.sid;
END;
$$;

CREATE FUNCTION public.platform_session_touch(p_hash BYTEA) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE n INTEGER;
BEGIN
    UPDATE public.platform_sessions s SET last_activity_at = pg_catalog.now()
     WHERE s.token_hash = p_hash AND s.terminated_at IS NULL AND s.expires_at > pg_catalog.now()
       AND s.last_activity_at + pg_catalog.make_interval(mins => s.idle_timeout_minutes) > pg_catalog.now();
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n > 0;
END;
$$;

CREATE FUNCTION public.platform_session_end(p_hash BYTEA) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_op UUID; v_sid UUID;
BEGIN
    UPDATE public.platform_sessions s SET terminated_at = pg_catalog.now(), terminated_by = s.operator_id
     WHERE s.token_hash = p_hash AND s.terminated_at IS NULL
    RETURNING s.operator_id, s.session_id INTO v_op, v_sid;
    IF v_op IS NULL THEN
        RETURN FALSE;
    END IF;
    PERFORM public._platform_audit(NULL, v_op, 'PlatformOperator', 'platform_session_ended', 'platform_session', v_sid::text, 'success',
                                   '{"actor_kind": "platform_operator"}'::jsonb, NULL);
    RETURN TRUE;
END;
$$;

-- minting: needs a fresh SINGLE-USE `auth_verified_at` mark (60 s) the platform wrote after it verified password and second factor
CREATE FUNCTION public.platform_mint_session(
    p_operator UUID, p_token_hash BYTEA, p_lifetime INTERVAL, p_idle_minutes INTEGER, p_ip INET, p_user_agent TEXT
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_id UUID; o RECORD;
BEGIN
    IF p_token_hash IS NULL OR pg_catalog.octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION 'platform_mint_session: token_hash must be a 32-byte SHA-256' USING ERRCODE = '22023';
    END IF;
    IF p_lifetime IS NULL OR p_lifetime <= INTERVAL '0' OR p_lifetime > INTERVAL '8 hours' THEN
        RAISE EXCEPTION 'platform_mint_session: lifetime must be positive and at most 8 hours' USING ERRCODE = '22023';
    END IF;
    IF p_idle_minutes IS NULL OR p_idle_minutes < 1 OR p_idle_minutes > 60 THEN
        RAISE EXCEPTION 'platform_mint_session: idle timeout out of range' USING ERRCODE = '22023';
    END IF;
    SELECT x.status, x.locked_until, x.auth_verified_at, x.totp_enrolled_at INTO o
      FROM public.platform_operators x WHERE x.operator_id = p_operator FOR NO KEY UPDATE;
    IF NOT FOUND OR o.status <> 'active' THEN
        RAISE EXCEPTION 'platform_mint_session: no such active operator' USING ERRCODE = '28000';
    END IF;
    IF o.totp_enrolled_at IS NULL THEN
        RAISE EXCEPTION 'platform_mint_session: an operator without a second factor has no session' USING ERRCODE = '28000';
    END IF;
    IF o.locked_until IS NOT NULL AND o.locked_until > pg_catalog.now() THEN
        RAISE EXCEPTION 'platform_mint_session: the account is locked' USING ERRCODE = '28000';
    END IF;
    IF o.auth_verified_at IS NULL OR o.auth_verified_at < pg_catalog.now() - INTERVAL '60 seconds' OR o.auth_verified_at > pg_catalog.now() + INTERVAL '5 seconds' THEN
        RAISE EXCEPTION 'platform_mint_session: no fresh authentication of this operator' USING ERRCODE = '28000';
    END IF;
    IF (SELECT pg_catalog.count(*) FROM public.platform_sessions s WHERE s.operator_id = p_operator AND s.terminated_at IS NULL AND s.expires_at > pg_catalog.now()) >= 20 THEN
        RAISE EXCEPTION 'platform_mint_session: too many live sessions for this operator' USING ERRCODE = '54000';
    END IF;
    IF (SELECT pg_catalog.count(*) FROM public.platform_sessions s WHERE s.created_at > pg_catalog.now() - INTERVAL '1 minute') >= 120 THEN
        RAISE EXCEPTION 'platform_mint_session: session minting rate limit' USING ERRCODE = '54000';
    END IF;
    UPDATE public.platform_operators x SET auth_verified_at = NULL, failed_login_attempts = 0, locked_until = NULL WHERE x.operator_id = p_operator;
    INSERT INTO public.platform_sessions (operator_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, ip_address, user_agent, token_hash)
    VALUES (p_operator, pg_catalog.now(), pg_catalog.now() + p_lifetime, pg_catalog.now(), p_idle_minutes, p_ip, p_user_agent, p_token_hash)
    RETURNING session_id INTO v_id;
    PERFORM public._platform_audit(NULL, p_operator, 'PlatformOperator', 'platform_session_minted', 'platform_session', v_id::text, 'success',
                                   '{"actor_kind": "platform_operator", "source": "platform_mint_session"}'::jsonb, p_ip);
    RETURN v_id;
END;
$$;

-- a failed operator login (the operator is not yet bound): audit only; the caller keeps the counters itself. A fixed vocabulary of reasons.
CREATE FUNCTION public.platform_audit_login_failure(p_operator UUID, p_reason TEXT, p_ip INET) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    IF p_reason IS NULL OR p_reason NOT IN ('invalid_credentials', 'locked', 'operator_disabled', 'operator_not_active', 'second_factor_enrolment_required',
                                            'invalid_second_factor', 'activation_failed', 'password_policy_refused') THEN
        RAISE EXCEPTION 'platform_audit_login_failure: unknown reason' USING ERRCODE = '22023';
    END IF;
    PERFORM public._platform_audit(NULL, NULL, 'PlatformOperator', 'platform_login_failed', 'platform_operator', p_operator::text, 'denied',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'reason', p_reason), p_ip);
END;
$$;

-- TWO-CUSTODIAN BOOTSTRAP: the first two operator_admins. No operator exists yet, so the actor is not a database principal: the audit row carries the
-- operating context (who ran it, from where) as bounded text. Closes for good once two bootstrap-origin operators exist.
CREATE FUNCTION public.platform_bootstrap_create_operator(
    p_email TEXT, p_display_name TEXT, p_activation_hash TEXT, p_activation_expires TIMESTAMPTZ, p_operating_context TEXT
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE v_id UUID; v_email TEXT := pg_catalog.lower(pg_catalog.btrim(p_email)); v_ctx TEXT := pg_catalog.btrim(p_operating_context);
BEGIN
    IF v_email IS NULL OR v_email !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' OR pg_catalog.char_length(v_email) > 320 THEN
        RAISE EXCEPTION 'invalid_email' USING ERRCODE = '22023';
    END IF;
    IF p_display_name IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_display_name)) NOT BETWEEN 1 AND 200 THEN
        RAISE EXCEPTION 'invalid_display_name' USING ERRCODE = '22023';
    END IF;
    IF v_ctx IS NULL OR pg_catalog.char_length(v_ctx) NOT BETWEEN 1 AND 500 THEN
        RAISE EXCEPTION 'invalid_operating_context: the operating context is required (1 to 500 characters)' USING ERRCODE = '22023';
    END IF;
    IF p_activation_hash IS NULL OR pg_catalog.char_length(p_activation_hash) NOT BETWEEN 20 AND 200
       OR p_activation_expires IS NULL OR p_activation_expires <= pg_catalog.now() OR p_activation_expires > pg_catalog.now() + INTERVAL '72 hours' THEN
        RAISE EXCEPTION 'invalid_activation_code: a hash and an expiry within 72 hours are required' USING ERRCODE = '22023';
    END IF;
    LOCK TABLE public.platform_operators IN SHARE ROW EXCLUSIVE MODE;
    IF (SELECT pg_catalog.count(*) FROM public.platform_operators o WHERE o.bootstrap_origin) >= 2 THEN
        RAISE EXCEPTION 'bootstrap_closed: the two bootstrap operators already exist' USING ERRCODE = '42501';
    END IF;
    INSERT INTO public.platform_operators (email, display_name, role, status, activation_code_hash, activation_code_expires_at, bootstrap_origin)
    VALUES (v_email, pg_catalog.btrim(p_display_name), 'operator_admin', 'pending_activation', p_activation_hash, p_activation_expires, TRUE)
    RETURNING operator_id INTO v_id;
    PERFORM public._platform_audit(NULL, NULL, 'PlatformBootstrap', 'platform_operator_bootstrapped', 'platform_operator', v_id::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'bootstrap_custodian', 'role', 'operator_admin', 'email', v_email, 'operating_context', v_ctx), NULL);
    RETURN v_id;
END;
$$;

-- an operator sets their own password and second factor with the activation code (the platform verified the code and wrote the fresh mark first).
-- Also completes a second-factor recovery (an ACTIVE operator whose factor was cleared by recovery approval). The code is consumed.
CREATE FUNCTION public.platform_operator_activate(
    p_operator UUID, p_password_hash TEXT, p_totp_secret TEXT, p_totp_step BIGINT, p_backup_hashes TEXT[], p_ip INET
) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE o RECORD;
BEGIN
    IF p_password_hash IS NULL OR p_totp_secret IS NULL OR p_backup_hashes IS NULL OR pg_catalog.cardinality(p_backup_hashes) < 1 THEN
        RAISE EXCEPTION 'platform_operator_activate: password hash, second factor and backup codes are required' USING ERRCODE = '22023';
    END IF;
    SELECT x.status, x.bootstrap_origin, x.approved_by, x.activation_code_hash, x.activation_code_expires_at, x.auth_verified_at, x.totp_enrolled_at INTO o
      FROM public.platform_operators x WHERE x.operator_id = p_operator FOR NO KEY UPDATE;
    IF NOT FOUND OR o.activation_code_hash IS NULL OR o.activation_code_expires_at <= pg_catalog.now()
       OR NOT ((o.status = 'pending_activation' AND (o.bootstrap_origin OR o.approved_by IS NOT NULL)) OR (o.status = 'active' AND o.totp_enrolled_at IS NULL)) THEN
        RAISE EXCEPTION 'platform_operator_activate: no valid activation for this operator' USING ERRCODE = '28000';
    END IF;
    IF o.auth_verified_at IS NULL OR o.auth_verified_at < pg_catalog.now() - INTERVAL '60 seconds' OR o.auth_verified_at > pg_catalog.now() + INTERVAL '5 seconds' THEN
        RAISE EXCEPTION 'platform_operator_activate: the activation code was not just verified' USING ERRCODE = '28000';
    END IF;
    UPDATE public.platform_operators x SET
        status = 'active', password_hash = p_password_hash, password_changed_at = pg_catalog.now(), totp_secret = p_totp_secret,
        totp_enrolled_at = pg_catalog.now(), totp_last_used_step = p_totp_step, failed_login_attempts = 0, locked_until = NULL,
        auth_verified_at = NULL, activation_code_hash = NULL, activation_code_expires_at = NULL, updated_at = pg_catalog.now()
     WHERE x.operator_id = p_operator;
    UPDATE public.platform_operator_backup_codes c SET used_at = pg_catalog.now() WHERE c.operator_id = p_operator AND c.used_at IS NULL;
    INSERT INTO public.platform_operator_backup_codes (operator_id, code_hash) SELECT p_operator, h FROM pg_catalog.unnest(p_backup_hashes) AS h;
    PERFORM public._platform_audit(NULL, p_operator, 'PlatformOperator', 'platform_operator_activated', 'platform_operator', p_operator::text, 'success',
                                   '{"actor_kind": "platform_operator"}'::jsonb, p_ip);
END;
$$;

-- the bound operator changes their own password (the platform verified the old one); their OTHER sessions end
CREATE FUNCTION public.platform_operator_change_password(p_password_hash TEXT, p_keep_session UUID) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; n INTEGER;
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF p_password_hash IS NULL OR pg_catalog.char_length(p_password_hash) < 20 THEN
        RAISE EXCEPTION 'platform_operator_change_password: a password hash is required' USING ERRCODE = '22023';
    END IF;
    UPDATE public.platform_operators x SET password_hash = p_password_hash, password_changed_at = pg_catalog.now(), updated_at = pg_catalog.now()
     WHERE x.operator_id = a.operator_id;
    UPDATE public.platform_sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.operator_id
     WHERE s.operator_id = a.operator_id AND s.terminated_at IS NULL AND s.session_id IS DISTINCT FROM p_keep_session;
    GET DIAGNOSTICS n = ROW_COUNT;
    PERFORM public._platform_audit(NULL, a.operator_id, 'PlatformOperator', 'platform_password_changed', 'platform_operator', a.operator_id::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'sessions_terminated', n), NULL);
    RETURN n;
END;
$$;

-- two-person operator management: an operator_admin PROPOSES, a DIFFERENT operator_admin APPROVES; only then can the operator activate
CREATE FUNCTION public.platform_operator_propose(
    p_email TEXT, p_display_name TEXT, p_role TEXT, p_activation_hash TEXT, p_activation_expires TIMESTAMPTZ
) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; v_id UUID; v_email TEXT := pg_catalog.lower(pg_catalog.btrim(p_email));
BEGIN
    SELECT * INTO a FROM public._platform_operator_admin();
    IF v_email IS NULL OR v_email !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' OR pg_catalog.char_length(v_email) > 320 THEN
        RAISE EXCEPTION 'invalid_email' USING ERRCODE = '22023';
    END IF;
    IF p_display_name IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_display_name)) NOT BETWEEN 1 AND 200 THEN
        RAISE EXCEPTION 'invalid_display_name' USING ERRCODE = '22023';
    END IF;
    IF p_role IS NULL OR p_role NOT IN ('operator', 'operator_admin') THEN
        RAISE EXCEPTION 'invalid_role' USING ERRCODE = '22023';
    END IF;
    IF p_activation_hash IS NULL OR pg_catalog.char_length(p_activation_hash) NOT BETWEEN 20 AND 200
       OR p_activation_expires IS NULL OR p_activation_expires <= pg_catalog.now() OR p_activation_expires > pg_catalog.now() + INTERVAL '72 hours' THEN
        RAISE EXCEPTION 'invalid_activation_code: a hash and an expiry within 72 hours are required' USING ERRCODE = '22023';
    END IF;
    INSERT INTO public.platform_operators (email, display_name, role, status, activation_code_hash, activation_code_expires_at, created_by)
    VALUES (v_email, pg_catalog.btrim(p_display_name), p_role, 'pending_activation', p_activation_hash, p_activation_expires, a.operator_id)
    RETURNING operator_id INTO v_id;
    PERFORM public._platform_audit(NULL, a.operator_id, 'PlatformOperator', 'platform_operator_proposed', 'platform_operator', v_id::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'role', p_role, 'email', v_email), NULL);
    RETURN v_id;
END;
$$;

CREATE FUNCTION public.platform_operator_approve(p_operator UUID) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; o RECORD;
BEGIN
    SELECT * INTO a FROM public._platform_operator_admin();
    SELECT x.status, x.created_by, x.approved_by INTO o FROM public.platform_operators x WHERE x.operator_id = p_operator FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such operator' USING ERRCODE = 'P0002';
    END IF;
    IF o.status <> 'pending_activation' OR o.approved_by IS NOT NULL OR o.created_by IS NULL THEN
        RAISE EXCEPTION 'operator_not_awaiting_approval' USING ERRCODE = '55000';
    END IF;
    IF a.operator_id = p_operator OR a.operator_id = o.created_by THEN
        RAISE EXCEPTION 'two_person_rule: the approver must be another operator_admin than the proposer, and not the operator' USING ERRCODE = '42501';
    END IF;
    UPDATE public.platform_operators x SET approved_by = a.operator_id, approved_at = pg_catalog.now(), updated_at = pg_catalog.now() WHERE x.operator_id = p_operator;
    PERFORM public._platform_audit(NULL, a.operator_id, 'PlatformOperator', 'platform_operator_approved', 'platform_operator', p_operator::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'proposed_by', o.created_by), NULL);
    RETURN TRUE;
END;
$$;

-- a fresh activation code for an approved operator whose first one expired
CREATE FUNCTION public.platform_operator_issue_activation(p_operator UUID, p_activation_hash TEXT, p_activation_expires TIMESTAMPTZ) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; o RECORD;
BEGIN
    SELECT * INTO a FROM public._platform_operator_admin();
    IF p_activation_hash IS NULL OR pg_catalog.char_length(p_activation_hash) NOT BETWEEN 20 AND 200
       OR p_activation_expires IS NULL OR p_activation_expires <= pg_catalog.now() OR p_activation_expires > pg_catalog.now() + INTERVAL '72 hours' THEN
        RAISE EXCEPTION 'invalid_activation_code: a hash and an expiry within 72 hours are required' USING ERRCODE = '22023';
    END IF;
    SELECT x.status, x.bootstrap_origin, x.approved_by INTO o FROM public.platform_operators x WHERE x.operator_id = p_operator FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such operator' USING ERRCODE = 'P0002';
    END IF;
    IF o.status <> 'pending_activation' OR NOT (o.bootstrap_origin OR o.approved_by IS NOT NULL) THEN
        RAISE EXCEPTION 'operator_not_awaiting_activation' USING ERRCODE = '55000';
    END IF;
    UPDATE public.platform_operators x SET activation_code_hash = p_activation_hash, activation_code_expires_at = p_activation_expires, updated_at = pg_catalog.now()
     WHERE x.operator_id = p_operator;
    PERFORM public._platform_audit(NULL, a.operator_id, 'PlatformOperator', 'platform_operator_activation_reissued', 'platform_operator', p_operator::text, 'success',
                                   '{"actor_kind": "platform_operator"}'::jsonb, NULL);
    RETURN TRUE;
END;
$$;

CREATE FUNCTION public.platform_operator_set_disabled(p_operator UUID, p_disabled BOOLEAN, p_reason TEXT) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; o RECORD; n INTEGER := 0; v_reason TEXT := pg_catalog.btrim(p_reason);
BEGIN
    SELECT * INTO a FROM public._platform_operator_admin();
    IF p_disabled IS NULL OR v_reason IS NULL OR pg_catalog.char_length(v_reason) NOT BETWEEN 1 AND 500 THEN
        RAISE EXCEPTION 'invalid_reason: a reason of 1 to 500 characters is required' USING ERRCODE = '22023';
    END IF;
    IF a.operator_id = p_operator THEN
        RAISE EXCEPTION 'an operator cannot disable or enable themselves' USING ERRCODE = '42501';
    END IF;
    SELECT x.status INTO o FROM public.platform_operators x WHERE x.operator_id = p_operator FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such operator' USING ERRCODE = 'P0002';
    END IF;
    IF p_disabled THEN
        IF o.status = 'disabled' THEN
            RAISE EXCEPTION 'operator_already_disabled' USING ERRCODE = '55000';
        END IF;
        -- no "last operator_admin" guard is needed: the caller is an ACTIVE operator_admin other than the target (checked above), so one always remains
        UPDATE public.platform_operators x SET status = 'disabled', disabled_at = pg_catalog.now(), disabled_by = a.operator_id, disabled_reason = v_reason,
               updated_at = pg_catalog.now() WHERE x.operator_id = p_operator;
        UPDATE public.platform_sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.operator_id WHERE s.operator_id = p_operator AND s.terminated_at IS NULL;
        GET DIAGNOSTICS n = ROW_COUNT;
    ELSE
        IF o.status <> 'disabled' THEN
            RAISE EXCEPTION 'operator_not_disabled' USING ERRCODE = '55000';
        END IF;
        UPDATE public.platform_operators x SET status = CASE WHEN x.password_hash IS NULL THEN 'pending_activation' ELSE 'active' END,
               disabled_at = NULL, disabled_by = NULL, disabled_reason = NULL, failed_login_attempts = 0, locked_until = NULL, updated_at = pg_catalog.now()
         WHERE x.operator_id = p_operator;
    END IF;
    PERFORM public._platform_audit(NULL, a.operator_id, 'PlatformOperator',
                                   CASE WHEN p_disabled THEN 'platform_operator_disabled' ELSE 'platform_operator_enabled' END,
                                   'platform_operator', p_operator::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'reason', v_reason, 'sessions_terminated', n), NULL);
    RETURN n;
END;
$$;

-- operator second-factor recovery, D-09: two DISTINCT operator_admins, each attesting how the person's identity was verified
CREATE FUNCTION public.platform_operator_recovery_request(p_operator UUID, p_method TEXT, p_reference TEXT, p_verified_by TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; o RECORD;
BEGIN
    SELECT * INTO a FROM public._platform_operator_admin();
    IF p_method IS NULL OR p_method NOT IN ('in_person_id_check', 'video_id_check', 'hospital_hr_confirmation')
       OR p_reference IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_reference)) NOT BETWEEN 1 AND 200
       OR p_verified_by IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_verified_by)) NOT BETWEEN 1 AND 120 THEN
        RAISE EXCEPTION 'invalid_identity_verification: a method in the fixed vocabulary, a reference and a verifier are required' USING ERRCODE = '22023';
    END IF;
    IF a.operator_id = p_operator THEN
        RAISE EXCEPTION 'two_person_rule: custodians cannot recover their own factor' USING ERRCODE = '42501';
    END IF;
    SELECT x.status INTO o FROM public.platform_operators x WHERE x.operator_id = p_operator FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such operator' USING ERRCODE = 'P0002';
    END IF;
    IF o.status <> 'active' THEN
        RAISE EXCEPTION 'operator_not_active' USING ERRCODE = '55000';
    END IF;
    UPDATE public.platform_operators x SET recovery_requested_by = a.operator_id, recovery_requested_at = pg_catalog.now(), updated_at = pg_catalog.now()
     WHERE x.operator_id = p_operator;
    PERFORM public._platform_audit(NULL, a.operator_id, 'PlatformOperator', 'platform_mfa_recovery_requested', 'platform_operator', p_operator::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'method', p_method, 'reference', pg_catalog.btrim(p_reference),
                                                                 'verified_by', pg_catalog.btrim(p_verified_by)), NULL);
    RETURN TRUE;
END;
$$;

CREATE FUNCTION public.platform_operator_recovery_approve(
    p_operator UUID, p_method TEXT, p_reference TEXT, p_verified_by TEXT, p_activation_hash TEXT, p_activation_expires TIMESTAMPTZ
) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; o RECORD; n INTEGER;
BEGIN
    SELECT * INTO a FROM public._platform_operator_admin();
    IF p_method IS NULL OR p_method NOT IN ('in_person_id_check', 'video_id_check', 'hospital_hr_confirmation')
       OR p_reference IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_reference)) NOT BETWEEN 1 AND 200
       OR p_verified_by IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_verified_by)) NOT BETWEEN 1 AND 120 THEN
        RAISE EXCEPTION 'invalid_identity_verification: a method in the fixed vocabulary, a reference and a verifier are required' USING ERRCODE = '22023';
    END IF;
    IF p_activation_hash IS NULL OR pg_catalog.char_length(p_activation_hash) NOT BETWEEN 20 AND 200
       OR p_activation_expires IS NULL OR p_activation_expires <= pg_catalog.now() OR p_activation_expires > pg_catalog.now() + INTERVAL '72 hours' THEN
        RAISE EXCEPTION 'invalid_activation_code: a hash and an expiry within 72 hours are required' USING ERRCODE = '22023';
    END IF;
    SELECT x.status, x.recovery_requested_by, x.recovery_requested_at INTO o FROM public.platform_operators x WHERE x.operator_id = p_operator FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such operator' USING ERRCODE = 'P0002';
    END IF;
    IF o.status <> 'active' OR o.recovery_requested_by IS NULL OR o.recovery_requested_at < pg_catalog.now() - INTERVAL '24 hours' THEN
        RAISE EXCEPTION 'no_open_recovery_request' USING ERRCODE = '55000';
    END IF;
    IF a.operator_id = p_operator OR a.operator_id = o.recovery_requested_by THEN
        RAISE EXCEPTION 'two_person_rule: the approver must be another operator_admin than the requester, and not the operator' USING ERRCODE = '42501';
    END IF;
    UPDATE public.platform_operators x SET totp_secret = NULL, totp_enrolled_at = NULL, totp_last_used_step = NULL, activation_code_hash = p_activation_hash,
           activation_code_expires_at = p_activation_expires, recovery_requested_by = NULL, recovery_requested_at = NULL, auth_verified_at = NULL,
           updated_at = pg_catalog.now()
     WHERE x.operator_id = p_operator;
    UPDATE public.platform_operator_backup_codes c SET used_at = pg_catalog.now() WHERE c.operator_id = p_operator AND c.used_at IS NULL;
    UPDATE public.platform_sessions s SET terminated_at = pg_catalog.now(), terminated_by = a.operator_id WHERE s.operator_id = p_operator AND s.terminated_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    PERFORM public._platform_audit(NULL, a.operator_id, 'PlatformOperator', 'platform_mfa_recovery_approved', 'platform_operator', p_operator::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'method', p_method, 'reference', pg_catalog.btrim(p_reference),
                                                                 'verified_by', pg_catalog.btrim(p_verified_by), 'requested_by', o.recovery_requested_by,
                                                                 'sessions_terminated', n), NULL);
    RETURN n;
END;
$$;

-- REGISTER A HOSPITAL: status 'pending' (disabled) until its first administrator activates. Duplicate name / code: 23505 on the unique indexes
-- organisations_platform_name_unique / organisations_org_code_unique. Returns the new org_id.
CREATE FUNCTION public.platform_register_organisation(p_name TEXT, p_org_code TEXT, p_profile JSONB) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    a RECORD; v_id UUID := pg_catalog.gen_random_uuid(); v_name TEXT := pg_catalog.btrim(p_name); v_code TEXT := pg_catalog.lower(pg_catalog.btrim(p_org_code));
    v_profile JSONB := COALESCE(p_profile, '{}'::jsonb); v_key TEXT;
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF v_name IS NULL OR pg_catalog.char_length(v_name) NOT BETWEEN 2 AND 200 THEN
        RAISE EXCEPTION 'invalid_name: the organisation name must be 2 to 200 characters' USING ERRCODE = '22023';
    END IF;
    IF pg_catalog.jsonb_typeof(v_profile) <> 'object' THEN
        RAISE EXCEPTION 'field_patch_invalid: the profile must be a JSON object' USING ERRCODE = '22023';
    END IF;
    FOR v_key IN SELECT k FROM pg_catalog.jsonb_object_keys(v_profile) k LOOP
        IF NOT (v_key = ANY (ARRAY['address_line1', 'address_line2', 'city', 'region', 'postal_code', 'country', 'phone', 'general_email', 'authorised_contact_name',
                                   'authorised_contact_email', 'authorised_contact_phone', 'external_reference', 'deployment_label', 'deployment_notes'])) THEN
            RAISE EXCEPTION 'field_not_editable: %', v_key USING ERRCODE = '22023';
        END IF;
        IF pg_catalog.jsonb_typeof(v_profile -> v_key) NOT IN ('string', 'null') THEN
            RAISE EXCEPTION 'field_patch_invalid: % must be a string or null', v_key USING ERRCODE = '22023';
        END IF;
    END LOOP;
    -- WP1b: `country` is char(2): a longer value is refused as the CHECK refusal every other profile-field violation gives, not as 22001 (see _organisation_apply_patch)
    IF pg_catalog.char_length(NULLIF(pg_catalog.btrim(v_profile ->> 'country'), '')) > 2 THEN
        RAISE EXCEPTION 'new row for relation "organisations" violates check constraint "organisations_country_code"'
            USING ERRCODE = '23514', CONSTRAINT = 'organisations_country_code', TABLE = 'organisations', SCHEMA = 'public';
    END IF;
    INSERT INTO public.organisations (org_id, name, created_at, org_code, status, registration_channel, created_by_operator, updated_by_kind, updated_by,
                                      address_line1, address_line2, city, region, postal_code, country, phone, general_email,
                                      authorised_contact_name, authorised_contact_email, authorised_contact_phone, external_reference, deployment_label, deployment_notes)
    VALUES (v_id, v_name, pg_catalog.now(), COALESCE(NULLIF(v_code, ''), 'org-' || pg_catalog.substr(pg_catalog.replace(v_id::text, '-', ''), 1, 12)), 'pending',
            'platform_operator', a.operator_id, 'operator', a.operator_id,
            NULLIF(pg_catalog.btrim(v_profile ->> 'address_line1'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'address_line2'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'city'), ''),
            NULLIF(pg_catalog.btrim(v_profile ->> 'region'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'postal_code'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'country'), ''),
            NULLIF(pg_catalog.btrim(v_profile ->> 'phone'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'general_email'), ''),
            NULLIF(pg_catalog.btrim(v_profile ->> 'authorised_contact_name'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'authorised_contact_email'), ''),
            NULLIF(pg_catalog.btrim(v_profile ->> 'authorised_contact_phone'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'external_reference'), ''),
            NULLIF(pg_catalog.btrim(v_profile ->> 'deployment_label'), ''), NULLIF(pg_catalog.btrim(v_profile ->> 'deployment_notes'), ''));
    PERFORM public._platform_audit(v_id, a.operator_id, 'PlatformOperator', 'organisation_registered', 'organisation', v_id::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'name', v_name,
                                                                 'org_code', (SELECT o.org_code FROM public.organisations o WHERE o.org_id = v_id),
                                                                 'channel', 'platform_operator', 'status', 'pending'), NULL);
    RETURN v_id;
END;
$$;

-- operator-editable fields (name, profile, authorised contact, deployment metadata), optimistic concurrency on updated_at. Returns the new updated_at.
CREATE FUNCTION public.platform_update_organisation(p_org UUID, p_patch JSONB, p_expected_updated_at TIMESTAMPTZ) RETURNS TIMESTAMPTZ
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; r JSONB;
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF p_expected_updated_at IS NULL THEN
        RAISE EXCEPTION 'stale_organisation: expected_updated_at is required' USING ERRCODE = '22023';
    END IF;
    r := public._organisation_apply_patch(p_org, p_patch,
        ARRAY['name', 'address_line1', 'address_line2', 'city', 'region', 'postal_code', 'country', 'phone', 'general_email', 'authorised_contact_name',
              'authorised_contact_email', 'authorised_contact_phone', 'external_reference', 'deployment_label', 'deployment_notes'],
        'operator', a.operator_id, p_expected_updated_at);
    IF r -> 'changes' <> '{}'::jsonb THEN
        PERFORM public._platform_audit(p_org, a.operator_id, 'PlatformOperator', 'organisation_profile_updated', 'organisation', p_org::text, 'success',
                                       pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'updated_by_kind', 'operator', 'changes', r -> 'changes'), NULL);
    END IF;
    RETURN (r ->> 'updated_at')::timestamptz;
END;
$$;

-- D4 (recommended default): SUSPENSION is one operator; REACTIVATION needs a request by one operator and the act of a DIFFERENT one within 72 hours
CREATE FUNCTION public.platform_organisation_request_reactivation(p_org UUID, p_reason TEXT) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; v_status TEXT; v_reason TEXT := pg_catalog.btrim(p_reason);
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF v_reason IS NULL OR pg_catalog.char_length(v_reason) NOT BETWEEN 1 AND 500 THEN
        RAISE EXCEPTION 'invalid_reason: a reason of 1 to 500 characters is required' USING ERRCODE = '22023';
    END IF;
    SELECT o.status INTO v_status FROM public.organisations o WHERE o.org_id = p_org FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such organisation' USING ERRCODE = 'P0002';
    END IF;
    IF v_status <> 'suspended' THEN
        RAISE EXCEPTION 'organisation_not_suspended' USING ERRCODE = '55000';
    END IF;
    UPDATE public.organisations o SET reactivation_requested_by = a.operator_id, reactivation_requested_at = pg_catalog.now(), reactivation_reason = v_reason
     WHERE o.org_id = p_org;
    PERFORM public._platform_audit(p_org, a.operator_id, 'PlatformOperator', 'organisation_reactivation_requested', 'organisation', p_org::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'reason', v_reason), NULL);
    RETURN TRUE;
END;
$$;

-- suspend ('suspended': every live staff and patient session of the organisation ends in the same transaction) or reactivate ('active': needs the request
-- above by a different operator; the organisation returns to 'active' if it has an active Administrator, else to 'pending'). Returns sessions terminated.
CREATE FUNCTION public.platform_set_organisation_status(p_org UUID, p_status TEXT, p_reason TEXT) RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    a RECORD; o public.organisations%ROWTYPE; n INTEGER := 0; m INTEGER := 0; v_reason TEXT := pg_catalog.btrim(p_reason); v_target TEXT;
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF p_status IS NULL OR p_status NOT IN ('active', 'suspended') THEN
        RAISE EXCEPTION 'invalid_status: only suspended and active can be set here' USING ERRCODE = '22023';
    END IF;
    IF v_reason IS NULL OR pg_catalog.char_length(v_reason) NOT BETWEEN 1 AND 500 THEN
        RAISE EXCEPTION 'invalid_reason: a reason of 1 to 500 characters is required' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO o FROM public.organisations x WHERE x.org_id = p_org FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such organisation' USING ERRCODE = 'P0002';
    END IF;
    IF p_status = 'suspended' THEN
        IF o.status = 'suspended' THEN
            RAISE EXCEPTION 'organisation_status_unchanged' USING ERRCODE = '55000';
        END IF;
        UPDATE public.organisations x SET status = 'suspended', status_reason = v_reason, status_changed_by_operator = a.operator_id,
               updated_by_kind = 'operator', updated_by = a.operator_id
         WHERE x.org_id = p_org;
        UPDATE public.sessions s SET terminated_at = pg_catalog.now(), terminated_by = s.user_id WHERE s.org_id = p_org AND s.terminated_at IS NULL;
        GET DIAGNOSTICS n = ROW_COUNT;
        UPDATE public.patient_sessions s SET terminated_at = pg_catalog.now(), terminated_by = s.patient_login_id WHERE s.org_id = p_org AND s.terminated_at IS NULL;
        GET DIAGNOSTICS m = ROW_COUNT;
        PERFORM public._platform_audit(p_org, a.operator_id, 'PlatformOperator', 'organisation_suspended', 'organisation', p_org::text, 'success',
                                       pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'reason', v_reason, 'previous_status', o.status,
                                                                     'sessions_terminated', n + m), NULL);
        RETURN n + m;
    END IF;
    IF o.status <> 'suspended' THEN
        RAISE EXCEPTION 'organisation_not_suspended: a pending organisation is activated by its first administrator' USING ERRCODE = '55000';
    END IF;
    IF o.reactivation_requested_by IS NULL OR o.reactivation_requested_at < pg_catalog.now() - INTERVAL '72 hours' THEN
        RAISE EXCEPTION 'reactivation_needs_request: a request by another operator, made within 72 hours, is required' USING ERRCODE = '42501';
    END IF;
    IF o.reactivation_requested_by = a.operator_id THEN
        RAISE EXCEPTION 'two_person_rule: the operator who requested the reactivation cannot perform it' USING ERRCODE = '42501';
    END IF;
    v_target := CASE WHEN EXISTS (SELECT 1 FROM public.role_assignments r JOIN public.users u ON u.user_id = r.user_id AND u.org_id = r.org_id
                                   WHERE r.org_id = p_org AND r.role = 'Administrator' AND r.revoked_at IS NULL AND NOT u.disabled) THEN 'active' ELSE 'pending' END;
    UPDATE public.organisations x SET status = v_target, status_reason = v_reason, status_changed_by_operator = a.operator_id,
           reactivation_requested_by = NULL, reactivation_requested_at = NULL, reactivation_reason = NULL, updated_by_kind = 'operator', updated_by = a.operator_id
     WHERE x.org_id = p_org;
    PERFORM public._platform_audit(p_org, a.operator_id, 'PlatformOperator', 'organisation_reactivated', 'organisation', p_org::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'reason', v_reason, 'new_status', v_target,
                                                                 'requested_by', o.reactivation_requested_by), NULL);
    RETURN 0;
END;
$$;

-- the initial-administrator invitation. The organisation must not be suspended and must have no active Administrator; the address must not already be a user
-- of it and must hold no pending invitation. Returns ONLY the invitation id (no user data). The caller generated the token and sends its SHA-256.
CREATE FUNCTION public.platform_invite_initial_administrator(p_org UUID, p_email TEXT, p_token_hash BYTEA, p_expires_at TIMESTAMPTZ) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; v_status TEXT; v_id UUID; v_email TEXT := pg_catalog.btrim(p_email);
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF p_token_hash IS NULL OR pg_catalog.octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION 'invalid_token_hash: a 32-byte SHA-256 is required' USING ERRCODE = '22023';
    END IF;
    IF p_expires_at IS NULL OR p_expires_at <= pg_catalog.now() OR p_expires_at > pg_catalog.now() + INTERVAL '14 days' THEN
        RAISE EXCEPTION 'invalid_expiry: the invitation must expire within 14 days' USING ERRCODE = '22023';
    END IF;
    IF v_email IS NULL OR v_email !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' OR pg_catalog.char_length(v_email) > 320 THEN
        RAISE EXCEPTION 'invalid_email' USING ERRCODE = '22023';
    END IF;
    SELECT o.status INTO v_status FROM public.organisations o WHERE o.org_id = p_org FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such organisation' USING ERRCODE = 'P0002';
    END IF;
    IF v_status = 'suspended' THEN
        RAISE EXCEPTION 'organisation_suspended' USING ERRCODE = '55000';
    END IF;
    IF EXISTS (SELECT 1 FROM public.role_assignments r JOIN public.users u ON u.user_id = r.user_id AND u.org_id = r.org_id
                WHERE r.org_id = p_org AND r.role = 'Administrator' AND r.revoked_at IS NULL AND NOT u.disabled) THEN
        RAISE EXCEPTION 'organisation_has_administrator' USING ERRCODE = '55000';
    END IF;
    IF EXISTS (SELECT 1 FROM public.users u WHERE u.org_id = p_org AND pg_catalog.lower(u.email) = pg_catalog.lower(v_email)) THEN
        RAISE EXCEPTION 'user_email_in_use' USING ERRCODE = '23505';
    END IF;
    PERFORM public._invitation_expire_stale(p_org, pg_catalog.lower(v_email));
    IF EXISTS (SELECT 1 FROM public.staff_invitations i WHERE i.org_id = p_org AND i.email_key = pg_catalog.lower(v_email) AND i.status = 'pending') THEN
        RAISE EXCEPTION 'invitation_already_pending' USING ERRCODE = '23505';
    END IF;
    INSERT INTO public.staff_invitations (org_id, email, purpose, proposed_roles, token_hash, created_by_operator, expires_at)
    VALUES (p_org, v_email, 'initial_administrator', ARRAY['Administrator']::text[], p_token_hash, a.operator_id, p_expires_at)
    RETURNING invitation_id INTO v_id;
    PERFORM public._platform_audit(p_org, a.operator_id, 'PlatformOperator', 'initial_administrator_invited', 'staff_invitation', v_id::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'invitation_id', v_id, 'purpose', 'initial_administrator',
                                                                 'email', v_email, 'roles', pg_catalog.jsonb_build_array('Administrator'), 'expires_at', p_expires_at), NULL);
    RETURN v_id;
END;
$$;

CREATE FUNCTION public.platform_revoke_invitation(p_invitation UUID) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; i RECORD;
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    SELECT x.org_id, x.status, x.purpose INTO i FROM public.staff_invitations x WHERE x.invitation_id = p_invitation AND x.purpose = 'initial_administrator' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such invitation' USING ERRCODE = 'P0002';
    END IF;
    IF i.status <> 'pending' THEN
        RETURN FALSE;
    END IF;
    UPDATE public.staff_invitations x SET status = 'revoked', revoked_at = pg_catalog.now(), revoked_by_operator = a.operator_id WHERE x.invitation_id = p_invitation;
    PERFORM public._platform_audit(i.org_id, a.operator_id, 'PlatformOperator', 'invitation_revoked', 'staff_invitation', p_invitation::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'invitation_id', p_invitation, 'purpose', 'initial_administrator'), NULL);
    RETURN TRUE;
END;
$$;

-- resend = ROTATE: the new hash replaces the old (the old token dies), a new expiry, the resend counter; also revives an expired (unaccepted) invitation
CREATE FUNCTION public.platform_rotate_invitation(p_invitation UUID, p_new_hash BYTEA, p_expires_at TIMESTAMPTZ) RETURNS TIMESTAMPTZ
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; i RECORD; v_org_status TEXT;
BEGIN
    SELECT * INTO a FROM public._platform_operator();
    IF p_new_hash IS NULL OR pg_catalog.octet_length(p_new_hash) <> 32 THEN
        RAISE EXCEPTION 'invalid_token_hash: a 32-byte SHA-256 is required' USING ERRCODE = '22023';
    END IF;
    IF p_expires_at IS NULL OR p_expires_at <= pg_catalog.now() OR p_expires_at > pg_catalog.now() + INTERVAL '14 days' THEN
        RAISE EXCEPTION 'invalid_expiry: the invitation must expire within 14 days' USING ERRCODE = '22023';
    END IF;
    SELECT x.org_id, x.status, x.email_key INTO i FROM public.staff_invitations x WHERE x.invitation_id = p_invitation AND x.purpose = 'initial_administrator' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such invitation' USING ERRCODE = 'P0002';
    END IF;
    IF i.status NOT IN ('pending', 'expired') THEN
        RAISE EXCEPTION 'invitation_not_open' USING ERRCODE = '55000';
    END IF;
    SELECT o.status INTO v_org_status FROM public.organisations o WHERE o.org_id = i.org_id;
    IF v_org_status = 'suspended' THEN
        RAISE EXCEPTION 'organisation_suspended' USING ERRCODE = '55000';
    END IF;
    IF i.status = 'expired' AND EXISTS (SELECT 1 FROM public.staff_invitations y WHERE y.org_id = i.org_id AND y.email_key = i.email_key AND y.status = 'pending') THEN
        RAISE EXCEPTION 'invitation_already_pending' USING ERRCODE = '23505';
    END IF;
    UPDATE public.staff_invitations x SET token_hash = p_new_hash, status = 'pending', last_sent_at = pg_catalog.now(), expires_at = p_expires_at, resend_count = x.resend_count + 1
     WHERE x.invitation_id = p_invitation;
    PERFORM public._platform_audit(i.org_id, a.operator_id, 'PlatformOperator', 'invitation_resent', 'staff_invitation', p_invitation::text, 'success',
                                   pg_catalog.jsonb_build_object('actor_kind', 'platform_operator', 'invitation_id', p_invitation, 'purpose', 'initial_administrator',
                                                                 'expires_at', p_expires_at), NULL);
    RETURN p_expires_at;
END;
$$;

-- ── 8. TENANT FUNCTIONS (EXECUTE: clinical_web). Gate: the bound principal is a staff Administrator of the bound organisation (_tenant_admin, 0023) ──

-- invite a member of staff. Returns the invitation id. ttl NULL = 72 hours; at most 14 days. The address must not be a user and must hold no pending invitation.
CREATE FUNCTION public.tenant_invitation_create(p_email TEXT, p_token_hash BYTEA, p_roles TEXT[], p_basis TEXT, p_ttl INTERVAL) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    a RECORD; v_email TEXT := pg_catalog.btrim(p_email); v_roles TEXT[] := COALESCE(p_roles, '{}'::text[]); v_ttl INTERVAL := COALESCE(p_ttl, INTERVAL '72 hours');
    v_basis TEXT := NULLIF(pg_catalog.btrim(p_basis), ''); v_id UUID; v_status TEXT;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    IF p_token_hash IS NULL OR pg_catalog.octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION 'invalid_token_hash: a 32-byte SHA-256 is required' USING ERRCODE = '22023';
    END IF;
    IF v_ttl <= INTERVAL '0' OR v_ttl > INTERVAL '14 days' THEN
        RAISE EXCEPTION 'invalid_expiry: the invitation must expire within 14 days' USING ERRCODE = '22023';
    END IF;
    IF v_email IS NULL OR v_email !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' OR pg_catalog.char_length(v_email) > 320 THEN
        RAISE EXCEPTION 'invalid_email' USING ERRCODE = '22023';
    END IF;
    IF NOT (v_roles <@ ARRAY['Orderer', 'Lab technician', 'Interpreter', 'Approver', 'Administrator', 'Auditor', 'Legal and Privacy']::text[]) THEN
        RAISE EXCEPTION 'invalid_role: a role is not assignable to a person' USING ERRCODE = '22023';
    END IF;
    IF 'Approver' = ANY (v_roles) AND v_basis IS NULL THEN
        RAISE EXCEPTION 'approver_basis_required' USING ERRCODE = '22023';
    END IF;
    IF NOT ('Approver' = ANY (v_roles)) AND v_basis IS NOT NULL THEN
        RAISE EXCEPTION 'approver_basis_not_applicable' USING ERRCODE = '22023';
    END IF;
    SELECT o.status INTO v_status FROM public.organisations o WHERE o.org_id = a.org_id;
    IF v_status IS DISTINCT FROM 'active' THEN
        RAISE EXCEPTION 'organisation_not_active' USING ERRCODE = '55000';
    END IF;
    IF EXISTS (SELECT 1 FROM public.users u WHERE u.org_id = a.org_id AND pg_catalog.lower(u.email) = pg_catalog.lower(v_email)) THEN
        RAISE EXCEPTION 'user_email_in_use' USING ERRCODE = '23505';
    END IF;
    PERFORM public._invitation_expire_stale(a.org_id, pg_catalog.lower(v_email));
    IF EXISTS (SELECT 1 FROM public.staff_invitations i WHERE i.org_id = a.org_id AND i.email_key = pg_catalog.lower(v_email) AND i.status = 'pending') THEN
        RAISE EXCEPTION 'invitation_already_pending' USING ERRCODE = '23505';
    END IF;
    INSERT INTO public.staff_invitations (org_id, email, purpose, proposed_roles, approver_basis, token_hash, created_by_user, expires_at)
    VALUES (a.org_id, v_email, 'staff_member', v_roles, v_basis, p_token_hash, a.actor_id, pg_catalog.now() + v_ttl)
    RETURNING invitation_id INTO v_id;
    PERFORM public._platform_audit(a.org_id, a.actor_id, 'Administrator', 'staff_invited', 'staff_invitation', v_id::text, 'success',
                                   pg_catalog.jsonb_build_object('invitation_id', v_id, 'purpose', 'staff_member', 'email', v_email, 'roles', pg_catalog.to_jsonb(v_roles),
                                                                 'expires_at', pg_catalog.now() + v_ttl), NULL);
    RETURN v_id;
END;
$$;

CREATE FUNCTION public.tenant_invitation_revoke(p_invitation UUID) RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; i RECORD;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    SELECT x.status, x.purpose INTO i FROM public.staff_invitations x
     WHERE x.invitation_id = p_invitation AND x.org_id = a.org_id AND x.purpose <> 'initial_administrator' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such invitation' USING ERRCODE = 'P0002';
    END IF;
    IF i.status <> 'pending' THEN
        RETURN FALSE;
    END IF;
    UPDATE public.staff_invitations x SET status = 'revoked', revoked_at = pg_catalog.now(), revoked_by_user = a.actor_id WHERE x.invitation_id = p_invitation;
    PERFORM public._platform_audit(a.org_id, a.actor_id, 'Administrator', 'invitation_revoked', 'staff_invitation', p_invitation::text, 'success',
                                   pg_catalog.jsonb_build_object('invitation_id', p_invitation, 'purpose', i.purpose), NULL);
    RETURN TRUE;
END;
$$;

CREATE FUNCTION public.tenant_invitation_rotate(p_invitation UUID, p_new_hash BYTEA, p_ttl INTERVAL) RETURNS TIMESTAMPTZ
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; i RECORD; v_ttl INTERVAL := COALESCE(p_ttl, INTERVAL '72 hours'); v_expires TIMESTAMPTZ; v_status TEXT;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    IF p_new_hash IS NULL OR pg_catalog.octet_length(p_new_hash) <> 32 THEN
        RAISE EXCEPTION 'invalid_token_hash: a 32-byte SHA-256 is required' USING ERRCODE = '22023';
    END IF;
    IF v_ttl <= INTERVAL '0' OR v_ttl > INTERVAL '14 days' THEN
        RAISE EXCEPTION 'invalid_expiry: the invitation must expire within 14 days' USING ERRCODE = '22023';
    END IF;
    SELECT x.status, x.purpose, x.email_key INTO i FROM public.staff_invitations x
     WHERE x.invitation_id = p_invitation AND x.org_id = a.org_id AND x.purpose <> 'initial_administrator' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such invitation' USING ERRCODE = 'P0002';
    END IF;
    IF i.status NOT IN ('pending', 'expired') THEN
        RAISE EXCEPTION 'invitation_not_open' USING ERRCODE = '55000';
    END IF;
    SELECT o.status INTO v_status FROM public.organisations o WHERE o.org_id = a.org_id;
    IF v_status IS DISTINCT FROM 'active' THEN
        RAISE EXCEPTION 'organisation_not_active' USING ERRCODE = '55000';
    END IF;
    IF i.status = 'expired' AND EXISTS (SELECT 1 FROM public.staff_invitations y WHERE y.org_id = a.org_id AND y.email_key = i.email_key AND y.status = 'pending') THEN
        RAISE EXCEPTION 'invitation_already_pending' USING ERRCODE = '23505';
    END IF;
    v_expires := pg_catalog.now() + v_ttl;
    UPDATE public.staff_invitations x SET token_hash = p_new_hash, status = 'pending', last_sent_at = pg_catalog.now(), expires_at = v_expires, resend_count = x.resend_count + 1
     WHERE x.invitation_id = p_invitation;
    PERFORM public._platform_audit(a.org_id, a.actor_id, 'Administrator', 'invitation_resent', 'staff_invitation', p_invitation::text, 'success',
                                   pg_catalog.jsonb_build_object('invitation_id', p_invitation, 'purpose', i.purpose, 'expires_at', v_expires), NULL);
    RETURN v_expires;
END;
$$;

-- password-reset initiation WITHOUT the Administrator knowing the new password: an invitation for an existing user (not a system account, not the caller)
CREATE FUNCTION public.tenant_password_reset_invite(p_user UUID, p_token_hash BYTEA, p_ttl INTERVAL) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; u RECORD; v_ttl INTERVAL := COALESCE(p_ttl, INTERVAL '72 hours'); v_id UUID; v_status TEXT;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    IF p_token_hash IS NULL OR pg_catalog.octet_length(p_token_hash) <> 32 THEN
        RAISE EXCEPTION 'invalid_token_hash: a 32-byte SHA-256 is required' USING ERRCODE = '22023';
    END IF;
    IF v_ttl <= INTERVAL '0' OR v_ttl > INTERVAL '14 days' THEN
        RAISE EXCEPTION 'invalid_expiry: the invitation must expire within 14 days' USING ERRCODE = '22023';
    END IF;
    SELECT x.email, x.disabled, x.is_system_account INTO u FROM public.users x WHERE x.user_id = p_user AND x.org_id = a.org_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such user' USING ERRCODE = 'P0002';
    END IF;
    IF u.is_system_account OR u.disabled OR p_user = a.actor_id THEN
        RAISE EXCEPTION 'user_not_resettable' USING ERRCODE = '55000';
    END IF;
    SELECT o.status INTO v_status FROM public.organisations o WHERE o.org_id = a.org_id;
    IF v_status IS DISTINCT FROM 'active' THEN
        RAISE EXCEPTION 'organisation_not_active' USING ERRCODE = '55000';
    END IF;
    PERFORM public._invitation_expire_stale(a.org_id, pg_catalog.lower(u.email));
    IF EXISTS (SELECT 1 FROM public.staff_invitations i WHERE i.org_id = a.org_id AND i.email_key = pg_catalog.lower(u.email) AND i.status = 'pending') THEN
        RAISE EXCEPTION 'invitation_already_pending' USING ERRCODE = '23505';
    END IF;
    INSERT INTO public.staff_invitations (org_id, email, purpose, target_user_id, token_hash, created_by_user, expires_at)
    VALUES (a.org_id, u.email, 'password_reset', p_user, p_token_hash, a.actor_id, pg_catalog.now() + v_ttl)
    RETURNING invitation_id INTO v_id;
    PERFORM public._platform_audit(a.org_id, a.actor_id, 'Administrator', 'password_reset_invited', 'staff_invitation', v_id::text, 'success',
                                   pg_catalog.jsonb_build_object('invitation_id', v_id, 'purpose', 'password_reset', 'target_user_id', p_user,
                                                                 'expires_at', pg_catalog.now() + v_ttl), NULL);
    RETURN v_id;
END;
$$;

-- the Administrator edits their OWN organisation's profile: an allow-list of columns IN SQL (address, phone, general e-mail, external reference). Anything
-- else (name, org_code, status, authorised contact, deployment metadata, org_id) is refused. Returns {"changes": {...}, "updated_at": ...}.
CREATE FUNCTION public.tenant_organisation_update_profile(p_patch JSONB) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE a RECORD; r JSONB; v_status TEXT;
BEGIN
    SELECT * INTO a FROM public._tenant_admin();
    SELECT o.status INTO v_status FROM public.organisations o WHERE o.org_id = a.org_id;
    IF v_status IS DISTINCT FROM 'active' THEN
        RAISE EXCEPTION 'organisation_not_active' USING ERRCODE = '55000';
    END IF;
    r := public._organisation_apply_patch(a.org_id, p_patch,
        ARRAY['address_line1', 'address_line2', 'city', 'region', 'postal_code', 'country', 'phone', 'general_email', 'external_reference'],
        'administrator', a.actor_id, NULL);
    IF r -> 'changes' <> '{}'::jsonb THEN
        PERFORM public._platform_audit(a.org_id, a.actor_id, 'Administrator', 'organisation_profile_updated', 'organisation', a.org_id::text, 'success',
                                       pg_catalog.jsonb_build_object('updated_by_kind', 'administrator', 'changes', r -> 'changes'), NULL);
    END IF;
    RETURN r;
END;
$$;

-- ── 9. AUTHENTICATOR FUNCTIONS (EXECUTE: clinical_auth). Not tenant-bound: the invitation token IS the credential ──────────────────────

-- read-only: one PENDING, UNEXPIRED invitation of an organisation that is not suspended, by the SHA-256 of its token; zero rows otherwise (one answer for
-- unknown, used, revoked, expired and suspended: no reason is disclosed)
CREATE FUNCTION public.auth_invitation_lookup(p_hash BYTEA)
RETURNS TABLE (invitation_id UUID, org_id UUID, org_name TEXT, email TEXT, purpose TEXT, proposed_roles TEXT[], expires_at TIMESTAMPTZ, target_user_id UUID)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
BEGIN
    IF p_hash IS NULL OR pg_catalog.octet_length(p_hash) <> 32 THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT i.invitation_id, i.org_id, o.name, i.email, i.purpose, i.proposed_roles, i.expires_at, i.target_user_id
      FROM public.staff_invitations i JOIN public.organisations o ON o.org_id = i.org_id
     WHERE i.token_hash = p_hash AND i.status = 'pending' AND i.expires_at > pg_catalog.now() AND o.status IN ('pending', 'active');
END;
$$;

-- ACTIVATE (initial_administrator or staff_member). ONE transaction, SINGLE USE: the user is created with the password hash and enrolled second factor the
-- invitee chose (the caller verified the first authenticator code and passes its step), the roles come from THE INVITATION ROW (never from the caller), the
-- invitation is consumed, an initial administrator's organisation goes pending -> active, and the audit rows are written. Every refusal is the same
-- SQLSTATE 28000 and message. Returns the new user and organisation; the caller then opens a session through the existing verification-mark + mint_session path.
CREATE FUNCTION public.auth_invitation_activate(
    p_hash BYTEA, p_password_hash TEXT, p_totp_secret TEXT, p_totp_step BIGINT, p_backup_hashes TEXT[], p_full_name TEXT, p_ip INET
) RETURNS TABLE (user_id UUID, org_id UUID)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    i RECORD; v_org_status TEXT; v_user UUID := pg_catalog.gen_random_uuid(); v_role TEXT; v_assigner UUID; v_name TEXT := NULLIF(pg_catalog.btrim(p_full_name), '');
BEGIN
    IF p_hash IS NULL OR pg_catalog.octet_length(p_hash) <> 32 THEN
        RAISE EXCEPTION 'auth_invitation_activate: invalid or expired invitation' USING ERRCODE = '28000';
    END IF;
    IF p_password_hash IS NULL OR p_totp_secret IS NULL OR p_backup_hashes IS NULL OR pg_catalog.cardinality(p_backup_hashes) < 1
       OR (v_name IS NOT NULL AND pg_catalog.char_length(v_name) > 200) THEN
        RAISE EXCEPTION 'auth_invitation_activate: password hash, second factor and backup codes are required' USING ERRCODE = '22023';
    END IF;
    SELECT x.invitation_id, x.org_id, x.email, x.purpose, x.proposed_roles, x.approver_basis, x.created_by_user INTO i
      FROM public.staff_invitations x
     WHERE x.token_hash = p_hash AND x.status = 'pending' AND x.expires_at > pg_catalog.now() AND x.purpose IN ('initial_administrator', 'staff_member') FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'auth_invitation_activate: invalid or expired invitation' USING ERRCODE = '28000';
    END IF;
    SELECT o.status INTO v_org_status FROM public.organisations o WHERE o.org_id = i.org_id FOR UPDATE;
    IF v_org_status NOT IN ('pending', 'active') OR (i.purpose = 'initial_administrator' AND v_org_status = 'active' AND EXISTS (
           SELECT 1 FROM public.role_assignments r JOIN public.users u ON u.user_id = r.user_id AND u.org_id = r.org_id
            WHERE r.org_id = i.org_id AND r.role = 'Administrator' AND r.revoked_at IS NULL AND NOT u.disabled)) THEN
        RAISE EXCEPTION 'auth_invitation_activate: invalid or expired invitation' USING ERRCODE = '28000';
    END IF;
    IF i.purpose = 'staff_member' AND NOT EXISTS (
           SELECT 1 FROM public.role_assignments r JOIN public.users u ON u.user_id = r.user_id AND u.org_id = r.org_id
            WHERE r.user_id = i.created_by_user AND r.org_id = i.org_id AND r.role = 'Administrator' AND r.revoked_at IS NULL AND NOT u.disabled) THEN
        RAISE EXCEPTION 'auth_invitation_activate: invalid or expired invitation' USING ERRCODE = '28000';
    END IF;
    IF EXISTS (SELECT 1 FROM public.users u WHERE u.org_id = i.org_id AND pg_catalog.lower(u.email) = pg_catalog.lower(i.email)) THEN
        RAISE EXCEPTION 'user_email_in_use' USING ERRCODE = '23505';
    END IF;
    INSERT INTO public.users (user_id, org_id, email, full_name, password_hash, password_changed_at, password_reset_required, totp_secret, totp_enrolled_at,
                              totp_last_used_step, created_at, updated_at)
    VALUES (v_user, i.org_id, i.email, v_name, p_password_hash, pg_catalog.now(), FALSE, p_totp_secret, pg_catalog.now(), p_totp_step, pg_catalog.now(), pg_catalog.now());
    INSERT INTO public.totp_backup_codes (code_id, user_id, org_id, code_hash, created_at)
    SELECT pg_catalog.gen_random_uuid(), v_user, i.org_id, h, pg_catalog.now() FROM pg_catalog.unnest(p_backup_hashes) AS h;
    v_assigner := CASE WHEN i.purpose = 'initial_administrator' THEN v_user ELSE i.created_by_user END;
    FOREACH v_role IN ARRAY i.proposed_roles LOOP
        INSERT INTO public.role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis)
        VALUES (v_user, i.org_id, v_role, v_assigner, pg_catalog.now(), CASE WHEN v_role = 'Approver' THEN i.approver_basis ELSE NULL END);
        PERFORM public._platform_audit(i.org_id, v_assigner, 'Administrator', 'role_assigned', 'role_assignment', v_user::text, 'success',
                                       pg_catalog.jsonb_build_object('target_user_id', v_user, 'role', v_role, 'source', 'invitation', 'invitation_id', i.invitation_id), p_ip);
    END LOOP;
    UPDATE public.staff_invitations x SET status = 'accepted', accepted_at = pg_catalog.now(), accepted_user_id = v_user WHERE x.invitation_id = i.invitation_id;
    IF i.purpose = 'initial_administrator' AND v_org_status = 'pending' THEN
        UPDATE public.organisations o SET status = 'active', updated_by_kind = 'system', updated_by = v_user WHERE o.org_id = i.org_id;
    END IF;
    PERFORM public._platform_audit(i.org_id, v_user, NULL, 'invitation_accepted', 'staff_invitation', i.invitation_id::text, 'success',
                                   pg_catalog.jsonb_build_object('invitation_id', i.invitation_id, 'purpose', i.purpose, 'roles', pg_catalog.to_jsonb(i.proposed_roles)), p_ip);
    PERFORM public._platform_audit(i.org_id, v_user, NULL, 'user_activated', 'user', v_user::text, 'success',
                                   pg_catalog.jsonb_build_object('invitation_id', i.invitation_id, 'purpose', i.purpose), p_ip);
    PERFORM public._platform_audit(i.org_id, v_user, NULL, 'second_factor_enrolled', 'user', v_user::text, 'success',
                                   '{"source": "invitation_activation"}'::jsonb, p_ip);
    RETURN QUERY SELECT v_user, i.org_id;
END;
$$;

-- COMPLETE A PASSWORD RESET: the person sets their own new password with the one-time token. Their factor is untouched; every session of theirs ends.
CREATE FUNCTION public.auth_password_reset_complete(p_hash BYTEA, p_password_hash TEXT, p_ip INET) RETURNS TABLE (user_id UUID, org_id UUID)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
#variable_conflict use_column
DECLARE i RECORD; v_org_status TEXT; v_dead BOOLEAN; n INTEGER;
BEGIN
    IF p_hash IS NULL OR pg_catalog.octet_length(p_hash) <> 32 THEN
        RAISE EXCEPTION 'auth_password_reset_complete: invalid or expired invitation' USING ERRCODE = '28000';
    END IF;
    IF p_password_hash IS NULL THEN
        RAISE EXCEPTION 'auth_password_reset_complete: a password hash is required' USING ERRCODE = '22023';
    END IF;
    SELECT x.invitation_id, x.org_id, x.target_user_id INTO i FROM public.staff_invitations x
     WHERE x.token_hash = p_hash AND x.status = 'pending' AND x.expires_at > pg_catalog.now() AND x.purpose = 'password_reset' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'auth_password_reset_complete: invalid or expired invitation' USING ERRCODE = '28000';
    END IF;
    SELECT o.status INTO v_org_status FROM public.organisations o WHERE o.org_id = i.org_id;
    SELECT (u.disabled OR u.is_system_account) INTO v_dead FROM public.users u WHERE u.user_id = i.target_user_id AND u.org_id = i.org_id FOR UPDATE;
    IF v_org_status IS DISTINCT FROM 'active' OR v_dead IS NULL OR v_dead THEN
        RAISE EXCEPTION 'auth_password_reset_complete: invalid or expired invitation' USING ERRCODE = '28000';
    END IF;
    UPDATE public.users u SET password_hash = p_password_hash, password_changed_at = pg_catalog.now(), password_reset_required = FALSE, failed_login_attempts = 0,
           locked_until = NULL, updated_at = pg_catalog.now()
     WHERE u.user_id = i.target_user_id AND u.org_id = i.org_id;
    UPDATE public.sessions s SET terminated_at = pg_catalog.now(), terminated_by = i.target_user_id WHERE s.user_id = i.target_user_id AND s.org_id = i.org_id AND s.terminated_at IS NULL;
    GET DIAGNOSTICS n = ROW_COUNT;
    UPDATE public.staff_invitations x SET status = 'accepted', accepted_at = pg_catalog.now(), accepted_user_id = i.target_user_id WHERE x.invitation_id = i.invitation_id;
    PERFORM public._platform_audit(i.org_id, i.target_user_id, NULL, 'password_reset_completed', 'user', i.target_user_id::text, 'success',
                                   pg_catalog.jsonb_build_object('invitation_id', i.invitation_id, 'sessions_terminated', n), p_ip);
    RETURN QUERY SELECT i.target_user_id, i.org_id;
END;
$$;

-- ── 10. EXECUTE: revoked from PUBLIC, granted per role exactly ───────────────────────────────────────────────────────────────────

REVOKE ALL ON FUNCTION public.organisations_maintain()                    FROM PUBLIC;
REVOKE ALL ON FUNCTION public.sessions_require_active_organisation()      FROM PUBLIC;
REVOKE ALL ON FUNCTION public.role_assignments_no_self_approver()         FROM PUBLIC;
REVOKE ALL ON FUNCTION public._operator_bind(UUID, UUID)                  FROM PUBLIC;
REVOKE ALL ON FUNCTION public._platform_operator()                        FROM PUBLIC;
REVOKE ALL ON FUNCTION public._platform_operator_admin()                  FROM PUBLIC;
REVOKE ALL ON FUNCTION public._platform_audit(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, JSONB, INET) FROM PUBLIC;
REVOKE ALL ON FUNCTION public._invitation_expire_stale(UUID, TEXT)        FROM PUBLIC;
REVOKE ALL ON FUNCTION public._organisation_apply_patch(UUID, JSONB, TEXT[], TEXT, UUID, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.purge_operator_binding()                    FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_is_bound()                FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_bind_session(BYTEA)                FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_session_touch(BYTEA)               FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_session_end(BYTEA)                 FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_mint_session(UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_audit_login_failure(UUID, TEXT, INET) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_bootstrap_create_operator(TEXT, TEXT, TEXT, TIMESTAMPTZ, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_activate(UUID, TEXT, TEXT, BIGINT, TEXT[], INET) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_change_password(TEXT, UUID) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_propose(TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_approve(UUID)             FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_issue_activation(UUID, TEXT, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_set_disabled(UUID, BOOLEAN, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_recovery_request(UUID, TEXT, TEXT, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_operator_recovery_approve(UUID, TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_register_organisation(TEXT, TEXT, JSONB) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_update_organisation(UUID, JSONB, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_organisation_request_reactivation(UUID, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_set_organisation_status(UUID, TEXT, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_invite_initial_administrator(UUID, TEXT, BYTEA, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_revoke_invitation(UUID)            FROM PUBLIC;
REVOKE ALL ON FUNCTION public.platform_rotate_invitation(UUID, BYTEA, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_invitation_create(TEXT, BYTEA, TEXT[], TEXT, INTERVAL) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_invitation_revoke(UUID)              FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_invitation_rotate(UUID, BYTEA, INTERVAL) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_password_reset_invite(UUID, BYTEA, INTERVAL) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.tenant_organisation_update_profile(JSONB)   FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_invitation_lookup(BYTEA)               FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_invitation_activate(BYTEA, TEXT, TEXT, BIGINT, TEXT[], TEXT, INET) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_password_reset_complete(BYTEA, TEXT, INET) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.platform_operator_is_bound()                TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_bind_session(BYTEA)                TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_session_touch(BYTEA)               TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_session_end(BYTEA)                 TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_mint_session(UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_audit_login_failure(UUID, TEXT, INET) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_bootstrap_create_operator(TEXT, TEXT, TEXT, TIMESTAMPTZ, TEXT) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_activate(UUID, TEXT, TEXT, BIGINT, TEXT[], INET) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_change_password(TEXT, UUID) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_propose(TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_approve(UUID)             TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_issue_activation(UUID, TEXT, TIMESTAMPTZ) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_set_disabled(UUID, BOOLEAN, TEXT) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_recovery_request(UUID, TEXT, TEXT, TEXT) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_operator_recovery_approve(UUID, TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_register_organisation(TEXT, TEXT, JSONB) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_update_organisation(UUID, JSONB, TIMESTAMPTZ) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_organisation_request_reactivation(UUID, TEXT) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_set_organisation_status(UUID, TEXT, TEXT) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_invite_initial_administrator(UUID, TEXT, BYTEA, TIMESTAMPTZ) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_revoke_invitation(UUID)            TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.platform_rotate_invitation(UUID, BYTEA, TIMESTAMPTZ) TO clinical_platform;
GRANT EXECUTE ON FUNCTION public.tenant_invitation_create(TEXT, BYTEA, TEXT[], TEXT, INTERVAL) TO clinical_web;
GRANT EXECUTE ON FUNCTION public.tenant_invitation_revoke(UUID)              TO clinical_web;
GRANT EXECUTE ON FUNCTION public.tenant_invitation_rotate(UUID, BYTEA, INTERVAL) TO clinical_web;
GRANT EXECUTE ON FUNCTION public.tenant_password_reset_invite(UUID, BYTEA, INTERVAL) TO clinical_web;
GRANT EXECUTE ON FUNCTION public.tenant_organisation_update_profile(JSONB)   TO clinical_web;
GRANT EXECUTE ON FUNCTION public.auth_invitation_lookup(BYTEA)               TO clinical_auth;
GRANT EXECUTE ON FUNCTION public.auth_invitation_activate(BYTEA, TEXT, TEXT, BIGINT, TEXT[], TEXT, INET) TO clinical_auth;
GRANT EXECUTE ON FUNCTION public.auth_password_reset_complete(BYTEA, TEXT, INET) TO clinical_auth;

-- ── 11. TABLE PRIVILEGES AND ROW-LEVEL SECURITY ────────────────────────────────────────────────────────────────────────────────

-- organisations: the request and background roles lose the table-wide INSERT/UPDATE they inherited from clinical_app (0022) and keep SELECT on the columns
-- that are not operator-only; clinical_web keeps UPDATE (disabled) -- the one write the application makes. The authenticator also reads `status`.
REVOKE ALL ON organisations FROM clinical_web, clinical_worker;
GRANT SELECT (org_id, name, created_at, disabled, org_code, status, address_line1, address_line2, city, region, postal_code, country, phone, general_email,
              authorised_contact_name, authorised_contact_email, authorised_contact_phone, external_reference, registration_channel, updated_at,
              updated_by_kind, updated_by, status_changed_at)
    ON organisations TO clinical_web, clinical_worker;
GRANT UPDATE (disabled) ON organisations TO clinical_web;
GRANT SELECT (status) ON organisations TO clinical_auth;

-- clinical_platform: every organisations column (none is a secret), the audit rows operators wrote, the initial-administrator invitations without the token
-- hash, and the operator tables as the platform service needs them (it verifies operator credentials: the accepted single-role residual)
GRANT SELECT (org_id, name, created_at, disabled, org_code, status, address_line1, address_line2, city, region, postal_code, country, phone, general_email,
              authorised_contact_name, authorised_contact_email, authorised_contact_phone, external_reference, deployment_label, deployment_notes,
              registration_channel, created_by_operator, updated_at, updated_by_kind, updated_by, status_changed_at, status_changed_by_operator, status_reason,
              reactivation_requested_by, reactivation_requested_at, reactivation_reason)
    ON organisations TO clinical_platform;
GRANT SELECT (log_id, org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details, ip_address) ON audit_log TO clinical_platform;
GRANT SELECT (invitation_id, org_id, email, email_key, purpose, proposed_roles, status, created_at, created_by_operator, expires_at, last_sent_at, resend_count,
              accepted_at, accepted_user_id, revoked_at, revoked_by_operator)
    ON staff_invitations TO clinical_platform;
GRANT SELECT ON platform_operators TO clinical_platform;
GRANT UPDATE (failed_login_attempts, locked_until, auth_verified_at, totp_last_used_step, updated_at) ON platform_operators TO clinical_platform;
GRANT SELECT (code_id, operator_id, code_hash, created_at, used_at) ON platform_operator_backup_codes TO clinical_platform;
GRANT UPDATE (used_at) ON platform_operator_backup_codes TO clinical_platform;

-- staff_invitations: the request role reads it without the token hash; nobody writes it except the definer functions
GRANT SELECT (invitation_id, org_id, email, email_key, purpose, target_user_id, proposed_roles, approver_basis, status, created_at, created_by_user,
              created_by_operator, expires_at, last_sent_at, resend_count, accepted_at, accepted_user_id, revoked_at, revoked_by_user, revoked_by_operator)
    ON staff_invitations TO clinical_web;

ALTER TABLE staff_invitations ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_bound ON staff_invitations FOR ALL TO clinical_web, clinical_worker
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));
CREATE POLICY auth_all ON staff_invitations FOR ALL TO clinical_auth USING (true) WITH CHECK (true);
CREATE POLICY tenant_bound_retention ON staff_invitations FOR ALL TO clinical_retention
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));
-- WP1b: the platform role's READ reach is tied to the operator binding exactly like its mutations. The three policies below hold only inside a transaction
-- bound to an active operator (`platform_operator_is_bound()`); an unbound SELECT as clinical_platform returns zero rows. `(SELECT ...)` makes it one
-- evaluation per statement, the shape of the tenant policies.
CREATE POLICY platform_initial_administrator ON staff_invitations FOR SELECT TO clinical_platform
    USING (purpose = 'initial_administrator' AND (SELECT public.platform_operator_is_bound()));

-- the platform's read reach on two EXISTING organisation-scoped tables, as row policies (RLS stays deny-by-default for every other table)
CREATE POLICY platform_read ON organisations FOR SELECT TO clinical_platform USING ((SELECT public.platform_operator_is_bound()));
CREATE POLICY platform_read ON audit_log FOR SELECT TO clinical_platform
    USING (actor_role IN ('PlatformOperator', 'PlatformBootstrap') AND (SELECT public.platform_operator_is_bound()));

ALTER TABLE platform_operators             ENABLE ROW LEVEL SECURITY;
ALTER TABLE platform_operator_backup_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE platform_sessions              ENABLE ROW LEVEL SECURITY;
-- The operator tables keep `true` ON PURPOSE (WP1b, decided and documented): the platform service verifies credentials itself, so login, activation and the
-- failure counters read and update `platform_operators` / `platform_operator_backup_codes` BEFORE any session exists, i.e. before anything can be bound.
-- Tying these two to the binding would make login impossible; moving the whole credential check into definer functions would not remove the exposure
-- (the process holds the second-factor key and verifies the hash itself). The reach is column-limited by GRANT (UPDATE of five counters / `used_at` only).
CREATE POLICY platform_all ON platform_operators             FOR ALL TO clinical_platform USING (true) WITH CHECK (true);
CREATE POLICY platform_all ON platform_operator_backup_codes FOR ALL TO clinical_platform USING (true) WITH CHECK (true);
-- platform_sessions: no policy and no privilege for any role; only the definer functions read and write it

-- readiness: the platform service reads the applied history for its own /readyz (0023 section 5 grants the same to the other roles; schema.sql
-- creates the table after this block on a fresh install and grants the same there)
DO $$
BEGIN
    IF to_regclass('public.schema_migrations') IS NOT NULL THEN
        GRANT SELECT ON public.schema_migrations TO clinical_platform;
    END IF;
END
$$;
