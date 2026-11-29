-- clinical/migrations/0014_report_review_workflow.sql
-- ───────────────────────────────────────────────────
-- RPT-06 and RPT-21 (founder decisions). TWO NEW APPEND-ONLY TABLES, NOTHING ELSE.
--
--   RPT-06  An OPEN clinical disagreement blocks approval until it is ACKNOWLEDGED and RESOLVED through the review workflow.
--           `claim_resolutions` records those two acts against a `reviewer_claims` row. The claim itself is never touched
--           (reviewer_claims stays append-only and its rows stay inside the report's content hash); a disagreement is open
--           until its `resolved` row exists. The application refuses `approve` while any 'disagree' claim on the report has
--           no `resolved` row.
--   RPT-21  An Approver can REJECT or RETURN a report to the Interpreter with reasons and required corrections; the revised
--           report is reviewed again; the whole history is kept. `report_returns` records each return (who, when, why, and
--           exactly what must be corrected). `reports.state` already admits 'returned' (CHECK since the baseline) and
--           `enforce_content_immutability()` already allows under_review -> returned -> under_review (it only forbids walking
--           back from approved or released), so NO existing object is changed.
--
-- WHAT THIS FILE DOES NOT DO. It alters no existing table, column, constraint, trigger, function or privilege, and it
-- touches no existing row. It is purely additive, which is what makes its rollback a pair of DROP TABLEs
-- (clinical/migrations_rollback/0014_report_review_workflow.rollback.sql).
--
-- GRANTS follow w122's pattern for append-only evidence tables: clinical_app SELECT and INSERT (no UPDATE, no DELETE);
-- clinical_retention SELECT, plus UPDATE on the two tombstone columns only, because the retention cascade stamps these rows
-- with their parent exactly as it does for report_retractions.
--
-- MIGRATION-ASSERT: to_regclass('claim_resolutions') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('report_returns') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('idx_claim_resolutions_org_claim') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('idx_report_returns_org_report') IS NOT NULL

CREATE TABLE claim_resolutions (
    org_id          UUID        NOT NULL,
    id              UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    claim_id        UUID        NOT NULL,

    -- 'acknowledged': the reviewer has READ the disagreement. 'resolved': the disagreement has been dealt with. At most one of
    -- each per claim (uk_claim_resolution_once); resolving requires a prior acknowledgement, which the application enforces
    -- (a row constraint cannot see the sibling row).
    action          TEXT        NOT NULL CHECK (action IN ('acknowledged', 'resolved')),

    -- How a disagreement was resolved. Present exactly when action = 'resolved'.
    --   claim_upheld     the reviewer accepts the disagreement (the report is to follow it)
    --   claim_rejected   the reviewer does not accept it, with the reason in `note`
    --   claim_withdrawn  the author no longer maintains it
    outcome         TEXT        CHECK (outcome IN ('claim_upheld', 'claim_rejected', 'claim_withdrawn')),

    note            TEXT        NOT NULL,
    actor_id        UUID        NOT NULL,
    recorded_at     TIMESTAMPTZ NOT NULL,

    tombstoned_at   TIMESTAMPTZ,
    tombstoned_by   UUID,

    CONSTRAINT fk_claim_resolution_claim
        FOREIGN KEY (org_id, claim_id) REFERENCES reviewer_claims (org_id, id),
    CONSTRAINT fk_claim_resolution_actor
        FOREIGN KEY (org_id, actor_id) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_claim_resolution_tombstoner
        FOREIGN KEY (org_id, tombstoned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT claim_resolution_outcome_matches_action CHECK ((action = 'resolved') = (outcome IS NOT NULL)),
    CONSTRAINT claim_resolution_tombstone_complete CHECK ((tombstoned_at IS NULL) = (tombstoned_by IS NULL)),
    CONSTRAINT uk_claim_resolution_once UNIQUE (org_id, claim_id, action),
    CONSTRAINT uk_claim_resolution_org_id UNIQUE (org_id, id)
);

CREATE INDEX idx_claim_resolutions_org_claim ON claim_resolutions (org_id, claim_id);

CREATE TABLE report_returns (
    org_id                UUID        NOT NULL,
    id                    UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    report_id             UUID        NOT NULL,

    returned_at           TIMESTAMPTZ NOT NULL,
    returned_by           UUID        NOT NULL,

    -- WHY the report is not acceptable, and WHAT exactly must be corrected: two separate NOT NULL columns, so a return can
    -- never be recorded with a bare "no".
    reason                TEXT        NOT NULL,
    required_corrections  TEXT        NOT NULL,

    tombstoned_at         TIMESTAMPTZ,
    tombstoned_by         UUID,

    CONSTRAINT fk_report_return_report
        FOREIGN KEY (org_id, report_id) REFERENCES reports (org_id, id),
    CONSTRAINT fk_report_return_actor
        FOREIGN KEY (org_id, returned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_report_return_tombstoner
        FOREIGN KEY (org_id, tombstoned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT report_return_tombstone_complete CHECK ((tombstoned_at IS NULL) = (tombstoned_by IS NULL)),
    CONSTRAINT uk_report_return_org_id UNIQUE (org_id, id)
);

CREATE INDEX idx_report_returns_org_report ON report_returns (org_id, report_id, returned_at);

REVOKE ALL ON claim_resolutions, report_returns FROM PUBLIC;
GRANT  SELECT, INSERT ON claim_resolutions, report_returns TO clinical_app;
REVOKE UPDATE, DELETE ON claim_resolutions, report_returns FROM clinical_app;
GRANT  SELECT ON claim_resolutions, report_returns TO clinical_retention;
GRANT  UPDATE (tombstoned_at, tombstoned_by) ON claim_resolutions, report_returns TO clinical_retention;
