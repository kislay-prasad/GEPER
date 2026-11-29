"""
clinical/tests/test_dbp32_migration_0013_actor_integrity_and_indexes.py
────────────────────────────────────────────────────────────────────────
Migration 0013 (DBP-32): who-did-it columns name a real user of the SAME
organisation; `test_genes` carries its organisation; four list/lookup paths gain
an index (the audit one adopted from an operator's CONCURRENT pre-build).

RAW SQL ON PURPOSE (as in test_w167): the application already writes
`session.user_id` everywhere. These rows prove the refusal survives the
application being wrong. Every refusal asserts SQLSTATE and CONSTRAINT NAME.

EVERY GUARANTEE HAS A NEGATIVE CONTROL AGAINST VERSION 12, where the same
statement must succeed, or the test could not have failed.
"""

from __future__ import annotations

import re
import uuid

import pytest

from clinical import migrate
from clinical.tests.migration_db import connect, require_psycopg, scratch_database

T = "2026-01-01T00:00:00+00:00"

# (table, primary key, actor column, SQL that keeps the paired CHECK satisfied when the actor is set)
ACTORS = [
    ("orders", "order_id", "ordered_by", ""),
    ("samples", "sample_id", "collected_by", ""),
    ("samples", "sample_id", "received_by", ""),
    ("samples", "sample_id", "qc_recorded_by", ""),
    ("consents", "consent_id", "recorded_by", ""),
    ("consents", "consent_id", "withdrawn_by", ", withdrawn_at = now()"),
    ("tests", "test_id", "approved_by", ""),
    ("role_assignments", "assignment_id", "assigned_by", ""),
    ("role_assignments", "assignment_id", "revoked_by", ", revoked_at = now()"),
    ("sessions", "session_id", "terminated_by", ", terminated_at = now()"),
    ("test_genes", "gene_id", "added_by", ""),
]
FK_NAMES = {(t, c): f"{t}_{c}_user_fk" for t, _, c, _ in ACTORS}
NEW_INDEXES = {
    "orders_org_created": ("orders", "btree (org_id, created_at DESC, order_id DESC)"),
    "fastq_sets_org_sample": ("fastq_sets", "btree (org_id, sample_id)"),
    "fastq_sets_org_checksums": ("fastq_sets", "btree (org_id, r1_checksum, r2_checksum)"),
    "audit_org_timestamp": ("audit_log", 'btree (org_id, "timestamp", log_id)'),
}
AUDIT_PREBUILD = 'CREATE INDEX CONCURRENTLY audit_org_timestamp ON audit_log (org_id, "timestamp", log_id)'


def _upto(version):
    return tuple(m for m in migrate.discover() if m.version <= version)


def _at(dsn, version):
    with connect(dsn) as c:
        migrate.migrate(c, _upto(version))
        c.commit()


def _user(cur, org, tag):
    uid = uuid.uuid4()
    cur.execute(
        "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, created_at, updated_at) "
        "VALUES (%s, %s, %s, 'x', %s, %s, %s)",
        (uid, org, f"{tag}-{uid}@dbp32.example", T, T, T),
    )
    return uid


