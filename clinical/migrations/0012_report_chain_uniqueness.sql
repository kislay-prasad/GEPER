-- clinical/migrations/0012_report_chain_uniqueness.sql
-- ────────────────────────────────────────────────────
-- DBP-11. ONE RETRACTION PER REPORT, ONE FIRST AMENDMENT PER ORIGINAL, ONE
-- SUCCESSOR PER AMENDMENT -- AND THE DATABASE IS WHAT SAYS SO.
--
-- THE GAP. `DataAccess.retract_report` reads "is this report already
-- retracted?" with a plain SELECT (`_read_retraction_row`) and then INSERTs;
-- `DataAccess.create_amendment` reads "which amendment of this original is
-- current?" with a plain SELECT and then INSERTs a row naming it in
-- `supersedes_amendment_id`. Neither takes a row lock, and neither table had a
-- unique key that could stop the second writer: `idx_retraction_org_report` and
-- `idx_amendment_org_original` are plain indexes. Two concurrent callers both
-- read "none" (or both read the same current amendment) and both insert. Both
-- tables are append-only for `clinical_app`, so a duplicate retraction or a
-- forked amendment chain can never be removed again, and the readers fail
-- closed on it (`_read_retracted` raises BrokenRevisionRecordError on a report
-- carrying two retractions), so the damage is a report that can no longer be
-- rendered. Only a unique index is evaluated under the insert's own lock, which
-- is why only a unique index closes this.
--
-- SINCE THIS WAS DESIGNED, `retract_report` AND `create_amendment` ALSO TAKE THE REPORT ROW'S LOCK (SELECT ... FOR NO
-- KEY UPDATE) BEFORE THEY READ, so callers that go through them take turns. These indexes are the database-level
-- backstop for any writer that does not (a script, a future code path); the DAO maps a violation of them to the same
-- refusals.
--
-- THE SHAPE. THREE UNIQUE INDEXES, no column, constraint, grant or row touched.
--   * report_retractions_one_per_report
--         UNIQUE (org_id, report_id) on report_retractions
--     FULL, NOT PARTIAL. The reader that refuses a doubled retraction counts
--     every row for the report, tombstoned or not, so the key must too: a
--     `WHERE tombstoned_at IS NULL` predicate would admit a second retraction
--     beside a tombstoned first one, which is exactly what that reader refuses.
--     E5 (retraction is not reversible, no second retraction) is the ruling.
--   * amendments_one_successor
--         UNIQUE (org_id, supersedes_amendment_id) WHERE supersedes_amendment_id IS NOT NULL
--     An amendment may be superseded by at most one other amendment. This is
--     what makes "the amendment nothing supersedes" -- the chain's head, which
--     `create_amendment` derives by query -- single-valued and the chain
--     linear. The partial predicate is the only way to say it: NULL is the
--     first amendment's value and many originals have one.
--   * amendments_one_first_per_original
--         UNIQUE (org_id, original_report_id) WHERE supersedes_amendment_id IS NULL
--     An original has at most one FIRST amendment (the one that supersedes
--     nothing). Without it, two concurrent FIRST amendments of the same
--     original both read "no current amendment" and both insert NULL, which
--     the index above cannot see because NULLs are never equal in a unique
--     index. Together the two amendment indexes admit exactly one linear chain
--     per original.
--   * NO tombstone predicate on either amendment index, for the same reason as
--     the retraction one: the chain readers and `create_amendment`'s own
--     "current amendment" query do not filter tombstones either.
--   * `org_id` first on all three, so every key is tenant-scoped like every
--     other key in this schema.
--
-- WHAT IS DELIBERATELY NOT DONE.
--   * The existing non-unique `idx_retraction_org_report` and
--     `idx_amendment_org_original` are KEPT. Dropping either is destructive,
--     and `0003`'s own header assertion names `idx_retraction_org_report`, so
--     dropping it would turn into permanent `schema_drift` on every /readyz.
--     They are now redundant for lookups; a LATER migration may drop them.
--   * No change to `supersedes_amendment_id` referring to an amendment of the
--     SAME original (`fk_amendment_supersedes` is org-scoped only). The
--     application cannot produce a cross-original link; closing it in the
--     database would need a composite key and is a separate, optional step.
--   * Existing rows are NEVER ALTERED to make this pass. See below.
--
-- EXISTING DATA IS NEVER ALTERED. The three checks below count, per index, the
-- groups that already violate it. If any exist the migration REFUSES with the
-- counts and creates nothing; the file is one transaction. Both tables are
-- append-only, so there is no non-destructive repair, and which duplicate
-- stands is a clinical-governance decision this file does not make. The error
-- text names the condition and the count, never a row; the read-only pre-check
-- queries that name the rows are in the review package, not here.
--
-- LOCKS. `LOCK TABLE ... IN SHARE MODE` first, so the checks and the builds see
-- one state: no writer can add a duplicate between the check and the index. It
-- blocks INSERT/UPDATE/DELETE on those two tables (readers continue) for the
-- length of the migration, which is the build time of three indexes on two
-- tables that hold one row per retraction / amendment -- a handful of rows to a
-- few thousand. CONCURRENTLY is not used: it cannot run inside the transaction
-- this runner wraps every migration in.
-- LOCK WAITS (runner, since 2026-11). The runner waits at most 5 s per attempt for a table lock (--ddl-lock-timeout),
-- rolls the whole migration back on a timeout, and retries up to 5 times with a growing pause, naming the blocking
-- transactions if it still cannot get the lock. Nothing is applied by a failed attempt; repeating --migrate is safe.
--
-- POST-CONDITIONS, as capabilities rather than names: each asks whether SOME
-- valid, ready, live unique index on the table has exactly these key columns in
-- this order, and the predicate (if any) names the right column test. A later,
-- legitimate replacement of an index (new one first, old one dropped in a later
-- migration) therefore does not read as drift. Read from pg_catalog, never
-- information_schema (privilege-filtered; /readyz runs as the narrowed
-- clinical_app).
--
-- MIGRATION-ASSERT: EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = to_regclass('report_retractions') AND i.indisunique AND i.indisvalid AND i.indisready AND i.indislive AND i.indpred IS NULL AND i.indexprs IS NULL AND i.indnkeyatts = 2 AND (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord) JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum) = ARRAY['org_id', 'report_id'])
-- MIGRATION-ASSERT: EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = to_regclass('amendments') AND i.indisunique AND i.indisvalid AND i.indisready AND i.indislive AND i.indexprs IS NULL AND i.indnkeyatts = 2 AND i.indpred IS NOT NULL AND strpos(pg_get_expr(i.indpred, i.indrelid), 'supersedes_amendment_id IS NOT NULL') > 0 AND (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord) JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum) = ARRAY['org_id', 'supersedes_amendment_id'])
-- MIGRATION-ASSERT: EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = to_regclass('amendments') AND i.indisunique AND i.indisvalid AND i.indisready AND i.indislive AND i.indexprs IS NULL AND i.indnkeyatts = 2 AND i.indpred IS NOT NULL AND strpos(pg_get_expr(i.indpred, i.indrelid), 'supersedes_amendment_id IS NULL') > 0 AND (SELECT array_agg(a.attname::text ORDER BY k.ord) FROM unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord) JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum) = ARRAY['org_id', 'original_report_id'])

