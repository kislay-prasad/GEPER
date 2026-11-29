-- ROLLBACK of 0017_least_privilege_grants.sql. Restores the privileges as they were before it and removes what it added.
-- Touches no row. Table-level grants are restored AFTER the column-level ones are revoked, so the end state is exactly the
-- pre-migration one.
DROP TRIGGER IF EXISTS trg_orders_transitions ON orders;
DROP TRIGGER IF EXISTS trg_consents_history ON consents;
DROP TRIGGER IF EXISTS trg_vcfs_retention_integrity ON vcfs;
DROP TRIGGER IF EXISTS trg_interpretations_retention_integrity ON interpretations;
DROP TRIGGER IF EXISTS trg_reports_retention_integrity ON reports;
DROP FUNCTION IF EXISTS enforce_order_transitions();
DROP FUNCTION IF EXISTS enforce_consent_history();
DROP FUNCTION IF EXISTS enforce_retention_integrity();

REVOKE UPDATE ON consents, orders FROM clinical_app;
GRANT  UPDATE ON consents, orders, exception_events TO clinical_app;

REVOKE UPDATE ON vcfs, interpretations, reports FROM clinical_retention;
GRANT  UPDATE ON vcfs, interpretations, reports TO clinical_retention;
