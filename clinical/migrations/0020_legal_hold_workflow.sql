-- clinical/migrations/0020_legal_hold_workflow.sql
-- ─────────────────────────────────────────────────
-- D-07 (founder decision): an AUDITABLE LEGAL-HOLD WORKFLOW over the final signed artefacts. Authorised hospital Legal and Privacy personnel
-- place holds; RELEASE REQUIRES AUTHORISED REVIEW. A hold prevents retention from tombstoning the report and is mirrored as a legal
-- hold on the stored object versions (clinical/artifact_store.py), so neither the database retention path nor the object store lets an
-- affected artefact be deleted until the hold is properly released.
--
-- THE LIFECYCLE (an append-only event log; status is derived, never stored, exactly like retraction_review_events):
--     placed -> release_requested -> released
--                    \-> release_declined -> release_requested ...
--   placed            who placed it, the REASON and the SCOPE, an optional matter reference, and when
--   release_requested who asked for release, the release reason, and when
--   released          who AUTHORISED the release (a DIFFERENT person from the requester), their reason, and when
--   release_declined  the reviewer's refusal and reason; the hold stays in force
-- Every transition is checked by the database itself (trigger below), not only by the application: the actor must hold the new
-- role 'Legal and Privacy', must be the session's own actor, the order must be respected, and the authoriser can never be the requester.
--
-- THE ROLE. 'Legal and Privacy' is added to the role vocabulary. It is held by a person the hospital designates; nothing in this
-- software decides who that is, and no hospital Legal or Privacy approval of this workflow is claimed.
--
-- SCOPE, as built: a hold is placed on ONE REPORT (and so on that report's final signed artefacts). A patient-wide or matter-wide hold
-- is expressed by placing one hold per affected report, with the matter reference in `reference`. This is stated rather than hidden.
--
-- No statutory requirement is invented or encoded here.
--
-- MIGRATION-ASSERT: to_regclass('report_legal_hold_events') IS NOT NULL
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'report_legal_hold_events', 'UPDATE')
-- MIGRATION-ASSERT: NOT has_table_privilege('clinical_app', 'report_legal_hold_events', 'DELETE')
-- MIGRATION-ASSERT: pg_get_constraintdef((SELECT oid FROM pg_constraint WHERE conname = 'role_assignments_role_known')) LIKE '%Legal and Privacy%'

ALTER TABLE role_assignments DROP CONSTRAINT role_assignments_role_known;
ALTER TABLE role_assignments ADD CONSTRAINT role_assignments_role_known CHECK (
    role IN ('Orderer', 'Lab technician', 'Interpreter',
             'Approver', 'Administrator', 'Auditor', 'System', 'Legal and Privacy')
);

CREATE TABLE report_legal_hold_events (
    org_id        UUID        NOT NULL,
    id            UUID        PRIMARY KEY NOT NULL DEFAULT gen_random_uuid(),
    hold_id       UUID        NOT NULL,
    report_id     UUID        NOT NULL,
    event         TEXT        NOT NULL CHECK (event IN ('placed', 'release_requested', 'release_declined', 'released')),
    actor_id      UUID        NOT NULL,
    recorded_at   TIMESTAMPTZ NOT NULL,
    reason        TEXT        NOT NULL CHECK (btrim(reason) <> ''),
    scope         TEXT,
    reference     TEXT,

    CONSTRAINT report_legal_hold_scope_on_placement CHECK (
        event <> 'placed' OR (scope IS NOT NULL AND btrim(scope) <> '')
    ),
    CONSTRAINT fk_report_legal_hold_report
        FOREIGN KEY (org_id, report_id) REFERENCES reports (org_id, id),
    CONSTRAINT fk_report_legal_hold_actor
        FOREIGN KEY (org_id, actor_id) REFERENCES users (org_id, user_id),
    CONSTRAINT uk_report_legal_hold_org_id UNIQUE (org_id, id)
);
CREATE UNIQUE INDEX report_legal_hold_placed_once ON report_legal_hold_events (org_id, hold_id) WHERE event = 'placed';
CREATE UNIQUE INDEX report_legal_hold_released_once ON report_legal_hold_events (org_id, hold_id) WHERE event = 'released';
CREATE INDEX report_legal_hold_by_report ON report_legal_hold_events (org_id, report_id, recorded_at);

CREATE OR REPLACE FUNCTION public.legal_hold_event_guard() RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    last_event     TEXT;
    requester      UUID;
    placed_report  UUID;
BEGIN
    IF public.actor_context() IS DISTINCT FROM NEW.actor_id THEN
        RAISE EXCEPTION 'legal hold: actor context is missing or does not match the actor (defence in depth; not a security boundary)';
    END IF;
    IF NOT public.actor_holds_role(NEW.org_id, NEW.actor_id, 'Legal and Privacy') THEN
        RAISE EXCEPTION 'legal hold: only a person holding the Legal and Privacy role may place, request release of, review or release a hold';
    END IF;

    IF NEW.event = 'placed' THEN
        RETURN NEW;
    END IF;

    SELECT event, report_id INTO last_event, placed_report
      FROM public.report_legal_hold_events
     WHERE org_id = NEW.org_id AND hold_id = NEW.hold_id
     ORDER BY recorded_at DESC,
              CASE event WHEN 'released' THEN 4 WHEN 'release_declined' THEN 3 WHEN 'release_requested' THEN 2 ELSE 1 END DESC,
              id DESC
     LIMIT 1;
    IF last_event IS NULL THEN
        RAISE EXCEPTION 'legal hold: no such hold (a hold must be placed before it can be requested for release)';
    END IF;
    IF placed_report IS DISTINCT FROM NEW.report_id THEN
        RAISE EXCEPTION 'legal hold: the event names a different report from the hold it belongs to';
    END IF;

    IF NEW.event = 'release_requested' THEN
        IF last_event NOT IN ('placed', 'release_declined') THEN
            RAISE EXCEPTION 'legal hold: release can only be requested for a hold that is in force and has no request pending (current: %)', last_event;
        END IF;
    ELSE  -- 'released' or 'release_declined': the authorised REVIEW of a pending request
        IF last_event <> 'release_requested' THEN
            RAISE EXCEPTION 'legal hold: there is no pending release request to review (current: %)', last_event;
        END IF;
        SELECT actor_id INTO requester FROM public.report_legal_hold_events
         WHERE org_id = NEW.org_id AND hold_id = NEW.hold_id AND event = 'release_requested'
         ORDER BY recorded_at DESC, id DESC LIMIT 1;
        IF requester = NEW.actor_id THEN
            RAISE EXCEPTION 'legal hold: release must be reviewed by a different authorised person than the one who requested it';
        END IF;
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER trg_report_legal_hold_guard BEFORE INSERT ON report_legal_hold_events
    FOR EACH ROW EXECUTE FUNCTION public.legal_hold_event_guard();

REVOKE ALL ON report_legal_hold_events FROM PUBLIC;
GRANT  SELECT, INSERT ON report_legal_hold_events TO clinical_app;
REVOKE UPDATE, DELETE ON report_legal_hold_events FROM clinical_app;
-- the retention principal must be able to READ the holds (it refuses to tombstone a held report); it can write nothing here
GRANT  SELECT ON report_legal_hold_events TO clinical_retention;
