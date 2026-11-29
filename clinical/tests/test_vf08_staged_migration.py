"""
clinical/tests/test_vf08_staged_migration.py
────────────────────────────────────────────
VF-08 / B4: STAGED EXECUTION of the migration runner (`--up-to N`, `--only N`), against a real PostgreSQL.

A hospital DBA applies the 0014..0023 upgrade ONE STAGE AT A TIME and verifies between stages. Until now `--migrate` applied every
pending migration with no per-stage control. These rows prove, on throw-away databases (clinical/tests/migration_db.py: each test
creates and drops its own database), that:

  * a stage stops where it is told to (`--up-to`), applies in order, and leaves the rest pending and UNTOUCHED;
  * `--only N` applies exactly N and REFUSES (nothing applied) while a predecessor is unrecorded: a stage can be taken alone, never
    out of order, never skipped;
  * an unknown version, both options together, or an option without `--migrate`, is refused;
  * re-running an applied stage is a no-op (idempotent);
  * a failure part-way through a multi-migration run leaves the earlier migrations applied (each is its own transaction), leaves the
    failing one entirely unapplied, and the exit message SAYS so;
  * the predecessor rule holds INSIDE the runner lock (a runner that skips ahead is refused even when its own pre-check was stale);
  * a checksum mismatch in the recorded history refuses the whole run, whatever the stage;
  * locking and bounded retry are unchanged: a second concurrent runner waits and then refuses cleanly (or skips what the winner
    applied);
  * the CLI reports the stage, exits 0 at a verified stage, and still exits non-zero for a plain `--migrate` that leaves anything pending.

The synthetic migrations below declare their own post-conditions with `-- MIGRATION-ASSERT:` exactly as the real ones do.
"""

from __future__ import annotations

import pathlib
import threading

import pytest

from clinical import migrate
from clinical.tests.migration_db import connect, require_dsn, scratch_database

DSN = None


def _migration(version: int, table: str, extra: str = "") -> tuple:
    name = f"{version:04d}_{table}.sql"
    body = (
        f"-- MIGRATION-ASSERT: to_regclass('public.{table}') IS NOT NULL\n"
        f"CREATE TABLE {table} (id integer PRIMARY KEY);\n"
        f"{extra}"
    )
    return name, body


def _package(directory: pathlib.Path, *versions: int, broken: dict | None = None) -> tuple:
    directory.mkdir(parents=True, exist_ok=True)
    for version in versions:
        name, body = _migration(version, f"vf08_t{version}")
        if broken and version in broken:
            body = broken[version](body)
        (directory / name).write_text(body, encoding="utf-8")
    return migrate.discover(directory)


@pytest.fixture()
def database():
    require_dsn()
    with scratch_database("vf08") as dsn:
        yield dsn


def _applied(dsn) -> tuple:
    with connect(dsn, autocommit=True) as connection:
        if not migrate.history_table_exists(connection):
            return ()
        return tuple(a.version for a in migrate.read_history(connection))


def _tables(dsn) -> set:
    with connect(dsn, autocommit=True) as connection:
        with connection.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_name LIKE 'vf08_t%'")
            return {row[0] for row in cur.fetchall()}


def _run(dsn, migrations, **kwargs):
    with connect(dsn) as connection:
        return migrate.migrate(connection, migrations, **kwargs)


# the history table is created by the first migration of a real set; the synthetic set needs one of its own, so version 1 is the real
# history-table migration (0001) and the synthetic ones are 2.. . A package therefore always starts from the real 0001.
def _with_history(directory: pathlib.Path, *versions: int, broken: dict | None = None) -> tuple:
    real_first = migrate.discover()[0]
    assert real_first.version == 1
    directory.mkdir(parents=True, exist_ok=True)
    (directory / real_first.path.name).write_text(real_first.path.read_text(encoding="utf-8"), encoding="utf-8")
    return _package(directory, *versions, broken=broken)


# ── ordering and stopping ────────────────────────────────────────────────────────────────────────────────────────────────


def test_up_to_applies_in_order_up_to_the_stage_and_leaves_the_rest_pending(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3, 4, 5)
    assert _run(database, migrations, up_to=3) == (1, 2, 3)
    assert _applied(database) == (1, 2, 3)
    assert _tables(database) == {"vf08_t2", "vf08_t3"}  # 4 and 5 were not run
    assert _run(database, migrations, up_to=4) == (4,)  # the next stage continues where the last stopped
    assert _applied(database) == (1, 2, 3, 4)
    assert _run(database, migrations) == (5,)  # a plain run finishes the rest
    assert _applied(database) == (1, 2, 3, 4, 5)


