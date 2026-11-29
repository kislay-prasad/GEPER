-- ROLLBACK of 0018_retraction_clinical_review.sql. Drops the review event table (its indexes go with it). DESTROYS every
-- recorded assignment and completed clinical review: export them first if any exist.
DROP TABLE IF EXISTS retraction_review_events;
