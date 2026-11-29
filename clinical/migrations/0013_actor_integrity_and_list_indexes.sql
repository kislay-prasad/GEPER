-- clinical/migrations/0013_actor_integrity_and_list_indexes.sql
-- ─────────────────────────────────────────────────────────────
-- DBP-32. WHO-DID-IT COLUMNS NAME A REAL USER OF THE SAME ORGANISATION, THE
-- LAST UNSCOPED CHILD TABLE GETS ITS ORGANISATION, AND THE FOUR LIST/LOOKUP
-- PATHS THAT HAD NO INDEX GET ONE.
--
-- THREE PARTS, ONE TRANSACTION. Nothing is dropped or renamed, no grant is
-- touched, and no existing row is altered except one backfill (part 2).
--
-- ── PART 1: COMPOSITE (org_id, user) FOREIGN KEYS ON THE ACTOR COLUMNS ───────
-- `orders.ordered_by`, `samples.collected_by / received_by / qc_recorded_by`,
-- `consents.recorded_by / withdrawn_by`, `tests.approved_by`,
-- `role_assignments.assigned_by / revoked_by`, `sessions.terminated_by` and
-- `test_genes.added_by` were bare UUIDs. A bug, or a direct write, could name a
-- user that does not exist or one that belongs to ANOTHER organisation, and the
-- database would accept it. Every other actor column in this schema
-- (`created_by`, `tombstoned_by`, `approver_id`, `released_by`, ...) is already
-- a composite FK (org_id, <actor>) -> users (org_id, user_id); this finishes
-- the set in the same shape and with the same target key
-- (`users_org_user_unique`). The nullable ones (withdrawn_by, revoked_by,
-- received_by, qc_recorded_by, terminated_by) are MATCH SIMPLE: a NULL actor is
-- not checked, which is what they already mean.
--
-- DELIBERATELY NOT FOREIGN-KEYED, AND WHY EACH IS NOT AN OVERSIGHT:
--   * `audit_log.user_id` / `org_id` -- no FK on purpose (schema.sql: a failed
--     login against an unknown account is the event most worth recording).
--     This also keeps any future owner-run redaction of audit rows (decision
--     D-11) free of referential entanglement.
--   * `patient_sessions.terminated_by` -- POLYMORPHIC. `terminate_my_patient_
--     session` writes the patient's own `patient_login_id`; the staff-disable
--     path writes a staff `user_id`. No single FK is true of both; a design
--     decision, not an additive constraint.
--   * `exceptions.last_resolved_by` and `exception_events.actor` are TEXT, not
--     UUID. Changing a column type is not additive.
--   * `fastq_sets` has no actor column at all.
-- ONE EXISTING GUARD IS NARROWED BY THIS. `test_w132_logout.py::TestNoSchemaChangeWasNeeded` pinned `terminated_by` as
-- unkeyed on BOTH session tables, because keying it would then have needed a migration to let a patient log out. This file
-- keys the STAFF table only (every writer of `sessions.terminated_by` stores a staff user id) and leaves the polymorphic
-- patient table as that guard wanted; the guard is narrowed to `patient_sessions` accordingly. Leaving `sessions` unkeyed
-- too would drop one constraint from this file and leave the guard as it was.
--
-- ── PART 2: `test_genes.org_id` ──────────────────────────────────────────────
-- `test_genes` was the one catalogue child with no `org_id`: it reached its
-- organisation only through `tests`. The column is added, BACKFILLED from the
-- parent row (every test_genes row has one -- `test_id` is a foreign key), made
-- NOT NULL, and tied to the parent by a composite FK (test_id, org_id) ->
-- tests (test_id, org_id), the same shape migration 0007 gave `orders`. THE
-- APPLICATION MUST WRITE IT: `DataAccess.create_test` inserts test_genes rows
-- and has to supply `org_id` (a one-line change in the same release). An older
-- build running against this schema has that INSERT refused (NOT NULL), inside
-- `create_test`'s own transaction, so nothing is half-written.
--
-- ── PART 3: INDEXES ──────────────────────────────────────────────────────────
--   orders_org_created        orders (org_id, created_at DESC, order_id DESC)
--       `list_orders` orders by created_at DESC, order_id DESC within one org.
--   fastq_sets_org_sample     fastq_sets (org_id, sample_id)
--       the referencing side of fastq_sets_sample_fk (the FK had no index).
--   fastq_sets_org_checksums  fastq_sets (org_id, r1_checksum, r2_checksum)
--       `find_fastq_set_by_checksums`, the idempotency probe. NON-unique: whether
--       the pair should be unique is a ruling nobody has made.
--   audit_org_timestamp       audit_log (org_id, "timestamp", log_id)
--       `read_audit`'s keyset order. The register text says (org_id, timestamp);
--       log_id is added because the cursor and the ORDER BY are (timestamp,
--       log_id). THE SAME INDEX IS NAMED BY DBP-02: whichever migration lands
--       first builds it and the other adopts it, so the name must be agreed once.
-- `list_patients`' ILIKE '%...%' is NOT indexed here: it needs the pg_trgm
-- extension and would put fragments of patient names in an index. See the
-- review package; that is a decision, not this file's.
--
-- HOW EACH INDEX IS BUILT. A plain CREATE INDEX takes a SHARE lock for the whole
-- build and CREATE INDEX CONCURRENTLY cannot run inside the transaction this
-- runner wraps every migration in. So, exactly as migration 0011 does:
--   * if the index ALREADY EXISTS under the agreed name (an operator built it
--     CONCURRENTLY first) it is ADOPTED after being checked: valid, ready, live,
--     non-unique, no predicate, no expression, no storage options, and the very
--     key list above. Anything else RAISES; it never repairs, rebuilds or drops;
--   * if it does not exist and the table is `audit_log` and holds rows, the
--     migration REFUSES: audit_log is written by every authenticated request and
--     a SHARE lock on it would stop the service, so the operator pre-builds it;
--   * otherwise it is built here. orders and fastq_sets are lab-scale tables and
--     the SHARE lock is for the length of one small build.
-- Which of these tables must be pre-built is a policy line (see the package).
--
-- EXISTING DATA IS NEVER ALTERED TO MAKE THE FOREIGN KEYS PASS. If any actor
-- column already names a user that does not exist in the row's organisation the
-- migration REFUSES with the per-column counts and changes nothing (the file is
-- one transaction, so even the test_genes column rolls back). The error names
-- the column and the count, never a row.
--
-- LOCK ORDER, DURATIONS AND WHAT THEY COST (revised after an independent review; read before changing the order).
--   Locks are taken in ONE fixed order and held to the end of this transaction (the runner commits once):
--       0. nothing but reads: the refusal check below needs only ACCESS SHARE, so INVALID DATA REFUSES BEFORE ANY WRITE
--          LOCK IS TAKEN and the service is not disturbed at all;
--       1. tests (SHARE ROW EXCLUSIVE), then test_genes (ACCESS EXCLUSIVE: ADD COLUMN);
--       2. samples, orders, consents (SHARE ROW EXCLUSIVE), fastq_sets (SHARE), then the three in-transaction index builds
--          (the slow part: seconds at lab scale, measured 1-3 s per index at 2,000,000 rows);
--       3. users, role_assignments (SHARE ROW EXCLUSIVE) and the ten foreign keys that need only those;
--       4. sessions (SHARE ROW EXCLUSIVE) LAST, then its one foreign key;
--       5. audit_log, only to ADOPT the operator-built index (reads) or, if the table is empty, to build it.
--   WHY THIS ORDER. It is a CONTRACT with the application's own write order, because a migration that locks A then B
--   deadlocks with a transaction that writes B then A. The multi-table writers in clinical/data_access.py (found by a
--   scan, pinned by tests/test_rem_lock_order_contract.py) are: create_test (tests THEN test_genes), receive_sample
--   (samples THEN orders), login and set_user_disabled (users THEN sessions), provision_organisation (users THEN
--   role_assignments), _create_system_session (users, role_assignments, sessions), and every audited act ends with an
--   audit_log write. The first version of this file locked test_genes before tests and orders before samples, i.e.
--   against create_test and receive_sample: a real deadlock window, now closed. A NEW multi-table writer must follow
--   this order or this file must change before it is applied.
--   WHAT STILL BLOCKS, AND FOR HOW LONG (this is an availability cost, not a data risk; plan a maintenance window).
--   Every authenticated request writes `sessions` (last_activity_at in session_valid), so while the sessions lock is
--   held, authenticated requests wait: that is only step 4 (one foreign-key validation scan of `sessions`, then the
--   audit step and the commit), NOT the index builds. The lock itself is requested NOWAIT and polled (see step 4), so
--   a long transaction on sessions delays the MIGRATION, never the authenticated requests. Writes to users (login, user administration) wait from step 3.
--   Writes to tests/test_genes wait from step 1; READS of test_genes (the test catalogue) wait from step 1 until commit
--   because ADD COLUMN needs ACCESS EXCLUSIVE. Order, sample and consent writes wait from step 2.
--   The size of `sessions` and `users` was never measured; rehearse on a production-sized copy.
--   NOT VALID would not shorten any of this, because VALIDATE would have to run in the same transaction.
--   DEADLOCK STATUS: ORDERED against every writer the scan found; NOT PROVEN ABSENT for paths a scan cannot see (nested or
--   dynamic calls, other services, owner-run scripts). If PostgreSQL ever does pick a deadlock victim, this transaction
--   rolls back completely and the runner retries it (deadlock_detected is retried like a lock timeout).
-- LOCK WAITS (runner, since 2026-11). The runner waits at most 5 s per attempt for a table lock (--ddl-lock-timeout),
-- rolls the whole migration back on a timeout or a deadlock, and retries up to 5 times with a growing pause, naming the
-- blocking transactions if it still cannot get the lock. Nothing is applied by a failed attempt; repeating --migrate is
-- safe. Check for open transactions first: python -m clinical.migrate --preflight.
--
-- POST-CONDITIONS are capabilities, not names (see 0011): a later replacement
-- of an index or constraint therefore does not read as drift.
--
-- MIGRATION-ASSERT: (SELECT count(*) FROM (VALUES ('orders', 'ordered_by'), ('samples', 'collected_by'), ('samples', 'received_by'), ('samples', 'qc_recorded_by'), ('consents', 'recorded_by'), ('consents', 'withdrawn_by'), ('tests', 'approved_by'), ('role_assignments', 'assigned_by'), ('role_assignments', 'revoked_by'), ('sessions', 'terminated_by'), ('test_genes', 'added_by')) AS v(t, c) WHERE EXISTS (SELECT 1 FROM pg_constraint k WHERE k.contype = 'f' AND k.convalidated AND k.conrelid = to_regclass(v.t) AND k.confrelid = to_regclass('users') AND array_length(k.conkey, 1) = 2 AND (SELECT array_agg(a.attname::text ORDER BY x.ord) FROM unnest(k.conkey) WITH ORDINALITY AS x(attnum, ord) JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = x.attnum) = ARRAY['org_id', v.c] AND (SELECT array_agg(a.attname::text ORDER BY x.ord) FROM unnest(k.confkey) WITH ORDINALITY AS x(attnum, ord) JOIN pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = x.attnum) = ARRAY['org_id', 'user_id'])) = 11
-- MIGRATION-ASSERT: EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('test_genes') AND attname = 'org_id' AND attnum > 0 AND NOT attisdropped AND attnotnull)
-- MIGRATION-ASSERT: EXISTS (SELECT 1 FROM pg_constraint k WHERE k.contype = 'f' AND k.convalidated AND k.conrelid = to_regclass('test_genes') AND k.confrelid = to_regclass('tests') AND array_length(k.conkey, 1) = 2 AND (SELECT array_agg(a.attname::text ORDER BY x.ord) FROM unnest(k.conkey) WITH ORDINALITY AS x(attnum, ord) JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = x.attnum) = ARRAY['test_id', 'org_id'] AND (SELECT array_agg(a.attname::text ORDER BY x.ord) FROM unnest(k.confkey) WITH ORDINALITY AS x(attnum, ord) JOIN pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = x.attnum) = ARRAY['test_id', 'org_id'])
-- MIGRATION-ASSERT: (SELECT count(*) FROM (VALUES ('orders', 'btree (org_id, created_at DESC, order_id DESC)'), ('fastq_sets', 'btree (org_id, sample_id)'), ('fastq_sets', 'btree (org_id, r1_checksum, r2_checksum)'), ('audit_log', 'btree (org_id, "timestamp", log_id)')) AS v(t, tail) WHERE EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = to_regclass(v.t) AND i.indisvalid AND i.indisready AND i.indislive AND i.indpred IS NULL AND i.indexprs IS NULL AND split_part(pg_get_indexdef(i.indexrelid), ' USING ', 2) = v.tail)) = 4