def test_only_applies_exactly_one_migration_when_its_predecessors_are_recorded(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3, 4)
    assert _run(database, migrations, up_to=2) == (1, 2)
    assert _run(database, migrations, only=3) == (3,)
    assert _tables(database) == {"vf08_t2", "vf08_t3"}
    assert _applied(database) == (1, 2, 3)


def test_only_refuses_to_skip_a_predecessor_and_applies_nothing(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3, 4)
    assert _run(database, migrations, up_to=2) == (1, 2)
    with pytest.raises(migrate.MigrationStateError) as caught:
        _run(database, migrations, only=4)
    assert "0003" in str(caught.value) and "Nothing was applied" in str(caught.value) and "--up-to" in str(caught.value)
    assert _applied(database) == (1, 2)
    assert _tables(database) == {"vf08_t2"}


def test_only_on_an_empty_database_refuses_anything_but_the_first(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3)
    with pytest.raises(migrate.MigrationStateError):
        _run(database, migrations, only=3)
    assert _applied(database) == ()
    assert _run(database, migrations, only=1) == (1,)


def test_an_unknown_version_and_both_options_together_are_refused_before_anything_runs(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3)
    with pytest.raises(migrate.MigrationSetError) as caught:
        _run(database, migrations, up_to=9)
    assert "not in the migration set" in str(caught.value) and "Nothing was applied" in str(caught.value)
    with pytest.raises(migrate.MigrationSetError):
        _run(database, migrations, only=9)
    with pytest.raises(migrate.MigrationSetError) as caught:
        _run(database, migrations, up_to=2, only=2)
    assert "mutually exclusive" in str(caught.value)
    assert _applied(database) == ()


# ── idempotence ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_re_running_an_applied_stage_is_a_no_op_for_both_modes(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3, 4)
    assert _run(database, migrations, up_to=3) == (1, 2, 3)
    assert _run(database, migrations, up_to=3) == ()
    assert _run(database, migrations, up_to=2) == ()  # an earlier stage than the database is at: nothing, and nothing is undone
    assert _run(database, migrations, only=2) == ()
    assert _applied(database) == (1, 2, 3)
    assert _tables(database) == {"vf08_t2", "vf08_t3"}


# ── part-way failure ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_failure_part_way_leaves_the_earlier_migrations_applied_and_the_failing_one_not(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3, 4, broken={3: lambda body: body + "SELECT 1/0;\n"})
    with pytest.raises(Exception) as caught:
        _run(database, migrations)
    assert getattr(caught.value, "sqlstate", None) == "22012"  # division by zero: a real, un-hidden database error
    assert caught.value.applied_in_run == (1, 2)
    assert _applied(database) == (1, 2)  # 3 is NOT recorded
    assert _tables(database) == {"vf08_t2"}  # and its DDL rolled back with it: no half-applied state
    # repairing the file is impossible for a recorded migration, but 3 was never recorded, so the corrected file continues cleanly
    fixed = _with_history(tmp_path / "m2", 2, 3, 4)
    assert _run(database, fixed) == (3, 4)


def test_the_cli_message_says_the_earlier_stages_stay_applied(database, tmp_path, monkeypatch, capsys):
    migrations = _with_history(tmp_path / "m", 2, 3, 4, broken={3: lambda body: body + "SELECT 1/0;\n"})
    monkeypatch.setattr(migrate, "discover", lambda directory=None: migrations)
    monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", database)
    assert migrate.main(["--migrate"]) == 4
    err = capsys.readouterr().err
    assert "PARTIAL RUN" in err and "0001, 0002" in err and "STAY applied" in err, err
    assert "SQLSTATE 22012" in err
    # a failure on the very first migration of a run says plainly that nothing was applied before it
    assert _applied(database) == (1, 2)


def test_a_run_that_fails_before_applying_anything_says_so(database, tmp_path, monkeypatch, capsys):
    migrations = _with_history(tmp_path / "m", 2, 3)
    monkeypatch.setattr(migrate, "discover", lambda directory=None: migrations)
    monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", database)
    assert migrate.main(["--migrate", "--only", "3"]) == 2
    err = capsys.readouterr().err
    assert "predecessor" in err and "Nothing was applied" in err


# ── the predecessor rule inside the lock ───────────────────────────────────────────────────────────────────────────────


def test_the_runner_lock_re_checks_predecessors_even_when_the_callers_pre_check_was_stale(database, tmp_path):
    """Drive `_apply_one` directly with a predecessor that is not recorded: it refuses with the lock held and rolls back."""
    migrations = _with_history(tmp_path / "m", 2, 3)
    assert _run(database, migrations, up_to=1) == (1,)
    with connect(database) as connection:
        with pytest.raises(migrate.MigrationStateError) as caught:
            migrate._apply_one(
                connection, migrations[2], lock_timeout="5s", ddl_lock_timeout="5s", predecessors=(1, 2)
            )
        assert "0002" in str(caught.value)
    assert _applied(database) == (1,)
    assert _tables(database) == set()


