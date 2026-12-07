-- clinical/migrations/0026_patient_facing_reports.sql
-- The patient-facing report: the hospital's approved wording templates (patient_report_templates) and, per clinical report, what
-- the patient report prints, who approved it and where its signed PDF is stored (patient_reports). ADDITIVE: no earlier table,
-- row, grant or policy changes. The signed clinical report is not touched. NOTHING HERE IS APPROVED OR ASSESSED.
-- ROLLBACK: clinical/migrations_rollback/0026_patient_facing_reports.rollback.sql

-- MIGRATION-ASSERT: to_regclass('patient_report_templates') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('patient_reports') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('uk_patient_report_one_approved') IS NOT NULL

CREATE TABLE patient_report_templates (
    org_id          UUID        NOT NULL,
    id              UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    section         TEXT        NOT NULL
        CHECK (section IN ('frame', 'pathogenic', 'likely_pathogenic', 'vus', 'benign', 'likely_benign', 'negative')),
    language        TEXT        NOT NULL CHECK (language = 'en'),
    version         INTEGER     NOT NULL CHECK (version > 0),
    body            JSONB       NOT NULL,
    body_sha256     TEXT        NOT NULL CHECK (body_sha256 ~ '^[0-9a-f]{64}$'),
    status          TEXT        NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'retired')),
    created_by      UUID        NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL,
    approved_by     UUID,
    approved_at     TIMESTAMPTZ,
    retired_by      UUID,
    retired_at      TIMESTAMPTZ,

    CONSTRAINT fk_patient_report_template_org FOREIGN KEY (org_id) REFERENCES organisations (org_id),
    CONSTRAINT fk_patient_report_template_creator FOREIGN KEY (org_id, created_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_patient_report_template_approver FOREIGN KEY (org_id, approved_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_patient_report_template_retirer FOREIGN KEY (org_id, retired_by) REFERENCES users (org_id, user_id),
    CONSTRAINT patient_report_template_two_people CHECK (approved_by IS NULL OR approved_by <> created_by),
    CONSTRAINT patient_report_template_approval_complete CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
    CONSTRAINT patient_report_template_approved_has_approver CHECK (status <> 'approved' OR approved_by IS NOT NULL),
    CONSTRAINT patient_report_template_retirement_complete
        CHECK ((status = 'retired') = (retired_at IS NOT NULL) AND (retired_at IS NULL) = (retired_by IS NULL)),
    CONSTRAINT uk_patient_report_template_version UNIQUE (org_id, section, language, version),
    CONSTRAINT uk_patient_report_template_org_id UNIQUE (org_id, id)
);

CREATE UNIQUE INDEX uk_patient_report_template_one_approved
    ON patient_report_templates (org_id, section, language) WHERE status = 'approved';

CREATE TABLE patient_reports (
    org_id              UUID        NOT NULL,
    id                  UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    report_id           UUID        NOT NULL,
    version             INTEGER     NOT NULL CHECK (version > 0),
    status              TEXT        NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved', 'withdrawn', 'superseded')),

    -- the clinical report's own seal, and what the patient report will print (fixed at preparation, never updated)
    content_hash        TEXT        NOT NULL,
    content             JSONB       NOT NULL,
    content_sha256      TEXT        NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    templates           JSONB       NOT NULL,
    prepared_by         UUID        NOT NULL,
    prepared_at         TIMESTAMPTZ NOT NULL,

    approved_by         UUID,
    approved_at         TIMESTAMPTZ,
    signer              JSONB,
    store_id            TEXT,
    lock_mode           TEXT        CHECK (lock_mode IN ('GOVERNANCE', 'COMPLIANCE')),
    pdf_key             TEXT,
    pdf_version_id      TEXT,
    pdf_size            BIGINT      CHECK (pdf_size > 0),
    pdf_sha256          TEXT        CHECK (pdf_sha256 ~ '^[0-9a-f]{64}$'),
    renderer_version    TEXT,

    withdrawn_by        UUID,
    withdrawn_at        TIMESTAMPTZ,
    withdraw_reason     TEXT,

    tombstoned_at       TIMESTAMPTZ,
    tombstoned_by       UUID,

    CONSTRAINT uk_patient_report_org_id UNIQUE (org_id, id),
    CONSTRAINT fk_patient_report_report FOREIGN KEY (org_id, report_id) REFERENCES reports (org_id, id),
    CONSTRAINT fk_patient_report_preparer FOREIGN KEY (org_id, prepared_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_patient_report_approver FOREIGN KEY (org_id, approved_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_patient_report_withdrawer FOREIGN KEY (org_id, withdrawn_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_patient_report_tombstoner FOREIGN KEY (org_id, tombstoned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT patient_report_signed_exactly_when_approved CHECK (
        (status IN ('approved', 'withdrawn'))
            = (approved_by IS NOT NULL AND approved_at IS NOT NULL AND signer IS NOT NULL AND store_id IS NOT NULL
               AND lock_mode IS NOT NULL AND pdf_key IS NOT NULL AND pdf_version_id IS NOT NULL AND pdf_size IS NOT NULL
               AND pdf_sha256 IS NOT NULL AND renderer_version IS NOT NULL)
    ),
    CONSTRAINT patient_report_withdrawal_complete CHECK (
        (status = 'withdrawn') = (withdrawn_by IS NOT NULL AND withdrawn_at IS NOT NULL AND withdraw_reason IS NOT NULL)
    ),
    CONSTRAINT patient_report_tombstone_complete CHECK ((tombstoned_at IS NULL) = (tombstoned_by IS NULL)),
    CONSTRAINT uk_patient_report_version UNIQUE (org_id, report_id, version)
);

CREATE UNIQUE INDEX uk_patient_report_one_approved ON patient_reports (org_id, report_id) WHERE status = 'approved';
CREATE UNIQUE INDEX uk_patient_report_one_draft ON patient_reports (org_id, report_id) WHERE status = 'draft';

-- The request and background roles (identical, as on every table) create rows and may change only the columns that record a later decision: never the wording of a template,
-- never what a patient report prints. Nothing is deleted. The retention role only tombstones.
REVOKE ALL ON patient_report_templates, patient_reports FROM PUBLIC;
GRANT SELECT, INSERT ON patient_report_templates, patient_reports TO clinical_web, clinical_worker;
GRANT UPDATE (status, approved_by, approved_at, retired_by, retired_at) ON patient_report_templates TO clinical_web, clinical_worker;
GRANT UPDATE (status, approved_by, approved_at, signer, store_id, lock_mode, pdf_key, pdf_version_id, pdf_size, pdf_sha256,
              renderer_version, withdrawn_by, withdrawn_at, withdraw_reason) ON patient_reports TO clinical_web, clinical_worker;
GRANT SELECT ON patient_reports TO clinical_retention;
GRANT UPDATE (tombstoned_at, tombstoned_by) ON patient_reports TO clinical_retention;

ALTER TABLE patient_report_templates ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_bound ON patient_report_templates FOR ALL TO clinical_web, clinical_worker
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));
CREATE POLICY auth_all ON patient_report_templates FOR ALL TO clinical_auth USING (true) WITH CHECK (true);
CREATE POLICY tenant_bound_retention ON patient_report_templates FOR ALL TO clinical_retention
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));

ALTER TABLE patient_reports ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_bound ON patient_reports FOR ALL TO clinical_web, clinical_worker
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));
CREATE POLICY auth_all ON patient_reports FOR ALL TO clinical_auth USING (true) WITH CHECK (true);
CREATE POLICY tenant_bound_retention ON patient_reports FOR ALL TO clinical_retention
    USING (org_id = (SELECT public.bound_tenant())) WITH CHECK (org_id = (SELECT public.bound_tenant()));