-- ── STEP 0: refuse, with counts, BEFORE any write lock is taken (reads only) ──
-- test_genes has no org_id yet, so its actor is checked against the PARENT test's organisation.

DO $$
DECLARE
    pair     text[];
    pairs    text[] := ARRAY[
        ARRAY['orders', 'ordered_by'],
        ARRAY['samples', 'collected_by'],
        ARRAY['samples', 'received_by'],
        ARRAY['samples', 'qc_recorded_by'],
        ARRAY['consents', 'recorded_by'],
        ARRAY['consents', 'withdrawn_by'],
        ARRAY['tests', 'approved_by'],
        ARRAY['role_assignments', 'assigned_by'],
        ARRAY['role_assignments', 'revoked_by'],
        ARRAY['sessions', 'terminated_by']
    ];
    orphaned bigint;
    findings text := '';
BEGIN
    FOREACH pair SLICE 1 IN ARRAY pairs LOOP
        EXECUTE format(
            'SELECT count(*) FROM %I t WHERE t.%I IS NOT NULL AND NOT EXISTS '
            '(SELECT 1 FROM users u WHERE u.org_id = t.org_id AND u.user_id = t.%I)',
            pair[1], pair[2], pair[2]
        ) INTO orphaned;
        IF orphaned > 0 THEN
            findings := findings || format(' %s.%s=%s', pair[1], pair[2], orphaned);
        END IF;
    END LOOP;
    SELECT count(*) INTO orphaned
      FROM test_genes g JOIN tests t ON t.test_id = g.test_id
     WHERE g.added_by IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM users u WHERE u.org_id = t.org_id AND u.user_id = g.added_by);
    IF orphaned > 0 THEN
        findings := findings || format(' test_genes.added_by=%s', orphaned);
    END IF;
    IF findings <> '' THEN
        RAISE EXCEPTION
            'migration 0013 refused: actor column(s) name a user that does not exist in the row''s own organisation (row counts):%; nothing was changed. Report this to the authorised data owner for review: no rows are repaired automatically',
            findings;
    END IF;
