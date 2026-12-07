-- ROLLBACK of 0026_patient_facing_reports.sql. Drops the patient-report wording templates and the records of the patient reports
-- (their content, approvals and object references). The clinical report and its stored files are not touched. It does NOT and
-- CANNOT delete patient-report PDFs from the object store: they stay there, locked, and become unreferenced. Export both tables
-- first (pg_dump -t patient_reports -t patient_report_templates) if any rows exist: they are the record of what patients were given.
DROP TABLE IF EXISTS patient_reports;
DROP TABLE IF EXISTS patient_report_templates;
