-- clinical/migrations/0017_least_privilege_grants.sql
-- ────────────────────────────────────────────────────
-- DATA-09 and DATA-11 (founder decisions: GEPER prepares, tests and signs this package; the HOSPITAL DBA executes it, and the
-- rollback, after hospital approval).
--
-- DATA-09. THE RETENTION PRINCIPAL CAN REWRITE `retention_days` AND UN-TOMBSTONE. `clinical_retention` held a TABLE-WIDE
-- UPDATE on vcfs, interpretations and reports, and the immutability triggers only look at the columns they list, so the
-- principal could shorten or lengthen a retention window and could restore a purged record. Its code needs exactly two
-- columns on those tables (`tombstoned_at`, `tombstoned_by`).
--   * REVOKE the table-wide UPDATE, GRANT UPDATE on those two columns only.
--   * `enforce_retention_integrity()` (new trigger function, one trigger per table): `retention_days` is set once at
--     creation and never rewritten, and a tombstone, once set, can be neither removed nor rewritten. It applies to EVERY role,
--     the superuser included, because a database that can be quietly un-purged by its owner is not a record.
--
-- DATA-11. `clinical_app` KEPT TABLE-WIDE UPDATE on consents, orders and exception_events. Consent history, the "latest
-- consent" ordering and the exception log were rewritable in place.
--   * exception_events is APPEND-ONLY (its own comment says so): UPDATE is revoked.
--   * consents: UPDATE only on (withdrawn_at, withdrawn_by, superseded_by), the three columns the application writes.
--   * orders:   UPDATE only on (state, placed_at, cancelled_at).
--   * `enforce_consent_history()`: a consent's identity columns never change; a withdrawal can be neither undone nor
--     rewritten; a supersession pointer, once set, is never moved.
--   * `enforce_order_transitions()`: an order's identity columns never change; a terminal order (reported, closed, cancelled)
--     does not change state; nothing but a cancellation moves an order backwards.
--
-- WHAT THIS DOES NOT TOUCH. No row, no column, no table. The existing `trg_callset_identity_consents` trigger is untouched and
-- fires alongside the new one. `samples`, `exceptions` and `users` keep their table-wide UPDATE: the application writes many
-- of their columns, and narrowing them is a separate, larger change that this file deliberately does not make.
--
-- ROLLBACK: clinical/migrations_rollback/0017_least_privilege_grants.rollback.sql restores the grants and drops the three
-- triggers and three functions, leaving the database as it was before this file.
--
-- MIGRATION-ASSERT: to_regprocedure('enforce_retention_integrity()') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('enforce_consent_history()') IS NOT NULL
-- MIGRATION-ASSERT: to_regprocedure('enforce_order_transitions()') IS NOT NULL
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_retention', 'reports', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_retention', 'reports', 'tombstoned_at', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_retention', 'reports', 'retention_days', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'exception_events', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_app', 'consents', 'recorded_at', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_app', 'consents', 'withdrawn_at', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_column_privilege('clinical_app', 'orders', 'consent_id', 'UPDATE')
-- MIGRATION-ASSERT: has_column_privilege('clinical_app', 'orders', 'state', 'UPDATE')

-- ── DATA-09 ────────────────────────────────────────────────────────────────

REVOKE UPDATE ON vcfs, interpretations, reports FROM clinical_retention;
GRANT  UPDATE (tombstoned_at, tombstoned_by) ON vcfs, interpretations, reports TO clinical_retention;

CREATE OR REPLACE FUNCTION enforce_retention_integrity() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.retention_days IS DISTINCT FROM OLD.retention_days THEN
        RAISE EXCEPTION '%: retention_days is set once at creation and is never rewritten (id %)', TG_TABLE_NAME, OLD.id;
    END IF;
    IF OLD.tombstoned_at IS NOT NULL
       AND (NEW.tombstoned_at IS DISTINCT FROM OLD.tombstoned_at OR NEW.tombstoned_by IS DISTINCT FROM OLD.tombstoned_by)
    THEN
        RAISE EXCEPTION '%: a tombstone can be neither removed nor rewritten (id %)', TG_TABLE_NAME, OLD.id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_reports_retention_integrity
    BEFORE UPDATE ON reports
    FOR EACH ROW EXECUTE FUNCTION enforce_retention_integrity();
