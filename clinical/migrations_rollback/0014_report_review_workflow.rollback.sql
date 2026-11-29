-- ROLLBACK of 0014_report_review_workflow.sql. Drops the two tables it created. DESTROYS any rows they hold (acknowledgements,
-- resolutions and report returns): export them first if any exist (see the runbook). Run in ONE transaction, then delete the
-- schema_migrations row (the runbook gives the statement).
DROP TABLE IF EXISTS claim_resolutions;
DROP TABLE IF EXISTS report_returns;
