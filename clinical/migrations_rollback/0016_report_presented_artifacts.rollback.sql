-- ROLLBACK of 0016_report_presented_artifacts.sql. Drops the table. DESTROYS the recorded presented-artifact hashes: export them
-- first if any exist.
DROP TABLE IF EXISTS report_presented_artifacts;
