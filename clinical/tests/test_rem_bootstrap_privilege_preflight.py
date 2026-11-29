"""
clinical/tests/test_rem_bootstrap_privilege_preflight.py
────────────────────────────────────────────────────────
`clinical.bootstrap` checks its privileges BEFORE it changes anything, and says exactly what is missing.

THE DEFECT. On PostgreSQL 16, CREATEROLE no longer lets a role alter roles it did not create. An administrator that
could create `clinical_app` the first time could not re-run the init job against roles created by someone else: the job
died mid-transaction with `permission denied to alter role`.

HOW THESE ROWS EMULATE ADMINISTRATORS. A superuser connection runs `SET ROLE <test role>`; every privilege check
PostgreSQL makes then uses that role, exactly as if it had logged in. The unit rows redirect the module's two role
names to throwaway names so the cluster-wide `clinical_app` / `clinical_retention` that other tests rely on are never
dropped or altered; the command-line rows log in as a real non-superuser against the real names and are refused before
anything changes.
"""

from __future__ import annotations

import contextlib

import pytest

from clinical import bootstrap
from clinical.tests.migration_db import connect, require_dsn, scratch_database

APP = "rem_app_role"
RET = "rem_ret_role"
ADMIN_CREATEROLE = "rem_admin_createrole"
ADMIN_PLAIN = "rem_admin_plain"
LOGIN_ROLE = "rem_login_createrole"
LOGIN_PASSWORD = "rem-login-pw"


def _drop(connection, *names):
    for name in names:
        with connection.cursor() as cur:
            cur.execute(f'DROP ROLE IF EXISTS "{name}"')


@contextlib.contextmanager
def _roles():
    """Throwaway roles; always removed, grants first."""
    dsn = require_dsn()
    with connect(dsn, autocommit=True) as admin:
        _drop(admin, APP, RET, ADMIN_CREATEROLE, ADMIN_PLAIN, LOGIN_ROLE)
        with admin.cursor() as cur:
            cur.execute(f'CREATE ROLE "{ADMIN_CREATEROLE}" NOLOGIN CREATEROLE')
            cur.execute(f'CREATE ROLE "{ADMIN_PLAIN}" NOLOGIN')
        try:
            yield admin
        finally:
            with admin.cursor() as cur:
                cur.execute("RESET ROLE")
            _drop(admin, APP, RET, ADMIN_CREATEROLE, ADMIN_PLAIN, LOGIN_ROLE)


@pytest.fixture()
def names(monkeypatch):
    monkeypatch.setattr(bootstrap, "APP_ROLE", APP)
    monkeypatch.setattr(bootstrap, "RETENTION_ROLE", RET)


def _as(admin, role):
    with admin.cursor() as cur:
        cur.execute(f'SET ROLE "{role}"')


def _problems(admin, **kw):
    return bootstrap.check_privileges(admin, **kw)


