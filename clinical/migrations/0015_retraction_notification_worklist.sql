-- clinical/migrations/0015_retraction_notification_worklist.sql
-- ──────────────────────────────────────────────────────────────
-- RPT-11 (founder decision): a TRACKED NOTIFICATION WORKLIST for retractions: delivery, acknowledgement and completion.
--
-- `retraction_notifications` (migration 0003, ruling E6) already records the DEBT: one row per consumer that received a
-- retracted report, status 'notification_owed', append-only. Nothing could ever record that the debt was acted on. This adds
-- the missing half as a separate APPEND-ONLY EVENT table, so the debt rows stay exactly as they were and the CHECK that pins
-- their status to one value is not widened:
--
--   delivered     the notice reached the consumer
--   acknowledged  the consumer confirmed it
--   completed     the consumer's corrective action is done
--
-- At most one event of each kind per debt (uk_retraction_notification_event_once); the order delivered -> acknowledged ->
-- completed is enforced by the application (a row constraint cannot see the sibling rows). The worklist is "debts whose
-- `completed` event does not exist yet". NO existing object is changed, so the rollback is one DROP TABLE.
--
-- MIGRATION-ASSERT: to_regclass('retraction_notification_events') IS NOT NULL
-- MIGRATION-ASSERT: to_regclass('idx_retraction_notification_events_org_notification') IS NOT NULL

CREATE TABLE retraction_notification_events (
    org_id            UUID        NOT NULL,
    id                UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    notification_id   UUID        NOT NULL,

    event             TEXT        NOT NULL CHECK (event IN ('delivered', 'acknowledged', 'completed')),
    note              TEXT,
    actor_id          UUID        NOT NULL,
    recorded_at       TIMESTAMPTZ NOT NULL,

    tombstoned_at     TIMESTAMPTZ,
    tombstoned_by     UUID,

    CONSTRAINT fk_retraction_notification_event_notification
        FOREIGN KEY (org_id, notification_id) REFERENCES retraction_notifications (org_id, id),
    CONSTRAINT fk_retraction_notification_event_actor
        FOREIGN KEY (org_id, actor_id) REFERENCES users (org_id, user_id),
    CONSTRAINT fk_retraction_notification_event_tombstoner
        FOREIGN KEY (org_id, tombstoned_by) REFERENCES users (org_id, user_id),
    CONSTRAINT retraction_notification_event_tombstone_complete CHECK ((tombstoned_at IS NULL) = (tombstoned_by IS NULL)),
    CONSTRAINT uk_retraction_notification_event_once UNIQUE (org_id, notification_id, event),
    CONSTRAINT uk_retraction_notification_event_org_id UNIQUE (org_id, id)
);

CREATE INDEX idx_retraction_notification_events_org_notification
    ON retraction_notification_events (org_id, notification_id);

REVOKE ALL ON retraction_notification_events FROM PUBLIC;
GRANT  SELECT, INSERT ON retraction_notification_events TO clinical_app;
REVOKE UPDATE, DELETE ON retraction_notification_events FROM clinical_app;
GRANT  SELECT ON retraction_notification_events TO clinical_retention;
GRANT  UPDATE (tombstoned_at, tombstoned_by) ON retraction_notification_events TO clinical_retention;