END
$$;

-- ── STEP 1: tests, THEN test_genes (create_test writes them in this order) ───

LOCK TABLE tests IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE test_genes IN ACCESS EXCLUSIVE MODE;

ALTER TABLE test_genes ADD COLUMN org_id UUID;

UPDATE test_genes g
   SET org_id = t.org_id
  FROM tests t
 WHERE t.test_id = g.test_id;

ALTER TABLE test_genes ALTER COLUMN org_id SET NOT NULL;

ALTER TABLE test_genes
    ADD CONSTRAINT test_genes_test_org_fk
    FOREIGN KEY (test_id, org_id) REFERENCES tests (test_id, org_id);

-- ── STEP 2: samples THEN orders (receive_sample's order), consents, fastq_sets; the slow index builds ──

LOCK TABLE samples, orders, consents IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE fastq_sets IN SHARE MODE;

DO $$
DECLARE
    spec      record;
    idx       regclass;
    has_rows  boolean;
    agreed    boolean;
BEGIN
    FOR spec IN
        SELECT * FROM (VALUES
            ('orders_org_created',       'orders',     '(org_id, created_at DESC, order_id DESC)', false),
            ('fastq_sets_org_sample',    'fastq_sets', '(org_id, sample_id)',                      false),
            ('fastq_sets_org_checksums', 'fastq_sets', '(org_id, r1_checksum, r2_checksum)',       false)
        ) AS v(index_name, table_name, key_list, prebuild_if_rows)
    LOOP
        idx := to_regclass(spec.index_name);

        IF idx IS NULL THEN
            IF spec.prebuild_if_rows THEN
                EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I)', spec.table_name) INTO has_rows;
                IF has_rows THEN
                    RAISE EXCEPTION
                        'migration 0013 refused: table % holds rows and index % has not been built; build it first, without blocking writers (CREATE INDEX CONCURRENTLY % ON % %), then run the migration again; nothing was changed',
                        spec.table_name, spec.index_name, spec.index_name, spec.table_name, spec.key_list;
                END IF;
            END IF;
            EXECUTE format('CREATE INDEX %I ON %I %s', spec.index_name, spec.table_name, spec.key_list);
            idx := to_regclass(spec.index_name);
        END IF;

        SELECT (c.relkind = 'i'
                AND i.indrelid = to_regclass(spec.table_name)
                AND i.indisvalid AND i.indisready AND i.indislive
                AND NOT i.indisunique AND NOT i.indisprimary AND NOT i.indisexclusion
                AND i.indpred IS NULL AND i.indexprs IS NULL
                AND c.reloptions IS NULL
                AND split_part(pg_get_indexdef(i.indexrelid), ' USING ', 2) = 'btree ' || spec.key_list)
          INTO agreed
          FROM pg_index i
          JOIN pg_class c ON c.oid = i.indexrelid
         WHERE i.indexrelid = idx;

        IF agreed IS NOT TRUE THEN
            RAISE EXCEPTION
                'migration 0013 refused: relation % exists but is not the agreed index (a valid, ready, live, non-unique B-tree on % % with no predicate, expression or storage option); this migration does not repair it; nothing was changed',
                spec.index_name, spec.table_name, spec.key_list;
        END IF;
    END LOOP;
