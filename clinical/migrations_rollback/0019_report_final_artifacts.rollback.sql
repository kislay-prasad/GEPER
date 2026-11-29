-- ROLLBACK of 0019_report_final_artifacts.sql. Drops the table of final-artefact REFERENCES (keys, version ids, sizes and SHA-256 hashes).
-- It does NOT and CANNOT delete the objects in the object store: they stay there, locked, and become unreferenced. Export the table first
-- (\copy ... or pg_dump -t report_final_artifacts) if any rows exist, because without it the keys and version ids needed to find and
-- verify the stored objects are gone.
DROP TABLE IF EXISTS report_final_artifacts;