def _world(cur, genes_have_org):
    """Two organisations (A has the rows, B only a user) and one row in each table that carries an actor column.
    Every actor is a real user of its own organisation. Returns ids."""
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    for org, name in ((org_a, "A"), (org_b, "B")):
        cur.execute(
            "INSERT INTO organisations (org_id, name, created_at) VALUES (%s, %s, %s)", (org, f"dbp32 {name}", T)
        )
    ua, ub = _user(cur, org_a, "a"), _user(cur, org_b, "b")
    patient, consent, test, order, sample = (uuid.uuid4() for _ in range(5))
    cur.execute(
        "INSERT INTO patients (patient_id, org_id, name, dob, sex, created_at) VALUES (%s, %s, 'P', '1990-01-01', 'F', %s)",
        (patient, org_a, T),
    )
    cur.execute(
        "INSERT INTO tests (test_id, org_id, name, assembly, approved_by, approved_at, created_at) VALUES (%s, %s, 'Panel', 'GRCh38', %s, %s, %s)",
        (test, org_a, ua, T, T),
    )
    if genes_have_org:
        cur.execute(
            "INSERT INTO test_genes (gene_id, test_id, org_id, gene, added_at, added_by) VALUES (gen_random_uuid(), %s, %s, 'BRCA1', %s, %s)",
            (test, org_a, T, ua),
        )
    else:
        cur.execute(
            "INSERT INTO test_genes (gene_id, test_id, gene, added_at, added_by) VALUES (gen_random_uuid(), %s, 'BRCA1', %s, %s)",
            (test, T, ua),
        )
    cur.execute(
        "INSERT INTO consents (consent_id, patient_id, org_id, scope, recorded_by, recorded_at) VALUES (%s, %s, %s, 'germline', %s, %s)",
        (consent, patient, org_a, ua, T),
    )
    cur.execute(
        "INSERT INTO orders (order_id, patient_id, org_id, test_id, required_scope, ordered_by, consent_id, created_at) VALUES (%s, %s, %s, %s, 'germline', %s, %s, %s)",
        (order, patient, org_a, test, ua, consent, T),
    )
    cur.execute(
        "INSERT INTO samples (sample_id, order_id, org_id, type, collected_at, collected_by, created_at) VALUES (%s, %s, %s, 'blood', %s, %s, %s)",
        (sample, order, org_a, T, ua, T),
    )
    cur.execute(
        "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (%s, %s, 'Administrator', %s, %s)",
        (ua, org_a, ua, T),
    )
    cur.execute(
        "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at) VALUES (%s, %s, %s, %s, %s)",
        (ua, org_a, T, T, T),
    )
    return dict(org_a=org_a, org_b=org_b, ua=ua, ub=ub, test=test, sample=sample)


def _set_actor(cur, table, pk, col, extra, value):
    cur.execute(f"UPDATE {table} SET {col} = %s{extra} WHERE {pk} = (SELECT {pk} FROM {table} LIMIT 1)", (value,))


def _violation(connection, runner):
    psycopg = require_psycopg()
    with pytest.raises(psycopg.errors.Error) as info:
        runner()
    connection.rollback()
    return info.value.sqlstate, info.value.diag.constraint_name


def _catalogue(connection):
    return {
        "constraints": sorted(
            r[0]
            for r in connection.execute(
                "SELECT conrelid::regclass || '.' || conname FROM pg_constraint WHERE connamespace = 'public'::regnamespace"
            ).fetchall()
        ),
        "indexes": sorted(
            r[0] for r in connection.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'").fetchall()
        ),
        "genes_org": bool(
            connection.execute(
                "SELECT 1 FROM pg_attribute WHERE attrelid = 'test_genes'::regclass AND attname = 'org_id' AND NOT attisdropped"
            ).fetchone()
        ),
        "versions": [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY 1").fetchall()],
    }


# ─── declaration ─────────────────────────────────────────────────────────────


class TestTheMigrationIsDeclared:
    def test_it_is_version_13_declares_post_conditions_and_is_stamped(self):
        mig = {m.version: m for m in migrate.discover()}[13]
        assert (
            mig.name == "actor_integrity_and_list_indexes" and len(mig.assertions) == 4
        )  # FK set, test_genes.org_id, test_genes FK, indexes
        schema = (migrate.MIGRATIONS_DIR.parent / "schema.sql").read_text()
        assert f"(13, 'actor_integrity_and_list_indexes', '{mig.checksum}')" in schema

    def test_it_drops_nothing_and_changes_no_grant(self):
        sql = "\n".join(
            line
            for line in {m.version: m for m in migrate.discover()}[13].sql.splitlines()
            if not line.strip().startswith("--")
        ).upper()
        for forbidden in ("DROP ", "GRANT ", "REVOKE ", "DELETE FROM", "TRUNCATE", "DISABLE TRIGGER"):
            assert forbidden not in sql, forbidden

    def test_the_deliberate_exclusions_are_pinned_in_the_schema(self):
        """Nobody 'completes' the set by accident: each of these has a reason recorded in the migration header."""
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn) as c:
                keyed = {
                    r[0]
                    for r in c.execute(
                        "SELECT k.conrelid::regclass || '.' || a.attname FROM pg_constraint k JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY(k.conkey) WHERE k.contype = 'f'"
                    ).fetchall()
                }
                assert (
                    "audit_log.user_id" not in keyed and "audit_log.org_id" not in keyed
                )  # a failed login must still leave a trace
                assert "patient_sessions.terminated_by" not in keyed  # polymorphic: patient_login_id OR staff user_id
                types = dict(
                    c.execute(
                        "SELECT table_name || '.' || column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' AND (table_name, column_name) IN (('exceptions','last_resolved_by'),('exception_events','actor'))"
                    ).fetchall()
                )
                assert set(types.values()) == {"text"}