CREATE TRIGGER trg_interpretations_retention_integrity
    BEFORE UPDATE ON interpretations
    FOR EACH ROW EXECUTE FUNCTION enforce_retention_integrity();
CREATE TRIGGER trg_vcfs_retention_integrity
    BEFORE UPDATE ON vcfs
    FOR EACH ROW EXECUTE FUNCTION enforce_retention_integrity();

-- ── DATA-11 ────────────────────────────────────────────────────────────────

REVOKE UPDATE ON exception_events FROM clinical_app;
REVOKE UPDATE ON consents, orders FROM clinical_app;
GRANT  UPDATE (withdrawn_at, withdrawn_by, superseded_by) ON consents TO clinical_app;
GRANT  UPDATE (state, placed_at, cancelled_at)            ON orders   TO clinical_app;

CREATE OR REPLACE FUNCTION enforce_consent_history() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.consent_id IS DISTINCT FROM OLD.consent_id
       OR NEW.org_id IS DISTINCT FROM OLD.org_id
       OR NEW.patient_id IS DISTINCT FROM OLD.patient_id
       OR NEW.scope IS DISTINCT FROM OLD.scope
       OR NEW.recorded_by IS DISTINCT FROM OLD.recorded_by
       OR NEW.recorded_at IS DISTINCT FROM OLD.recorded_at
    THEN
        RAISE EXCEPTION 'consents: identity and recording columns are immutable (consent %)', OLD.consent_id;
    END IF;
    IF OLD.withdrawn_at IS NOT NULL
       AND (NEW.withdrawn_at IS DISTINCT FROM OLD.withdrawn_at OR NEW.withdrawn_by IS DISTINCT FROM OLD.withdrawn_by)
    THEN
        RAISE EXCEPTION 'consents: a withdrawal can be neither undone nor rewritten (consent %)', OLD.consent_id;
    END IF;
    IF OLD.superseded_by IS NOT NULL AND NEW.superseded_by IS DISTINCT FROM OLD.superseded_by THEN
        RAISE EXCEPTION 'consents: a supersession pointer is set once and never moved (consent %)', OLD.consent_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_consents_history
    BEFORE UPDATE ON consents
    FOR EACH ROW EXECUTE FUNCTION enforce_consent_history();

CREATE OR REPLACE FUNCTION enforce_order_transitions() RETURNS TRIGGER AS $$
DECLARE
    old_rank INTEGER;
    new_rank INTEGER;
BEGIN
    IF NEW.order_id IS DISTINCT FROM OLD.order_id
       OR NEW.org_id IS DISTINCT FROM OLD.org_id
       OR NEW.patient_id IS DISTINCT FROM OLD.patient_id
       OR NEW.test_id IS DISTINCT FROM OLD.test_id
       OR NEW.required_scope IS DISTINCT FROM OLD.required_scope
       OR NEW.consent_id IS DISTINCT FROM OLD.consent_id
       OR NEW.ordered_by IS DISTINCT FROM OLD.ordered_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
    THEN
        RAISE EXCEPTION 'orders: identity and provenance columns are immutable (order %)', OLD.order_id;
    END IF;
    IF NEW.state IS DISTINCT FROM OLD.state THEN
        IF OLD.state IN ('reported', 'closed', 'cancelled') THEN
            RAISE EXCEPTION 'orders: a % order cannot change state (order %)', OLD.state, OLD.order_id;
        END IF;
        IF NEW.state <> 'cancelled' THEN
            old_rank := CASE OLD.state WHEN 'draft' THEN 0 WHEN 'placed' THEN 1 WHEN 'sample_awaited' THEN 2 WHEN 'in_progress' THEN 3 ELSE 4 END;
            new_rank := CASE NEW.state WHEN 'draft' THEN 0 WHEN 'placed' THEN 1 WHEN 'sample_awaited' THEN 2 WHEN 'in_progress' THEN 3 ELSE 4 END;
            IF new_rank < old_rank THEN
                RAISE EXCEPTION 'orders: state cannot move backwards, % -> % (order %)', OLD.state, NEW.state, OLD.order_id;
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_orders_transitions
    BEFORE UPDATE ON orders
    FOR EACH ROW EXECUTE FUNCTION enforce_order_transitions();
