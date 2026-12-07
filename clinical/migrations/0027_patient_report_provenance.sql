-- clinical/migrations/0027_patient_report_provenance.sql
-- Where the records behind a patient report came from (record_provenance), and what stood behind each approval
-- (patient_reports.data_provenance). ADDITIVE: no row changes. Nothing is verified by this migration, so no patient report can be
-- approved for real use, or released, until an operator records verifications (python -m clinical.data_provenance).
-- ROLLBACK: clinical/migrations_rollback/0027_patient_report_provenance.rollback.sql

-- MIGRATION-ASSERT: to_regclass('record_provenance') IS NOT NULL
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_web', 'record_provenance', 'INSERT')
-- MIGRATION-ASSERT: has_column_privilege('clinical_web', 'patient_reports', 'data_provenance', 'UPDATE')

CREATE TABLE record_provenance (
    org_id          UUID        NOT NULL,
    id              UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    subject_type    TEXT        NOT NULL CHECK (subject_type IN ('organisation', 'laboratory', 'clinician', 'patient')),
    subject_id      UUID        NOT NULL,
    provenance      TEXT        NOT NULL CHECK (provenance IN ('verified', 'synthetic', 'revoked')),
    facts_sha256    TEXT        CHECK (facts_sha256 ~ '^[0-9a-f]{64}$'),
    method          TEXT        NOT NULL CHECK (char_length(method) BETWEEN 1 AND 200),
    reference       TEXT        NOT NULL CHECK (char_length(reference) BETWEEN 1 AND 200),
    recorded_by     TEXT        NOT NULL CHECK (char_length(recorded_by) BETWEEN 1 AND 120),
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

    CONSTRAINT fk_record_provenance_org FOREIGN KEY (org_id) REFERENCES organisations (org_id),
    CONSTRAINT record_provenance_verified_covers_facts CHECK ((provenance = 'verified') = (facts_sha256 IS NOT NULL)),
    CONSTRAINT uk_record_provenance_org_id UNIQUE (org_id, id)
);

CREATE INDEX record_provenance_subject ON record_provenance (org_id, subject_type, subject_id, recorded_at DESC);

-- NO application role writes here: the request and background roles only read. An operator records on the administrative DSN.
REVOKE ALL ON record_provenance FROM PUBLIC;
GRANT SELECT ON record_provenance TO clinical_web, clinical_worker;

ALTER TABLE record_provenance ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_bound ON record_provenance FOR ALL TO clinical_web, clinical_worker
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));
CREATE POLICY auth_all ON record_provenance FOR ALL TO clinical_auth USING (true) WITH CHECK (true);
CREATE POLICY tenant_bound_retention ON record_provenance FOR ALL TO clinical_retention
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));

-- What stood behind an approval. NULL (anything approved before this migration) is never released to a patient in production.
ALTER TABLE patient_reports ADD COLUMN data_provenance TEXT CHECK (data_provenance IN ('verified', 'synthetic'));
GRANT UPDATE (data_provenance) ON patient_reports TO clinical_web, clinical_worker;