# ─── the upgrade path ────────────────────────────────────────────────────────


class TestUpgradeFromVersion12:
    def test_a_clean_database_upgrades_keeps_its_rows_backfills_test_genes_and_verifies(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    ids = _world(cur, genes_have_org=False)
                c.commit()
                before = {
                    t: c.execute(
                        f"SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {t} x"
                    ).fetchone()[0]
                    for t in ("orders", "samples", "consents", "tests", "role_assignments", "sessions", "users")
                }
                assert migrate.migrate(c, _upto(13)) == (13,)
                state = migrate.inspect_state(c, _upto(13))
                assert state.ok, (state.reason, state.detail)
                after = {
                    t: c.execute(
                        f"SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {t} x"
                    ).fetchone()[0]
                    for t in before
                }
                assert after == before, "no existing row of any actor-bearing table was altered"
                assert c.execute(
                    "SELECT count(*), count(*) FILTER (WHERE org_id = %s) FROM test_genes", (ids["org_a"],)
                ).fetchone() == (1, 1)
                names = {
                    r[0]
                    for r in c.execute(
                        "SELECT conname FROM pg_constraint WHERE contype = 'f' AND convalidated"
                    ).fetchall()
                }
                assert set(FK_NAMES.values()) | {"test_genes_test_org_fk"} <= names
                assert set(NEW_INDEXES) <= {r[0] for r in c.execute("SELECT indexname FROM pg_indexes").fetchall()}
                assert migrate.migrate(c, _upto(13)) == ()

    def test_a_clean_database_migrated_from_nothing_reaches_the_frontier(self):
        with scratch_database("dbp32") as dsn, connect(dsn) as c:
            applied = migrate.migrate(c)
            assert applied[applied.index(12) :] == tuple(range(12, max(m.version for m in migrate.discover()) + 1)), (
                applied
            )  # 0014 onwards followed 0013 (founder decisions)
            assert migrate.inspect_state(c).ok


# ─── the refusals ────────────────────────────────────────────────────────────


class TestExistingOrphansAreRefusedAndNothingChanges:
    @pytest.mark.parametrize("table, pk, col, extra", ACTORS, ids=[f"{t}.{c}" for t, _, c, _ in ACTORS])
    @pytest.mark.parametrize("kind", ["no_such_user", "user_of_another_organisation"])
    def test_each_actor_column_refuses_with_its_name_and_count_and_changes_nothing(self, table, pk, col, extra, kind):
        psycopg = require_psycopg()
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    ids = _world(cur, genes_have_org=False)
                    cur.execute("SET session_replication_role = replica")
                    _set_actor(cur, table, pk, col, extra, uuid.uuid4() if kind == "no_such_user" else ids["ub"])
                    cur.execute("SET session_replication_role = DEFAULT")
                c.commit()
                before = _catalogue(c)
                with pytest.raises(psycopg.errors.RaiseException) as info:
                    migrate.migrate(c, _upto(13))
                c.rollback()
                assert "migration 0013 refused" in str(info.value) and f"{table}.{col}=1" in str(info.value), str(
                    info.value
                )
                assert "nothing was changed" in str(info.value)
                assert _catalogue(c) == before, "including: test_genes.org_id was added and rolled back with the rest"
                # NEGATIVE CONTROL: repoint the same column at a real user of its own organisation and the migration applies
                with c.cursor() as cur:
                    cur.execute("SET session_replication_role = replica")
                    _set_actor(cur, table, pk, col, extra, ids["ua"])
                    cur.execute("SET session_replication_role = DEFAULT")
                c.commit()
                assert migrate.migrate(c, _upto(13)) == (13,)

    def test_the_message_names_every_offending_column_and_never_a_row(self):
        psycopg = require_psycopg()
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    _world(cur, genes_have_org=False)
                    cur.execute("SET session_replication_role = replica")
                    ghost = uuid.uuid4()
                    for table, pk, col, extra in ACTORS[:3]:
                        _set_actor(cur, table, pk, col, extra, ghost)
                    cur.execute("SET session_replication_role = DEFAULT")
                c.commit()
                with pytest.raises(psycopg.errors.RaiseException) as info:
                    migrate.migrate(c, _upto(13))
                message = str(info.value)
                assert all(f"{t}.{col}=1" in message for t, _, col, _ in ACTORS[:3])
                assert str(ghost) not in message


# ─── behaviour of the foreign keys at version 13, with negative controls ────


class TestTheActorForeignKeys:
    @pytest.mark.parametrize("table, pk, col, extra", ACTORS, ids=[f"{t}.{c}" for t, _, c, _ in ACTORS])
    def test_orphan_and_cross_organisation_actors_are_refused_by_name_and_a_same_organisation_user_is_accepted(
        self, table, pk, col, extra
    ):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    ids = _world(cur, genes_have_org=True)
                    ua2 = _user(cur, ids["org_a"], "a2")
                c.commit()
                want = ("23503", FK_NAMES[(table, col)])
                assert _violation(c, lambda: _set_actor(c.cursor(), table, pk, col, extra, uuid.uuid4())) == want
                assert (
                    _violation(c, lambda: _set_actor(c.cursor(), table, pk, col, extra, ids["ub"])) == want
                )  # a real user, of ANOTHER org
                with c.cursor() as cur:
                    _set_actor(cur, table, pk, col, extra, ua2)  # same organisation: accepted
                c.commit()

    @pytest.mark.parametrize("table, pk, col, extra", ACTORS, ids=[f"{t}.{c}" for t, _, c, _ in ACTORS])
    def test_negative_control_version_12_accepts_both(self, table, pk, col, extra):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    ids = _world(cur, genes_have_org=False)
                    _set_actor(cur, table, pk, col, extra, uuid.uuid4())
                    _set_actor(cur, table, pk, col, extra, ids["ub"])
                c.commit()

    def test_a_null_nullable_actor_is_still_accepted(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    _world(cur, genes_have_org=True)
                    cur.execute("UPDATE samples SET received_by = NULL, qc_recorded_by = NULL")
                    cur.execute("UPDATE sessions SET terminated_at = NULL, terminated_by = NULL")
                c.commit()

    def test_the_polymorphic_patient_session_actor_is_still_unconstrained(self):
        """terminate_my_patient_session writes a patient_login_id; the staff-disable path writes a user_id. Both must stay writable."""
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn) as c:
                assert (
                    c.execute(
                        "SELECT count(*) FROM pg_constraint WHERE conrelid = 'patient_sessions'::regclass AND contype = 'f' AND 'terminated_by' IN (SELECT attname FROM pg_attribute WHERE attrelid = conrelid AND attnum = ANY(conkey))"
                    ).fetchone()[0]
                    == 0
                )


class TestTestGenesCarriesItsOrganisation:
    def test_org_id_is_not_null_and_must_match_the_parent_test(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    ids = _world(cur, genes_have_org=True)
                    ub2 = _user(cur, ids["org_b"], "b2")
                c.commit()
                assert (
                    c.execute(
                        "SELECT attnotnull FROM pg_attribute WHERE attrelid = 'test_genes'::regclass AND attname = 'org_id'"
                    ).fetchone()[0]
                    is True
                )
                # the old INSERT shape (no org_id) is refused: an older build running against this schema cannot half-write a test
                assert (
                    _violation(
                        c,
                        lambda: c.cursor().execute(
                            "INSERT INTO test_genes (gene_id, test_id, gene, added_at, added_by) VALUES (gen_random_uuid(), %s, 'X', now(), %s)",
                            (ids["test"], ids["ua"]),
                        ),
                    )[0]
                    == "23502"
                )
                # a child that names another organisation than its parent test
                assert _violation(
                    c,
                    lambda: c.cursor().execute(
                        "INSERT INTO test_genes (gene_id, test_id, org_id, gene, added_at, added_by) VALUES (gen_random_uuid(), %s, %s, 'X', now(), %s)",
                        (ids["test"], ids["org_b"], ub2),
                    ),
                ) == ("23503", "test_genes_test_org_fk")

    def test_negative_control_version_12_has_no_such_column_and_so_no_such_guarantee(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                assert (
                    c.execute(
                        "SELECT 1 FROM pg_attribute WHERE attrelid = 'test_genes'::regclass AND attname = 'org_id'"
                    ).fetchone()
                    is None
                )

    def test_the_application_insert_names_org_id(self):
        """Structural, to be read together with the DAO test that creates a test: the writer and the schema ship together."""
        source = (migrate.MIGRATIONS_DIR.parent / "data_access.py").read_text()
        statements = re.findall(r'"INSERT INTO test_genes \(([^)]*)\)', source)
        assert statements and all("org_id" in s for s in statements), statements


# ─── the indexes: build, adopt, refuse ──────────────────────────────────────


def _plant_audit_row(cur):
    cur.execute("INSERT INTO audit_log (\"timestamp\", action, outcome) VALUES (now(), 'dbp32', 'success')")


class TestTheIndexes:
    def test_an_empty_audit_log_gets_the_index_from_the_migration_and_every_definition_is_exact(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            _at(dsn, 13)
            with connect(dsn) as c:
                for name, (table, tail) in NEW_INDEXES.items():
                    definition = c.execute(
                        "SELECT indexdef FROM pg_indexes WHERE indexname = %s AND tablename = %s", (name, table)
                    ).fetchone()[0]
                    assert definition.endswith(f"USING {tail}"), definition
                    assert "UNIQUE" not in definition and "WHERE" not in definition and "INCLUDE" not in definition

    def test_an_audit_log_that_holds_rows_is_refused_until_the_operator_prebuilds_it_and_then_the_index_is_adopted_not_rebuilt(
        self,
    ):
        psycopg = require_psycopg()
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    _plant_audit_row(cur)
                c.commit()
                before = _catalogue(c)
                with pytest.raises(psycopg.errors.RaiseException) as info:
                    migrate.migrate(c, _upto(13))
                c.rollback()
                assert "table audit_log holds rows" in str(
                    info.value
                ) and "CREATE INDEX CONCURRENTLY audit_org_timestamp" in str(info.value)
                assert _catalogue(c) == before, (
                    "the refusal changed nothing, including the FKs and the test_genes column that came first in the file"
                )
            with connect(dsn, autocommit=True) as c:
                c.execute(AUDIT_PREBUILD)  # the operator's step: outside a transaction, does not block writers
                oid_before = c.execute(
                    "SELECT oid::bigint, relfilenode::bigint FROM pg_class WHERE relname = 'audit_org_timestamp'"
                ).fetchone()
            with connect(dsn) as c:
                assert migrate.migrate(c, _upto(13)) == (13,)
                assert (
                    c.execute(
                        "SELECT oid::bigint, relfilenode::bigint FROM pg_class WHERE relname = 'audit_org_timestamp'"
                    ).fetchone()
                    == oid_before
                )
                assert migrate.inspect_state(c, _upto(13)).ok

    @pytest.mark.parametrize(
        "sabotage",
        [
            "UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'audit_org_timestamp'::regclass",  # an interrupted CONCURRENT build
            'DROP INDEX audit_org_timestamp; CREATE INDEX audit_org_timestamp ON audit_log (org_id, "timestamp")',  # wrong key list
            'DROP INDEX audit_org_timestamp; CREATE UNIQUE INDEX audit_org_timestamp ON audit_log (org_id, "timestamp", log_id)',  # unique
            'DROP INDEX audit_org_timestamp; CREATE INDEX audit_org_timestamp ON audit_log (org_id, "timestamp", log_id) WHERE org_id IS NOT NULL',  # partial
            'DROP INDEX audit_org_timestamp; CREATE INDEX audit_org_timestamp ON audit_log (org_id, "timestamp", log_id) WITH (fillfactor = 70)',  # storage option
        ],
        ids=["invalid", "wrong_columns", "unique", "partial", "storage_option"],
    )
    def test_a_prebuilt_index_that_is_not_the_agreed_one_is_refused_never_repaired(self, sabotage):
        psycopg = require_psycopg()
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn, autocommit=True) as c:
                c.execute(AUDIT_PREBUILD)
                for statement in sabotage.split("; "):
                    c.execute(statement)
                before = c.execute("SELECT oid::bigint FROM pg_class WHERE relname = 'audit_org_timestamp'").fetchone()
            with connect(dsn) as c:
                with pytest.raises(psycopg.errors.RaiseException) as info:
                    migrate.migrate(c, _upto(13))
                c.rollback()
                assert "is not the agreed index" in str(info.value) and "does not repair it" in str(info.value)
                assert (
                    c.execute("SELECT oid::bigint FROM pg_class WHERE relname = 'audit_org_timestamp'").fetchone()
                    == before
                )
                assert [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY 1").fetchall()][
                    -1
                ] == 12

    def test_the_other_three_indexes_are_built_in_the_transaction_even_when_the_tables_hold_rows(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    _world(cur, genes_have_org=False)
                    cur.execute(
                        "INSERT INTO fastq_sets (org_id, sample_id, r1_path, r2_path, r1_checksum, r2_checksum, detected_at) SELECT org_id, sample_id, 'a', 'b', 'c', 'd', now() FROM samples"
                    )
                c.commit()
                assert migrate.migrate(c, _upto(13)) == (13,)

    def test_a_relation_that_is_not_an_index_under_an_agreed_name_is_refused(self):
        psycopg = require_psycopg()
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            with connect(dsn, autocommit=True) as c:
                c.execute("CREATE TABLE orders_org_created (x int)")
            with connect(dsn) as c:
                with pytest.raises(psycopg.errors.RaiseException):
                    migrate.migrate(c, _upto(13))


class TestTheIndexesServeTheQueriesTheyWereAddedFor:
    """With sequential scans disabled the planner must be ABLE to use the index and must not need a Sort -- which
    is a statement about the index's definition, and not a timing, so it does not flake."""

    QUERIES = {
        "orders_org_created": (
            "SELECT order_id FROM orders WHERE org_id = %s ORDER BY created_at DESC, order_id DESC LIMIT 25",
            "org",
        ),
        "fastq_sets_org_checksums": (
            "SELECT fastq_set_id FROM fastq_sets WHERE org_id = %s AND r1_checksum = 'c1' AND r2_checksum = 'c2'",
            "org",
        ),
        "fastq_sets_org_sample": (
            "SELECT fastq_set_id FROM fastq_sets WHERE org_id = %s AND sample_id = gen_random_uuid()",
            "org",
        ),
        "audit_org_timestamp": (
            'SELECT log_id FROM audit_log WHERE org_id = %s ORDER BY "timestamp" DESC, log_id DESC LIMIT 100',
            "org",
        ),
    }

    def _plan(self, dsn, org, sql):
        with connect(dsn, autocommit=True) as c:
            c.execute("SET enable_seqscan = off")
            c.execute("SET enable_bitmapscan = off")
            return "\n".join(r[0] for r in c.execute("EXPLAIN " + sql, (org,)).fetchall())

    def _load(self, dsn):
        with connect(dsn) as c:
            with c.cursor() as cur:
                ids = _world(cur, genes_have_org=False)
                cur.execute(
                    "INSERT INTO orders (patient_id, org_id, test_id, required_scope, ordered_by, consent_id, created_at) SELECT patient_id, org_id, test_id, 'germline', ordered_by, consent_id, now() - g * interval '1 minute' FROM orders, generate_series(1, 2000) g"
                )
                cur.execute(
                    "INSERT INTO fastq_sets (org_id, sample_id, r1_path, r2_path, r1_checksum, r2_checksum, detected_at) SELECT org_id, sample_id, 'a'||g, 'b'||g, 'x'||g, 'y'||g, now() FROM samples, generate_series(1, 2000) g"
                )
                cur.execute(
                    "INSERT INTO audit_log (org_id, user_id, \"timestamp\", action) SELECT %s, %s, now() - g * interval '1 second', 't' FROM generate_series(1, 3000) g",
                    (ids["org_a"], ids["ua"]),
                )
            c.commit()
            c.autocommit = True
            c.execute("ANALYZE")
        return ids["org_a"]

    def test_version_13_uses_each_index_without_a_sort_and_version_12_cannot(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 12)
            org = self._load(dsn)
            old = {name: self._plan(dsn, org, sql) for name, (sql, _) in self.QUERIES.items()}
            with connect(dsn, autocommit=True) as c:
                c.execute(AUDIT_PREBUILD)
            with connect(dsn) as c:
                migrate.migrate(c, _upto(13))
            for name, (sql, _) in self.QUERIES.items():
                new = self._plan(dsn, org, sql)
                assert name in new, (name, new)
                assert "Sort" not in new, (name, new)
                assert name not in old[name], "negative control: the old schema has no such index"
            assert "Sort" in old["orders_org_created"] and "Sort" in old["audit_org_timestamp"], (
                "negative control: before, these queries need a Sort"
            )


# ─── readiness measures the new capabilities ────────────────────────────────


class TestReadinessMeasuresTheNewObjects:
    def test_dropping_a_foreign_key_or_the_audit_index_is_schema_drift_and_an_equivalent_replacement_recovers(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn, autocommit=True) as c:
                assert migrate.inspect_state(c, _upto(13)).ok
                c.execute("ALTER TABLE orders DROP CONSTRAINT orders_ordered_by_user_fk")
                state = migrate.inspect_state(c, _upto(13))
                assert not state.ok and state.reason == "schema_drift" and "migration 13" in state.detail
                c.execute(
                    "ALTER TABLE orders ADD CONSTRAINT orders_ordered_by_fk_renamed FOREIGN KEY (org_id, ordered_by) REFERENCES users (org_id, user_id)"
                )
                assert migrate.inspect_state(c, _upto(13)).ok  # a capability, not a name
                c.execute("DROP INDEX audit_org_timestamp")
                assert migrate.inspect_state(c, _upto(13)).reason == "schema_drift"
                c.execute('CREATE INDEX audit_renamed ON audit_log (org_id, "timestamp", log_id)')
                assert migrate.inspect_state(c, _upto(13)).ok

    def test_a_not_validated_foreign_key_is_drift(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn, autocommit=True) as c:
                c.execute("ALTER TABLE samples DROP CONSTRAINT samples_received_by_user_fk")
                c.execute(
                    "ALTER TABLE samples ADD CONSTRAINT samples_received_by_user_fk FOREIGN KEY (org_id, received_by) REFERENCES users (org_id, user_id) NOT VALID"
                )
                assert migrate.inspect_state(c, _upto(13)).reason == "schema_drift"

    def test_readiness_holds_under_the_service_role(self):
        with scratch_database("dbp32") as dsn:
            _at(dsn, 13)
            with connect(dsn, autocommit=True) as c:
                c.execute("SET ROLE clinical_app")
                state = migrate.inspect_state(c, _upto(13))
                assert c.execute("SELECT current_user").fetchone()[0] == "clinical_app"
                assert state.ok, (state.reason, state.detail)
                c.execute("RESET ROLE")