END
$$;

-- ── STEP 3: users, role_assignments; every foreign key that does not touch sessions ──

LOCK TABLE users, role_assignments IN SHARE ROW EXCLUSIVE MODE;

ALTER TABLE orders
    ADD CONSTRAINT orders_ordered_by_user_fk
    FOREIGN KEY (org_id, ordered_by) REFERENCES users (org_id, user_id);

ALTER TABLE samples
    ADD CONSTRAINT samples_collected_by_user_fk
    FOREIGN KEY (org_id, collected_by) REFERENCES users (org_id, user_id);
ALTER TABLE samples
    ADD CONSTRAINT samples_received_by_user_fk
    FOREIGN KEY (org_id, received_by) REFERENCES users (org_id, user_id);
ALTER TABLE samples
    ADD CONSTRAINT samples_qc_recorded_by_user_fk
    FOREIGN KEY (org_id, qc_recorded_by) REFERENCES users (org_id, user_id);

ALTER TABLE consents
    ADD CONSTRAINT consents_recorded_by_user_fk
    FOREIGN KEY (org_id, recorded_by) REFERENCES users (org_id, user_id);
ALTER TABLE consents
    ADD CONSTRAINT consents_withdrawn_by_user_fk
    FOREIGN KEY (org_id, withdrawn_by) REFERENCES users (org_id, user_id);

