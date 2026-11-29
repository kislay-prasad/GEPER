-- ROLLBACK of 0020_legal_hold_workflow.sql. Drops the legal-hold event log and the 'Legal and Privacy' role from the vocabulary.
-- DESTROYS THE AUDIT HISTORY OF EVERY LEGAL HOLD (who placed it, why, who released it): export it first
-- (pg_dump -t report_legal_hold_events). Do NOT roll back while any hold is in force: the stored objects would keep their legal-hold
-- flag with no database record of why. Refuses (the constraint re-add fails) while any role_assignments row still names 'Legal and Privacy':
-- revoke and delete those first.
DROP TABLE IF EXISTS report_legal_hold_events;
DROP FUNCTION IF EXISTS public.legal_hold_event_guard();
ALTER TABLE role_assignments DROP CONSTRAINT role_assignments_role_known;
ALTER TABLE role_assignments ADD CONSTRAINT role_assignments_role_known CHECK (
    role IN ('Orderer', 'Lab technician', 'Interpreter', 'Approver', 'Administrator', 'Auditor', 'System')
);