class TestTheDefaultModel:
    def test_a_superuser_needs_nothing_else(self, names):
        with _roles() as admin:
            assert _problems(admin) == []

    def test_createrole_can_create_roles_that_do_not_exist_yet(self, names):
        with _roles() as admin:
            _as(admin, ADMIN_CREATEROLE)
            assert _problems(admin) == []

    def test_a_role_without_createrole_is_refused_with_both_ways_out(self, names):
        with _roles() as admin:
            _as(admin, ADMIN_PLAIN)
            problems = _problems(admin)
            assert len(problems) == 2, problems
            assert all("CREATEROLE" in p and "--roles-managed-externally" in p for p in problems), problems

    def test_createrole_alone_does_not_cover_roles_someone_else_made_and_the_message_says_how_to_fix_it(self, names):
        with _roles() as admin:
            with admin.cursor() as cur:
                cur.execute(f'CREATE ROLE "{APP}" NOLOGIN')  # created by the superuser, not by the administrator
                cur.execute(f'CREATE ROLE "{RET}" NOLOGIN')
            _as(admin, ADMIN_CREATEROLE)
            version = admin.execute("SHOW server_version_num").fetchone()[0]
            problems = _problems(admin)
            if int(version) >= 160000:
                assert len(problems) == 2, problems
                assert all(
                    "ADMIN OPTION" in p and f"GRANT {r} TO {ADMIN_CREATEROLE}" in p
                    for p, r in zip(problems, (APP, RET))
                ), problems
                # the documented fix removes the problem, for exactly that role
                with admin.cursor() as cur:
                    cur.execute("RESET ROLE")
                    cur.execute(f'GRANT "{APP}" TO "{ADMIN_CREATEROLE}" WITH ADMIN OPTION')
                _as(admin, ADMIN_CREATEROLE)
                assert len(_problems(admin)) == 1
                with admin.cursor() as cur:
                    cur.execute("RESET ROLE")
                    cur.execute(f'GRANT "{RET}" TO "{ADMIN_CREATEROLE}" WITH ADMIN OPTION')
                _as(admin, ADMIN_CREATEROLE)
                assert _problems(admin) == []
            else:  # PostgreSQL 15 and earlier: CREATEROLE alone suffices (NOT VERIFIED here: only 16 is installed)
                assert problems == []

    def test_roles_the_administrator_created_itself_are_alterable_end_to_end(self, names):
        with _roles() as admin:
            _as(admin, ADMIN_CREATEROLE)
            assert bootstrap.ensure_roles(admin, app_password="a-pw", retention_password="r-pw") == {
                APP: "created",
                RET: "created",
            }
            assert (
                _problems(admin) == []
            )  # now existing, and made by this administrator: ADMIN OPTION came with creation
            assert bootstrap.ensure_roles(admin, app_password="b-pw", retention_password="s-pw") == {
                APP: "updated",
                RET: "updated",
            }

    def test_a_superuser_target_is_never_managed_from_a_non_superuser(self, names):
        with _roles() as admin:
            with admin.cursor() as cur:
                cur.execute(f'CREATE ROLE "{APP}" NOLOGIN SUPERUSER')
                cur.execute(f'CREATE ROLE "{RET}" NOLOGIN')
            _as(admin, ADMIN_CREATEROLE)
            assert any("is a superuser" in p for p in _problems(admin))


class TestTheExternallyManagedModel:
    def test_it_needs_no_createrole_and_only_verifies(self, names):
        with _roles() as admin:
            with admin.cursor() as cur:
                cur.execute(f"CREATE ROLE \"{APP}\" LOGIN PASSWORD 'x'")
                cur.execute(f"CREATE ROLE \"{RET}\" LOGIN PASSWORD 'y'")
            _as(admin, ADMIN_PLAIN)
            assert _problems(admin, roles_managed_externally=True) == []

    def test_a_missing_or_nologin_role_is_named(self, names):
        with _roles() as admin:
            with admin.cursor() as cur:
                cur.execute(f'CREATE ROLE "{APP}" NOLOGIN')
            problems = _problems(admin, roles_managed_externally=True)
            assert any("cannot log in" in p and APP in p for p in problems), problems
            assert any("does not exist" in p and RET in p for p in problems), problems

    def test_apply_schema_needs_create_on_public(self, names):
        with _roles() as admin:
            with admin.cursor() as cur:
                cur.execute(f"CREATE ROLE \"{APP}\" LOGIN PASSWORD 'x'")
                cur.execute(f"CREATE ROLE \"{RET}\" LOGIN PASSWORD 'y'")
                cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
            try:
                _as(admin, ADMIN_PLAIN)
                problems = _problems(admin, roles_managed_externally=True, apply_schema=True)
                assert any("CREATE on schema public" in p for p in problems), problems
            finally:
                with admin.cursor() as cur:
                    cur.execute("RESET ROLE")
                    cur.execute("GRANT CREATE ON SCHEMA public TO PUBLIC")