ALTER TABLE tests
    ADD CONSTRAINT tests_approved_by_user_fk
    FOREIGN KEY (org_id, approved_by) REFERENCES users (org_id, user_id);

ALTER TABLE role_assignments
    ADD CONSTRAINT role_assignments_assigned_by_user_fk
    FOREIGN KEY (org_id, assigned_by) REFERENCES users (org_id, user_id);
ALTER TABLE role_assignments
    ADD CONSTRAINT role_assignments_revoked_by_user_fk
    FOREIGN KEY (org_id, revoked_by) REFERENCES users (org_id, user_id);

ALTER TABLE test_genes
    ADD CONSTRAINT test_genes_added_by_user_fk
    FOREIGN KEY (org_id, added_by) REFERENCES users (org_id, user_id);

-- ── STEP 4: sessions LAST (every authenticated request writes it) ────────────

-- THE ONE LOCK THIS FILE TAKES WITHOUT QUEUEING. A lock request that has to wait is put in the table's queue, and every
-- authenticated request that arrives meanwhile (an UPDATE of sessions: ROW EXCLUSIVE) queues BEHIND it. MEASURED on a
-- 2,000,000-row sessions table with a transaction holding one session row open: authenticated requests stalled for the whole
-- 5 s wait (rehearsal scenario held-sessions, before this block). So it is requested NOWAIT and polled every 20 ms for up
-- to the runner's lock timeout of wall-clock time (5 s by default): nothing queues, requests keep flowing, and the lock is taken in the first gap with no session write in flight.
-- If no gap appears (sustained load, or a long transaction on sessions) it raises lock_not_available (55P03), the runner
-- rolls the whole migration back and retries it, and the operator is told to drain the API: see the deployment guide.
DO $$
DECLARE
    -- the runner's per-lock wait (SET LOCAL lock_timeout, 5 s by default); 5 s if none is set
    give_up timestamptz := clock_timestamp() + CASE
        WHEN current_setting('lock_timeout') IN ('0', '0ms') THEN interval '5 seconds'
        ELSE current_setting('lock_timeout')::interval
    END;
