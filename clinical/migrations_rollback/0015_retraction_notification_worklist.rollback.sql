-- ROLLBACK of 0015_retraction_notification_worklist.sql. Drops the event table. DESTROYS recorded delivery / acknowledgement /
-- completion events: export them first if any exist.
DROP TABLE IF EXISTS retraction_notification_events;
