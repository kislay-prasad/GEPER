-- ROLLBACK of 0027_patient_report_provenance.sql. Drops the verification and synthetic records and the approval's provenance
-- stamp. Export first (pg_dump -t record_provenance -t patient_reports) if any rows exist. The previous application release does
-- not read either; this release refuses to approve or serve patient reports without them.
ALTER TABLE patient_reports DROP COLUMN IF EXISTS data_provenance;
DROP TABLE IF EXISTS record_provenance;
