-- clinical/migrations/0021_tenant_isolation_and_least_privilege.sql
-- ─────────────────────────────────────────────────────────────────
-- DATA-11, the half migration 0017 deliberately left (founder-approved follow-up: GEPER prepares, tests and signs this package;
-- the HOSPITAL DBA executes it, and the rollback, after hospital approval).
--
-- WHAT WAS LEFT OPEN BY 0017. `clinical_app` kept table-wide UPDATE on `users`, `samples` and `exceptions`, and `audit_log` accepted
-- an INSERT for ANY org_id: nothing in the database tied a row to the organisation of the session that wrote it.
--
-- LEAST PRIVILEGE (column-scoped UPDATE, exactly the columns the application writes today; read off the code, not guessed):
--   * users:      failed_login_attempts, locked_until, updated_at, totp_last_used_step, full_name, registration_number, hospital,
--                 disabled, totp_secret, totp_enrolled_at.  NOT writable: user_id, org_id, email, password_hash, is_system_account,
--                 created_at, and every other column.
--   * samples:    qc_status, qc_reason, qc_recorded_by, qc_recorded_at.  NOT writable: sample_id, order_id, org_id, collection and
--                 receipt columns.
--   * exceptions: status, last_resolved_by, last_resolved_at, resolution_action, resolution_note, attempt_count, last_attempt_at,
--                 next_retry_at.  NOT writable: id, org_id, order_id, category, reason_code, error_message, owner, created_at.
--   * a trigger on each of the three refuses ANY change of org_id, for every role including the owner.
--
-- ORGANISATION ISOLATION (row-level security, ENABLED but not forced, so the table owner and the migration role are unaffected):
--   `clinical.org_id` is a transaction-local setting the data-access layer sets from the AUTHENTICATED SESSION (clinical/
--   data_access.py: the `transactional` and `auditable` wrappers and the audit writers). With it set, `clinical_app` can read and
--   write only that organisation's rows in `users`, `samples` and `exceptions`, can read only that organisation's `audit_log`
--   rows (organisation-less probe rows are hidden from a tenant), and can INSERT an `audit_log` row only for that organisation or
--   for none. With it UNSET the policies are permissive, because that is exactly the pre-authentication state (a login names an
--   organisation before any session exists) and the system actors that have no organisation context. THE LIMIT, stated plainly:
--   this binds an authenticated transaction to its own organisation and catches a code path that mislabels or crosses tenants;
--   it is NOT a defence against a fully compromised application role, which can set the setting itself. A per-tenant database
--   role would be that defence and is a different architecture.
--   * `clinical_retention` keeps what it had (SELECT on users, INSERT on audit_log) through explicit policies.
--
-- audit_log keeps its deliberate NULL-able, un-keyed org_id (an authentication attempt against an organisation that does not exist
-- must still leave a trace). No existence check is added: it would need a SECURITY DEFINER function (the retention role cannot read
-- `organisations`), and the call-set migration pins that there is exactly one such function in this schema.
--
-- WHAT THIS DOES NOT TOUCH. No row, no column, no other table; no ownership. `exceptions`, `samples` and `users` keep SELECT and
-- INSERT as before.
--
-- ROLLBACK: clinical/migrations_rollback/0021_tenant_isolation_and_least_privilege.rollback.sql.
--
-- MIGRATION-ASSERT: to_regprocedure('org_context()') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('forbid_org_id_change()') IS NOT NULL
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'users', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_app', 'users', 'failed_login_attempts', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_app', 'users', 'password_hash', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_app', 'users', 'org_id', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'samples', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_app', 'samples', 'qc_status', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_app', 'samples', 'order_id', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'exceptions', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_app', 'exceptions', 'status', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_app', 'exceptions', 'category', 'UPDATE')
-- MIGRATION-ASSERT: (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.audit_log'::regclass)
-- MIGRATION-ASSERT: (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.users'::regclass)

-- ── the organisation context ───────────────────────────────────────────────

CREATE FUNCTION public.org_context() RETURNS UUID
LANGUAGE sql STABLE
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT nullif(pg_catalog.current_setting('clinical.org_id', true), '')::uuid
$$;

-- ── least privilege ────────────────────────────────────────────────────────

REVOKE UPDATE ON users, samples, exceptions FROM clinical_app;
GRANT  UPDATE (failed_login_attempts, locked_until, updated_at, totp_last_used_step, full_name, registration_number, hospital,
               disabled, totp_secret, totp_enrolled_at) ON users TO clinical_app;
GRANT  UPDATE (qc_status, qc_reason, qc_recorded_by, qc_recorded_at) ON samples TO clinical_app;
GRANT  UPDATE (status, last_resolved_by, last_resolved_at, resolution_action, resolution_note, attempt_count, last_attempt_at,
               next_retry_at) ON exceptions TO clinical_app;

CREATE FUNCTION public.forbid_org_id_change() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.org_id IS DISTINCT FROM OLD.org_id THEN
        RAISE EXCEPTION '%: org_id is the tenant boundary and is never changed', TG_TABLE_NAME;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_users_org_immutable      BEFORE UPDATE ON users      FOR EACH ROW EXECUTE FUNCTION public.forbid_org_id_change();
CREATE TRIGGER trg_samples_org_immutable    BEFORE UPDATE ON samples    FOR EACH ROW EXECUTE FUNCTION public.forbid_org_id_change();
CREATE TRIGGER trg_exceptions_org_immutable BEFORE UPDATE ON exceptions FOR EACH ROW EXECUTE FUNCTION public.forbid_org_id_change();

-- ── organisation isolation (row-level security, context-conditional; see the header for what it does and does not defend) ────

ALTER TABLE users      ENABLE ROW LEVEL SECURITY;
ALTER TABLE samples    ENABLE ROW LEVEL SECURITY;
ALTER TABLE exceptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log  ENABLE ROW LEVEL SECURITY;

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

-- clinical_retention is not tenant-bound (it acts across organisations by design) and keeps exactly what it had
CREATE POLICY retention_read   ON users     FOR SELECT TO clinical_retention USING (true);
CREATE POLICY retention_insert ON audit_log FOR INSERT TO clinical_retention WITH CHECK (true);
