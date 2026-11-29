-- clinical/migrations/0019_report_final_artifacts.sql
-- ────────────────────────────────────────────────────
-- RPT-01 + D-07 (founder decisions): the FINAL signed report (the signed results JSON and the full and short PDFs) is generated
-- SERVER-SIDE after sign-off and stored in IMMUTABLE, VERSIONED OBJECT STORAGE WITH OBJECT LOCK. THIS TABLE HOLDS NO BYTES. It holds,
-- for each of the three files, the SHA-256 and size the server computed, and the object reference (key and version id) needed to fetch
-- exactly those bytes again, plus the identity of the store and the lock mode the objects were written with.
--
-- HISTORY. An earlier form of this migration stored the bytes as `bytea` here. That was never the approved architecture (D-07), and it
-- had never been released: it was untracked in version control, in no commit, tag or branch, and had been applied only to disposable
-- scratch databases. It has therefore been REVISED IN PLACE (no forward migration is needed); anything that already applied the earlier
-- form to a scratch database must be rebuilt. If it HAD been applied in any shared environment this file must not be rewritten and a
-- forward migration would be required instead.
--
-- TWO DISTINCT INTEGRITY RECORDS, both kept, never conflated:
--   * `document_sha256`   the canonical content hash of the report BEFORE sign-off (clinical/report_binding.py), verified before
--                         the sign-off was accepted and recomputed from the stored document when the report was rendered
--   * `*_sha256`          the hashes of the FINAL files: the signed results JSON and the full and short PDFs, which embed the
--                         approval stamp and so cannot exist before approval
-- `content_hash` is the report's own seal (reports.content_hash, over the run document and the reviewer claims) at render time.
--
-- WHAT THE DATABASE NO LONGER CAN ENFORCE: the earlier `CHECK (sha256(bytes) = hash)` cannot exist, because PostgreSQL does not hold
-- the bytes. The invariant becomes: verified on WRITE (the object is read back by version id and re-hashed before this row exists),
-- verified on every READ and before every RELEASE, and checked by a reconciler. This row is only ever inserted AFTER the objects are
-- stored and verified, so a committed row never references missing or wrong bytes; an object with no row is a harmless orphan.
--
-- One row per report (uk_report_final_once), INSERT only for the application; retention may only tombstone. There is no delete
-- permission on the table or in the store interface (clinical/artifact_store.py has no delete method).
--
-- MIGRATION-ASSERT: to_regclass('report_final_artifacts') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('uk_report_final_once') IS NOT NULL
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'report_final_artifacts', 'UPDATE')
-- MIGRATION-ASSERT: NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'report_final_artifacts' AND column_name IN ('full_pdf', 'short_pdf', 'results_json'))

CREATE TABLE report_final_artifacts (
    org_id                      UUID        NOT NULL,
    id                          UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    report_id                   UUID        NOT NULL,

    document_sha256             TEXT        NOT NULL CHECK (document_sha256 ~ '^[0-9a-f]{64}$'),
    content_hash                TEXT        NOT NULL,

    -- where the objects live: a provider-independent store identity (for example 's3:bucket/prefix'), and what the objects were
    -- written with. The lock mode is a recorded FACT about these objects, not a setting this table controls.
    store_id                    TEXT        NOT NULL CHECK (btrim(store_id) <> ''),
    lock_mode                   TEXT        NOT NULL CHECK (lock_mode IN ('GOVERNANCE', 'COMPLIANCE')),
    retain_until_initial        TIMESTAMPTZ NOT NULL,

    results_json_key            TEXT        NOT NULL CHECK (btrim(results_json_key) <> ''),
    results_json_version_id     TEXT        NOT NULL CHECK (btrim(results_json_version_id) <> ''),
    results_json_size           BIGINT      NOT NULL CHECK (results_json_size > 0),
    results_json_sha256         TEXT        NOT NULL CHECK (results_json_sha256 ~ '^[0-9a-f]{64}$'),

    full_pdf_key                TEXT        NOT NULL CHECK (btrim(full_pdf_key) <> ''),
    full_pdf_version_id         TEXT        NOT NULL CHECK (btrim(full_pdf_version_id) <> ''),
    full_pdf_size               BIGINT      NOT NULL CHECK (full_pdf_size > 0),
    full_pdf_sha256             TEXT        NOT NULL CHECK (full_pdf_sha256 ~ '^[0-9a-f]{64}$'),

    short_pdf_key               TEXT        NOT NULL CHECK (btrim(short_pdf_key) <> ''),
    short_pdf_version_id        TEXT        NOT NULL CHECK (btrim(short_pdf_version_id) <> ''),
    short_pdf_size              BIGINT      NOT NULL CHECK (short_pdf_size > 0),
    short_pdf_sha256            TEXT        NOT NULL CHECK (short_pdf_sha256 ~ '^[0-9a-f]{64}$'),

    renderer_version            TEXT        NOT NULL,
    rendered_by                 UUID        NOT NULL,
    rendered_at                 TIMESTAMPTZ NOT NULL,
    -- when the three objects were read back from the store and their hashes matched what was rendered (the write-time verification)
    verified_at                 TIMESTAMPTZ NOT NULL,

    tombstoned_at               TIMESTAMPTZ,
    tombstoned_by               UUID,

    CONSTRAINT fk_report_final_report
        FOREIGN KEY (org_id, report_id) REFERENCES reports (org_id, id),
    CONSTRAINT fk_report_final_actor
        FOREIGN KEY (org_id, rendered_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_report_final_tombstoner
        FOREIGN KEY (org_id, tombstoned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT report_final_three_distinct_objects CHECK (
        results_json_key <> full_pdf_key AND full_pdf_key <> short_pdf_key AND results_json_key <> short_pdf_key
    ),
    CONSTRAINT report_final_tombstone_complete CHECK ((tombstoned_at IS NULL) = (tombstoned_by IS NULL)),
    CONSTRAINT uk_report_final_once UNIQUE (org_id, report_id),
    CONSTRAINT uk_report_final_org_id UNIQUE (org_id, id)
);

REVOKE ALL ON report_final_artifacts FROM PUBLIC;
GRANT  SELECT, INSERT ON report_final_artifacts TO clinical_app;
REVOKE UPDATE, DELETE ON report_final_artifacts FROM clinical_app;
GRANT  SELECT ON report_final_artifacts TO clinical_retention;
GRANT  UPDATE (tombstoned_at, tombstoned_by) ON report_final_artifacts TO clinical_retention;
