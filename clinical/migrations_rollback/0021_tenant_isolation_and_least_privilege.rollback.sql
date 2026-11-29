-- ROLLBACK of 0021_tenant_isolation_and_least_privilege.sql. Restores the privileges as they were after 0017 and removes what 0021
-- added. Touches no row.
DROP POLICY IF EXISTS retention_insert ON audit_log;
DROP POLICY IF EXISTS retention_read ON users;
DROP POLICY IF EXISTS org_isolation_insert ON audit_log;
DROP POLICY IF EXISTS org_isolation_read ON audit_log;
DROP POLICY IF EXISTS org_isolation ON exceptions;
DROP POLICY IF EXISTS org_isolation ON samples;
DROP POLICY IF EXISTS org_isolation ON users;
ALTER TABLE audit_log  DISABLE ROW LEVEL SECURITY;
ALTER TABLE exceptions DISABLE ROW LEVEL SECURITY;
ALTER TABLE samples    DISABLE ROW LEVEL SECURITY;
ALTER TABLE users      DISABLE ROW LEVEL SECURITY;

DROP TRIGGER IF EXISTS trg_exceptions_org_immutable ON exceptions;
DROP TRIGGER IF EXISTS trg_samples_org_immutable ON samples;
DROP TRIGGER IF EXISTS trg_users_org_immutable ON users;
DROP FUNCTION IF EXISTS public.forbid_org_id_change();

REVOKE UPDATE ON users, samples, exceptions FROM clinical_app;
GRANT  UPDATE ON users, samples, exceptions TO clinical_app;

DROP FUNCTION IF EXISTS public.org_context();