BEGIN
    LOOP
        BEGIN
            LOCK TABLE sessions IN SHARE ROW EXCLUSIVE MODE NOWAIT;
            EXIT;
        EXCEPTION WHEN lock_not_available THEN
            IF clock_timestamp() >= give_up THEN
                RAISE EXCEPTION 'could not lock sessions without queueing authenticated requests within the lock timeout'
                    USING ERRCODE = 'lock_not_available';
            END IF;
            PERFORM pg_sleep(0.02);
        END;
    END LOOP;
END
$$;

ALTER TABLE sessions
    ADD CONSTRAINT sessions_terminated_by_user_fk
    FOREIGN KEY (org_id, terminated_by) REFERENCES users (org_id, user_id);

-- ── STEP 5: audit_log last (every audited act ends with an audit_log write) ──

DO $$
DECLARE
    spec      record;
    idx       regclass;
    has_rows  boolean;
    agreed    boolean;
BEGIN
    FOR spec IN
        SELECT * FROM (VALUES
            ('audit_org_timestamp',      'audit_log',  '(org_id, "timestamp", log_id)',            true)
        ) AS v(index_name, table_name, key_list, prebuild_if_rows)
    LOOP
        idx := to_regclass(spec.index_name);

        IF idx IS NULL THEN
            IF spec.prebuild_if_rows THEN
                EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I)', spec.table_name) INTO has_rows;
                IF has_rows THEN
                    RAISE EXCEPTION
                        'migration 0013 refused: table % holds rows and index % has not been built; build it first, without blocking writers (CREATE INDEX CONCURRENTLY % ON % %), then run the migration again; nothing was changed',
                        spec.table_name, spec.index_name, spec.index_name, spec.table_name, spec.key_list;
                END IF;
            END IF;
            EXECUTE format('CREATE INDEX %I ON %I %s', spec.index_name, spec.table_name, spec.key_list);
            idx := to_regclass(spec.index_name);
        END IF;

        SELECT (c.relkind = 'i'
                AND i.indrelid = to_regclass(spec.table_name)
                AND i.indisvalid AND i.indisready AND i.indislive
                AND NOT i.indisunique AND NOT i.indisprimary AND NOT i.indisexclusion
                AND i.indpred IS NULL AND i.indexprs IS NULL
                AND c.reloptions IS NULL
                AND split_part(pg_get_indexdef(i.indexrelid), ' USING ', 2) = 'btree ' || spec.key_list)
          INTO agreed
          FROM pg_index i
          JOIN pg_class c ON c.oid = i.indexrelid
         WHERE i.indexrelid = idx;

        IF agreed IS NOT TRUE THEN
            RAISE EXCEPTION
                'migration 0013 refused: relation % exists but is not the agreed index (a valid, ready, live, non-unique B-tree on % % with no predicate, expression or storage option); this migration does not repair it; nothing was changed',
                spec.index_name, spec.table_name, spec.key_list;
        END IF;
    END LOOP;
END
$$;