class TestTheCommandLine:
    def _dsn_as(self, dsn, user, password):
        from psycopg.conninfo import make_conninfo

        return make_conninfo(dsn, user=user, password=password)

    def test_a_non_owner_administrator_is_refused_before_anything_changes_and_told_how(self, monkeypatch, capsys):
        dsn = require_dsn()
        with _roles() as admin, scratch_database() as scratch:
            with admin.cursor() as cur:
                for stmt in (
                    "DO $$ BEGIN CREATE ROLE clinical_app; EXCEPTION WHEN duplicate_object THEN NULL; END $$",
                    "DO $$ BEGIN CREATE ROLE clinical_retention; EXCEPTION WHEN duplicate_object THEN NULL; END $$",
                ):
                    cur.execute(stmt)
                cur.execute(f"CREATE ROLE \"{LOGIN_ROLE}\" LOGIN CREATEROLE PASSWORD '{LOGIN_PASSWORD}'")
                before = cur.execute(
                    "SELECT rolname, rolpassword IS NULL, rolcanlogin FROM pg_authid WHERE rolname IN ('clinical_app','clinical_retention') ORDER BY 1"
                ).fetchall()
            monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", self._dsn_as(scratch, LOGIN_ROLE, LOGIN_PASSWORD))
            monkeypatch.setenv("CLINICAL_APP_PASSWORD", "new-app-pw")
            monkeypatch.setenv("CLINICAL_RETENTION_PASSWORD", "new-ret-pw")
            version = int(admin.execute("SHOW server_version_num").fetchone()[0])
            code = bootstrap.main([])
            err = capsys.readouterr().err
            if version >= 160000:
                assert code == 2, (code, err)
                assert "NOTHING was changed" in err and "ADMIN OPTION" in err and "permission denied" not in err, err
            after = admin.execute(
                "SELECT rolname, rolpassword IS NULL, rolcanlogin FROM pg_authid WHERE rolname IN ('clinical_app','clinical_retention') ORDER BY 1"
            ).fetchall()
            if version >= 160000:
                assert after == before, "a refused bootstrap must not have touched the roles"
            del dsn

    def test_the_externally_managed_flag_verifies_without_passwords_and_changes_nothing(self, monkeypatch, capsys):
        with _roles() as admin, scratch_database() as scratch:
            with admin.cursor() as cur:
                for stmt in (
                    "DO $$ BEGIN CREATE ROLE clinical_app; EXCEPTION WHEN duplicate_object THEN NULL; END $$",
                    "DO $$ BEGIN CREATE ROLE clinical_retention; EXCEPTION WHEN duplicate_object THEN NULL; END $$",
                ):
                    cur.execute(stmt)
                login_before = dict(
                    admin.execute(
                        "SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname IN ('clinical_app','clinical_retention')"
                    ).fetchall()
                )
                for stmt in (
                    "ALTER ROLE clinical_app LOGIN",
                    "ALTER ROLE clinical_retention LOGIN",
                ):
                    cur.execute(stmt)
                cur.execute(f"CREATE ROLE \"{LOGIN_ROLE}\" LOGIN PASSWORD '{LOGIN_PASSWORD}'")  # NOT createrole
                before = admin.execute(
                    "SELECT rolname, rolpassword FROM pg_authid WHERE rolname IN ('clinical_app','clinical_retention') ORDER BY 1"
                ).fetchall()
            from psycopg.conninfo import make_conninfo

            monkeypatch.setenv(
                "CLINICAL_BOOTSTRAP_DSN", make_conninfo(scratch, user=LOGIN_ROLE, password=LOGIN_PASSWORD)
            )
            monkeypatch.delenv("CLINICAL_APP_PASSWORD", raising=False)
            monkeypatch.delenv("CLINICAL_RETENTION_PASSWORD", raising=False)
            assert bootstrap.main(["--roles-managed-externally"]) == 0
            out = capsys.readouterr().out
            assert "verified (not modified)" in out, out
            after = admin.execute(
                "SELECT rolname, rolpassword FROM pg_authid WHERE rolname IN ('clinical_app','clinical_retention') ORDER BY 1"
            ).fetchall()
            assert after == before, "verification must not change a role or a password"
            for role, could in login_before.items():  # leave the shared cluster as this row found it
                admin.execute(f"ALTER ROLE {role} {'LOGIN' if could else 'NOLOGIN'}")

    def test_an_unreachable_server_is_a_clean_exit_1(self, monkeypatch, capsys):
        monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", "postgresql://u:p@127.0.0.1:1/none")
        monkeypatch.setenv("CLINICAL_APP_PASSWORD", "a")
        monkeypatch.setenv("CLINICAL_RETENTION_PASSWORD", "r")
        assert bootstrap.main([]) == 1
        err = capsys.readouterr().err
        assert "could not connect" in err and "Traceback" not in err, err