LOCK TABLE report_retractions, amendments IN SHARE MODE;

DO $$
DECLARE
    doubled_retractions bigint;
    forked_successors   bigint;
    forked_firsts       bigint;
BEGIN
    SELECT count(*) INTO doubled_retractions
      FROM (
            SELECT org_id, report_id
              FROM report_retractions
             GROUP BY org_id, report_id
            HAVING count(*) > 1
           ) d;

    SELECT count(*) INTO forked_successors
      FROM (
            SELECT org_id, supersedes_amendment_id
              FROM amendments
             WHERE supersedes_amendment_id IS NOT NULL
             GROUP BY org_id, supersedes_amendment_id
            HAVING count(*) > 1
           ) d;

    SELECT count(*) INTO forked_firsts
      FROM (
            SELECT org_id, original_report_id
              FROM amendments
             WHERE supersedes_amendment_id IS NULL
             GROUP BY org_id, original_report_id
            HAVING count(*) > 1
           ) d;

    IF doubled_retractions > 0 OR forked_successors > 0 OR forked_firsts > 0 THEN
        RAISE EXCEPTION
            'migration 0012 refused: % report(s) carry more than one retraction, % amendment(s) have more than one successor, % original report(s) have more than one first amendment; nothing was changed. Report this to the authorised data owner for review: no rows are repaired automatically',
            doubled_retractions, forked_successors, forked_firsts;
    END IF;
END
$$;

CREATE UNIQUE INDEX report_retractions_one_per_report
    ON report_retractions (org_id, report_id);

CREATE UNIQUE INDEX amendments_one_successor
    ON amendments (org_id, supersedes_amendment_id)
    WHERE supersedes_amendment_id IS NOT NULL;

CREATE UNIQUE INDEX amendments_one_first_per_original
    ON amendments (org_id, original_report_id)
    WHERE supersedes_amendment_id IS NULL;
