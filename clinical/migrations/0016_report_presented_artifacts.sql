-- clinical/migrations/0016_report_presented_artifacts.sql
-- ────────────────────────────────────────────────────────
-- RPT-01 (founder decision): the SERVER-STORED report and the PRESENTED PDF must match exactly, and the server verifies the hash
-- before it accepts a sign-off.
--
-- WHAT IS STORED. One row per signed report: the document hash the server VERIFIED at sign-off (`document_sha256`, the
-- canonical-form SHA-256 of the report's run document, computed identically by the server and by the sign-off tool), and the
-- SHA-256 of each file the tool then PRESENTED: the signed results JSON and the full and short PDFs. The row is written once
-- (uk_report_presented_once) and never changed (append-only), so "the PDF the clinician was shown" is something the server
-- can later be asked about (`DataAccess.verify_presented_artifacts`) instead of something a local file system alone knows.
--
-- WHAT THIS DOES NOT CLAIM. A PDF's bytes embed the approval stamp, so the server cannot compute a PDF hash BEFORE approval;
-- the pre-approval check is therefore on the DOCUMENT the PDFs are rendered from (the application refuses an approval whose
-- presented document hash differs from the server's own), and the PDF hashes are recorded immediately after publication.
--
-- ADDITIVE ONLY: one new table, no existing object touched. Rollback is one DROP TABLE.
--
-- MIGRATION-ASSERT: to_regclass('report_presented_artifacts') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('idx_report_presented_artifacts_org_report') IS NOT NULL

CREATE TABLE report_presented_artifacts (
    org_id              UUID        NOT NULL,
    id                  UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    report_id           UUID        NOT NULL,

    document_sha256     VARCHAR(64) NOT NULL CHECK (document_sha256 ~ '^[0-9a-f]{64}$'),
    results_json_sha256 VARCHAR(64) NOT NULL CHECK (results_json_sha256 ~ '^[0-9a-f]{64}$'),
    full_pdf_sha256     VARCHAR(64) NOT NULL CHECK (full_pdf_sha256 ~ '^[0-9a-f]{64}$'),
    short_pdf_sha256    VARCHAR(64) NOT NULL CHECK (short_pdf_sha256 ~ '^[0-9a-f]{64}$'),

    recorded_at         TIMESTAMPTZ NOT NULL,
    recorded_by         UUID        NOT NULL,

    tombstoned_at       TIMESTAMPTZ,
    tombstoned_by       UUID,

    CONSTRAINT fk_report_presented_report
        FOREIGN KEY (org_id, report_id) REFERENCES reports (org_id, id),
    CONSTRAINT fk_report_presented_actor
        FOREIGN KEY (org_id, recorded_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_report_presented_tombstoner
        FOREIGN KEY (org_id, tombstoned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT report_presented_tombstone_complete CHECK ((tombstoned_at IS NULL) = (tombstoned_by IS NULL)),
    CONSTRAINT uk_report_presented_once UNIQUE (org_id, report_id),
    CONSTRAINT uk_report_presented_org_id UNIQUE (org_id, id)
);

CREATE INDEX idx_report_presented_artifacts_org_report ON report_presented_artifacts (org_id, report_id);

REVOKE ALL ON report_presented_artifacts FROM PUBLIC;
GRANT  SELECT, INSERT ON report_presented_artifacts TO clinical_app;
REVOKE UPDATE, DELETE ON report_presented_artifacts FROM clinical_app;
GRANT  SELECT ON report_presented_artifacts TO clinical_retention;
GRANT  UPDATE (tombstoned_at, tombstoned_by) ON report_presented_artifacts TO clinical_retention;
