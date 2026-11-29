-- ROLLBACK of 0024_platform_operators_and_onboarding.sql. Restores the catalogue to the state after 0023 (privileges included) and touches no clinical row.
--
-- DESTRUCTIVE FOR THE NEW TABLES, BY DESIGN: it DROPS `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations` and
-- `clinical_private.operator_binding`, so every operator, operator session, backup code and invitation (accepted, pending, revoked) is DISCARDED, and so is
-- the whole operator audit trail's meaning (the audit_log rows themselves stay: it is append-only and this migration never rewrites it). Take a backup first.
-- Organisations registered through the platform keep their rows; only the columns this migration added (profile, status, provenance) go, so a 'pending'
-- organisation keeps `disabled = true` and stays disabled until the DBA decides otherwise. Users, role assignments and sessions created by invitation
-- activation are ordinary rows and stay. The cluster-level role `clinical_platform` is left in place with every privilege revoked (revoke its LOGIN, or
-- DROP ROLE it, per the runbook). `clinical_web` / `clinical_worker` regain the table-wide SELECT, INSERT, UPDATE on `organisations` they held after 0022.
-- Run it only as the reverse of 0024: 0023 must still be applied (roll 0024 back before 0023).

-- triggers first: they depend on the functions below
DROP TRIGGER IF EXISTS trg_role_assignments_no_self_approver ON role_assignments;
DROP TRIGGER IF EXISTS trg_patient_sessions_org_active       ON patient_sessions;
DROP TRIGGER IF EXISTS trg_sessions_org_active               ON sessions;
DROP TRIGGER IF EXISTS trg_organisations_maintain            ON organisations;
DROP FUNCTION IF EXISTS public.role_assignments_no_self_approver();
DROP FUNCTION IF EXISTS public.sessions_require_active_organisation();
DROP FUNCTION IF EXISTS public.organisations_maintain();