# ── checksum, locking, concurrency ───────────────────────────────────────────────────────────────────────────────────────


def test_a_checksum_mismatch_in_the_history_refuses_a_staged_run_too(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3, 4)
    assert _run(database, migrations, up_to=2) == (1, 2)
    edited = _with_history(tmp_path / "m2", 2, 3, 4, broken={2: lambda body: body + "-- edited after it ran\n"})
    for kwargs in ({}, {"up_to": 3}, {"only": 3}):
        with pytest.raises(migrate.MigrationChecksumMismatch) as caught:
            _run(database, edited, **kwargs)
        assert "immutable" in str(caught.value) and "Nothing was applied" in str(caught.value)
    assert _applied(database) == (1, 2)
    assert _tables(database) == {"vf08_t2"}


def test_a_second_runner_that_cannot_get_the_lock_refuses_cleanly_and_applies_nothing(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3)
    with connect(database) as holder:
        with holder.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (migrate.ADVISORY_LOCK_KEY,))
        with pytest.raises(migrate.MigrationLockUnavailable) as caught:
            _run(database, migrations, up_to=2, lock_timeout="1s")
        assert "applied nothing" in str(caught.value)
    assert _applied(database) == ()
    assert _run(database, migrations, up_to=2) == (1, 2)  # once the holder is gone, the stage runs


def test_two_simultaneous_runners_of_the_same_stage_exactly_one_applies_each_migration(database, tmp_path):
    migrations = _with_history(tmp_path / "m", 2, 3, 4)
    results: list = []
    errors: list = []
    barrier = threading.Barrier(2)

    def runner():
        try:
            barrier.wait(timeout=10)
            results.append(_run(database, migrations, up_to=3, lock_timeout="30s"))
        except Exception as exc:  # noqa: BLE001 -- collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=runner) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    applied_by_each = sorted(results, key=len)
    combined = [v for r in results for v in r]
    assert sorted(combined) == [1, 2, 3], results  # every migration applied exactly once between the two runners
    assert len(combined) == len(set(combined))
    assert _applied(database) == (1, 2, 3)
    assert _tables(database) == {"vf08_t2", "vf08_t3"}
    assert applied_by_each  # both returned


# ── the CLI ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_cli_reports_the_stage_and_exits_zero_only_at_a_verified_stage(database, tmp_path, monkeypatch, capsys):
    migrations = _with_history(tmp_path / "m", 2, 3, 4)
    monkeypatch.setattr(migrate, "discover", lambda directory=None: migrations)
    monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", database)
    assert migrate.main(["--migrate", "--up-to", "3"]) == 0
    out = capsys.readouterr().out
    assert "applied: 1, 2, 3" in out
    assert "stage: reached version 3" in out and "not yet applied (above this stage): 4" in out
    assert migrate.main(["--migrate", "--up-to", "3"]) == 0  # idempotent re-run
    assert "applied: (nothing pending)" in capsys.readouterr().out
    # a plain --migrate that stops short would exit 3; staged mode judges against the stage, a plain status still reports pending
    assert migrate.main(["--status"]) == 0
    assert "pending       : 4" in capsys.readouterr().out
    assert migrate.main(["--verify"]) == 3  # the database is NOT at the version the code expects until the last stage is applied
    capsys.readouterr()
    assert migrate.main(["--migrate"]) == 0
    assert migrate.main(["--verify"]) == 0


def test_the_cli_refuses_the_stage_options_without_migrate(monkeypatch, capsys):
    monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", "postgresql://nowhere.invalid/x")
    with pytest.raises(SystemExit) as caught:
        migrate.main(["--status", "--up-to", "3"])
    assert caught.value.code == 2
    assert "apply to --migrate only" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        migrate.main(["--migrate", "--up-to", "3", "--only", "3"])


def test_the_cli_judges_a_stage_by_the_catalogue_not_only_by_the_history(database, tmp_path, monkeypatch, capsys):
    """A stage whose recorded migration's table has been dropped by hand is reported as drift, and the exit code is non-zero."""
    migrations = _with_history(tmp_path / "m", 2, 3)
    monkeypatch.setattr(migrate, "discover", lambda directory=None: migrations)
    monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", database)
    assert migrate.main(["--migrate", "--up-to", "2"]) == 0
    with connect(database, autocommit=True) as connection:
        connection.execute("DROP TABLE vf08_t2")
    capsys.readouterr()
    assert migrate.main(["--migrate", "--up-to", "2"]) == 3
    assert "NOT reached" in capsys.readouterr().out
