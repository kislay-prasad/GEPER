-- clinical/migrations/0018_retraction_clinical_review.sql
-- ────────────────────────────────────────────────────────
-- RPT-04 (founder decision): a FORMAL, TRACKED POST-RETRACTION CLINICAL REVIEW. The retraction itself stays immediate and
-- is never delayed by this (it is written first, by `retract_report`, exactly as before); the review is a SEPARATE stage that
-- happens after it. Notification delivery or acknowledgement (migration 0015) is not a clinical review and is not counted as
-- one.
--
-- One APPEND-ONLY event table. A review's whole life is its events, so the completion history is the table itself:
--
--   opened      written in the same transaction as the retraction: a review is now owed
--   assigned    a reviewer was named (assignee_id). May recur (re-assignment); every assignment is kept
--   completed   the assigned reviewer recorded an outcome and notes. At most once per retraction
--
-- STATUS is derived, never stored, so it cannot drift: no event or only `opened` = pending_assignment, last event `assigned`
-- = assigned, `completed` exists = completed. The reviewer's identity is `actor_id` of the `completed` event; the review
-- timestamp is its `recorded_at`; the assigned reviewer is the `assignee_id` of the latest `assigned` event. Retractions made
-- before this migration have no events and read as pending_assignment (a review is owed for them too).
--
-- Rules the database itself enforces: the shape of each event (an assignee exactly for `assigned`; an outcome and non-blank
-- notes exactly for `completed`), one `opened` and one `completed` per retraction, append-only for the application, composite
-- foreign keys that keep every row inside its organisation. Rules the application enforces (a row constraint cannot see
-- sibling rows): the assignee holds the Approver role and is not the person who retracted; only the current assignee completes.
--
-- NO existing object is changed, so the rollback is one DROP TABLE.
--
-- MIGRATION-ASSERT: to_regclass('retraction_review_events') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('idx_retraction_review_events_org_retraction') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('uk_retraction_review_completed_once') IS NOT NULL
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'retraction_review_events', 'UPDATE')

CREATE TABLE retraction_review_events (
    org_id            UUID        NOT NULL,
    id                UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    retraction_id     UUID        NOT NULL,

    event             TEXT        NOT NULL CHECK (event IN ('opened', 'assigned', 'completed')),
    assignee_id       UUID,
    outcome           TEXT        CHECK (outcome IN ('confirmed', 'confirmed_with_follow_up', 'not_confirmed')),
    note              TEXT,
    actor_id          UUID        NOT NULL,
    recorded_at       TIMESTAMPTZ NOT NULL,

    tombstoned_at     TIMESTAMPTZ,
    tombstoned_by     UUID,

    CONSTRAINT fk_retraction_review_retraction
        FOREIGN KEY (org_id, retraction_id) REFERENCES report_retractions (org_id, id),
    CONSTRAINT fk_retraction_review_actor
        FOREIGN KEY (org_id, actor_id) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_retraction_review_assignee
        FOREIGN KEY (org_id, assignee_id) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_retraction_review_tombstoner
        FOREIGN KEY (org_id, tombstoned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT retraction_review_assignee_iff_assigned CHECK ((event = 'assigned') = (assignee_id IS NOT NULL)),
    CONSTRAINT retraction_review_outcome_iff_completed CHECK ((event = 'completed') = (outcome IS NOT NULL)),
    CONSTRAINT retraction_review_completion_has_notes
        CHECK (event <> 'completed' OR (note IS NOT NULL AND btrim(note) <> '')),
    CONSTRAINT retraction_review_tombstone_complete CHECK ((tombstoned_at IS NULL) = (tombstoned_by IS NULL)),
    CONSTRAINT uk_retraction_review_event_org_id UNIQUE (org_id, id)
);

CREATE UNIQUE INDEX uk_retraction_review_opened_once
    ON retraction_review_events (org_id, retraction_id) WHERE event = 'opened';
CREATE UNIQUE INDEX uk_retraction_review_completed_once
    ON retraction_review_events (org_id, retraction_id) WHERE event = 'completed';
CREATE INDEX idx_retraction_review_events_org_retraction
    ON retraction_review_events (org_id, retraction_id, recorded_at);

REVOKE ALL ON retraction_review_events FROM PUBLIC;
GRANT  SELECT, INSERT ON retraction_review_events TO clinical_app;
REVOKE UPDATE, DELETE ON retraction_review_events FROM clinical_app;
GRANT  SELECT ON retraction_review_events TO clinical_retention;
GRANT  UPDATE (tombstoned_at, tombstoned_by) ON retraction_review_events TO clinical_retention;