-- the functions
DROP FUNCTION IF EXISTS public.auth_password_reset_complete(BYTEA, TEXT, INET);
DROP FUNCTION IF EXISTS public.auth_invitation_activate(BYTEA, TEXT, TEXT, BIGINT, TEXT[], TEXT, INET);
DROP FUNCTION IF EXISTS public.auth_invitation_lookup(BYTEA);
DROP FUNCTION IF EXISTS public.tenant_organisation_update_profile(JSONB);
DROP FUNCTION IF EXISTS public.tenant_password_reset_invite(UUID, BYTEA, INTERVAL);
DROP FUNCTION IF EXISTS public.tenant_invitation_rotate(UUID, BYTEA, INTERVAL);
DROP FUNCTION IF EXISTS public.tenant_invitation_revoke(UUID);
DROP FUNCTION IF EXISTS public.tenant_invitation_create(TEXT, BYTEA, TEXT[], TEXT, INTERVAL);
DROP FUNCTION IF EXISTS public.platform_rotate_invitation(UUID, BYTEA, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_revoke_invitation(UUID);
DROP FUNCTION IF EXISTS public.platform_invite_initial_administrator(UUID, TEXT, BYTEA, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_set_organisation_status(UUID, TEXT, TEXT);
DROP FUNCTION IF EXISTS public.platform_organisation_request_reactivation(UUID, TEXT);
DROP FUNCTION IF EXISTS public.platform_update_organisation(UUID, JSONB, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_register_organisation(TEXT, TEXT, JSONB);
DROP FUNCTION IF EXISTS public.platform_operator_recovery_approve(UUID, TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_operator_recovery_request(UUID, TEXT, TEXT, TEXT);
DROP FUNCTION IF EXISTS public.platform_operator_set_disabled(UUID, BOOLEAN, TEXT);
DROP FUNCTION IF EXISTS public.platform_operator_issue_activation(UUID, TEXT, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_operator_approve(UUID);
DROP FUNCTION IF EXISTS public.platform_operator_propose(TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public.platform_operator_change_password(TEXT, UUID);
DROP FUNCTION IF EXISTS public.platform_operator_activate(UUID, TEXT, TEXT, BIGINT, TEXT[], INET);
DROP FUNCTION IF EXISTS public.platform_bootstrap_create_operator(TEXT, TEXT, TEXT, TIMESTAMPTZ, TEXT);
DROP FUNCTION IF EXISTS public.platform_audit_login_failure(UUID, TEXT, INET);
DROP FUNCTION IF EXISTS public.platform_mint_session(UUID, BYTEA, INTERVAL, INTEGER, INET, TEXT);
DROP FUNCTION IF EXISTS public.platform_session_end(BYTEA);
DROP FUNCTION IF EXISTS public.platform_session_touch(BYTEA);
DROP FUNCTION IF EXISTS public.platform_bind_session(BYTEA);
DROP FUNCTION IF EXISTS public.purge_operator_binding();
DROP FUNCTION IF EXISTS public._organisation_apply_patch(UUID, JSONB, TEXT[], TEXT, UUID, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS public._invitation_expire_stale(UUID, TEXT);
DROP FUNCTION IF EXISTS public._platform_audit(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, JSONB, INET);
DROP FUNCTION IF EXISTS public._platform_operator_admin();
DROP FUNCTION IF EXISTS public._platform_operator();
DROP FUNCTION IF EXISTS public._operator_bind(UUID, UUID);

-- policies this migration added to EXISTING tables (the new tables' policies go with the tables)
DROP POLICY IF EXISTS platform_read ON audit_log;
DROP POLICY IF EXISTS platform_read ON organisations;

-- the platform role's privileges on existing tables (everything it held is listed here: it held nothing before 0024)
REVOKE ALL ON audit_log FROM clinical_platform;
REVOKE ALL ON organisations FROM clinical_platform;

DO $$
BEGIN
    IF to_regclass('public.schema_migrations') IS NOT NULL THEN
        REVOKE SELECT ON public.schema_migrations FROM clinical_platform;
    END IF;
END
$$;

-- the lookup indexes
DROP INDEX IF EXISTS public.users_org_lower_email_unique;
DROP INDEX IF EXISTS public.users_lower_email;

-- the new tables (DESTRUCTIVE: see the header)
DROP TABLE IF EXISTS staff_invitations;
-- WP1b: the predicate of the platform read policies goes only now: the policies on organisations / audit_log were dropped above and the one on
-- staff_invitations went with that table, and a function a policy still uses cannot be dropped.
DROP FUNCTION IF EXISTS public.platform_operator_is_bound();
DROP TABLE IF EXISTS platform_sessions;
DROP TABLE IF EXISTS platform_operator_backup_codes;

-- organisations: constraints, indexes, then the columns (the foreign keys to platform_operators go with their columns)
DROP INDEX IF EXISTS public.organisations_platform_name_unique;
DROP INDEX IF EXISTS public.organisations_org_code_unique;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_reactivation_complete;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_profile_lengths;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_name_length;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_country_code;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_updated_by_kind_known;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_platform_channel_has_operator;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_registration_channel_known;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_status_matches_disabled;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_status_known;
ALTER TABLE organisations DROP CONSTRAINT IF EXISTS organisations_org_code_format;

-- restore the exact grants of web and worker BEFORE the columns go: 0024 replaced the table-wide SELECT, INSERT, UPDATE with column grants
REVOKE ALL (org_id, name, created_at, disabled) ON organisations FROM clinical_web, clinical_worker;
GRANT SELECT, INSERT, UPDATE ON organisations TO clinical_web, clinical_worker;

ALTER TABLE organisations DROP COLUMN IF EXISTS reactivation_reason;
ALTER TABLE organisations DROP COLUMN IF EXISTS reactivation_requested_at;
ALTER TABLE organisations DROP COLUMN IF EXISTS reactivation_requested_by;
ALTER TABLE organisations DROP COLUMN IF EXISTS status_reason;
ALTER TABLE organisations DROP COLUMN IF EXISTS status_changed_by_operator;
ALTER TABLE organisations DROP COLUMN IF EXISTS status_changed_at;
ALTER TABLE organisations DROP COLUMN IF EXISTS updated_by;
ALTER TABLE organisations DROP COLUMN IF EXISTS updated_by_kind;
ALTER TABLE organisations DROP COLUMN IF EXISTS updated_at;
ALTER TABLE organisations DROP COLUMN IF EXISTS created_by_operator;
ALTER TABLE organisations DROP COLUMN IF EXISTS registration_channel;
ALTER TABLE organisations DROP COLUMN IF EXISTS deployment_notes;
ALTER TABLE organisations DROP COLUMN IF EXISTS deployment_label;
ALTER TABLE organisations DROP COLUMN IF EXISTS external_reference;
ALTER TABLE organisations DROP COLUMN IF EXISTS authorised_contact_phone;
ALTER TABLE organisations DROP COLUMN IF EXISTS authorised_contact_email;
ALTER TABLE organisations DROP COLUMN IF EXISTS authorised_contact_name;
ALTER TABLE organisations DROP COLUMN IF EXISTS general_email;
ALTER TABLE organisations DROP COLUMN IF EXISTS phone;
ALTER TABLE organisations DROP COLUMN IF EXISTS country;
ALTER TABLE organisations DROP COLUMN IF EXISTS postal_code;
ALTER TABLE organisations DROP COLUMN IF EXISTS region;
ALTER TABLE organisations DROP COLUMN IF EXISTS city;
ALTER TABLE organisations DROP COLUMN IF EXISTS address_line2;
ALTER TABLE organisations DROP COLUMN IF EXISTS address_line1;
ALTER TABLE organisations DROP COLUMN IF EXISTS status;
ALTER TABLE organisations DROP COLUMN IF EXISTS org_code;

-- the operator tables last (nothing references them any more), then the binding, then the role's schema privilege
DROP TABLE IF EXISTS platform_operators;
DROP TABLE IF EXISTS clinical_private.operator_binding;
REVOKE USAGE ON SCHEMA public FROM clinical_platform;
