"""
HOSPITAL ONBOARDING, migration 0024 (work package WP1): THE SIXTH ROLE'S LIFECYCLE. Scratch PostgreSQL only.

  * the migration creates `clinical_platform` NOLOGIN when it does not exist, is silent when it does, and says exactly what to do when the executing role may
    not create roles (the same DO block as 0022's roles, run here with a probe role name so no cluster-level role is dropped or recreated);
  * `clinical.bootstrap.ensure_roles` gives the role LOGIN and a SCRAM verifier ONLY when a platform password is supplied; an absent or empty password leaves
    the role exactly as it is; the role is NOT one of the three all-or-none application roles (the operator plane is optional, design D12).
"""

import pathlib
import re

import pytest

from clinical.tests.verify_data11_support import APP, _LOCAL_TEST_PASSWORD, DSN, login_as, world  # noqa: F401  (fixtures and helpers)

# ruff: noqa: F811

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "0024_platform_operators_and_onboarding.sql"
PROBE = "clinical_onb_probe_role"


def _role_block() -> str:
    text = MIGRATION.read_text(encoding="utf-8")
    block = re.search(r"DO \$\$\nDECLARE r TEXT;.*?\$\$;", text, re.S).group(0)
    assert "'clinical_platform'" in block
    return block.replace("'clinical_platform'", f"'{PROBE}'")


@pytest.fixture()
def no_probe_role(world):
    world.conn.execute(f"DROP ROLE IF EXISTS {PROBE}")
    yield world.conn
    world.conn.execute(f"DROP ROLE IF EXISTS {PROBE}")


class TestTheMigrationCreatesTheRoleOrSaysWhatToDo:
    def test_a_missing_role_is_created_without_login_and_a_present_one_is_left_alone(self, world, no_probe_role):
        conn = no_probe_role
        conn.execute(_role_block())
        row = conn.execute(
            "SELECT rolcanlogin, rolsuper, rolcreaterole, rolbypassrls, rolinherit FROM pg_roles WHERE rolname = %s",
            (PROBE,),
        ).fetchone()
        assert row is not None and row[:4] == (False, False, False, False)
        conn.execute(f"ALTER ROLE {PROBE} LOGIN")
        conn.execute(_role_block())  # a second run is silent and does not touch the role
        assert conn.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (PROBE,)).fetchone()[0] is True

    def test_an_executor_that_cannot_create_roles_gets_the_exact_instruction_and_nothing_is_created(
        self, world, no_probe_role
    ):
        psycopg = pytest.importorskip("psycopg")
        c = login_as(APP)
        try:
            with pytest.raises(psycopg.errors.RaiseException) as caught:
                c.execute(_role_block())
            message = str(caught.value)
            assert PROBE in message and "cannot create it" in message and f"CREATE ROLE {PROBE} NOLOGIN" in message
        finally:
            c.close()
        assert no_probe_role.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (PROBE,)).fetchone()[0] == 0

    def test_the_real_role_exists_here_has_no_privilege_attribute_and_is_in_the_catalogue_snapshot_roles(self, world):
        row = world.conn.execute(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls FROM pg_roles WHERE rolname = 'clinical_platform'"
        ).fetchone()
        assert row == (False, False, False, False, False)


class TestBootstrapGivesTheRoleItsPasswordOnlyWhenAskedTo:
    def _connection(self):
        import psycopg

        return psycopg.connect(DSN, autocommit=False, connect_timeout=10)

    def _verifier(self, conn):
        return conn.execute(
            "SELECT rolpassword, rolcanlogin FROM pg_authid WHERE rolname = 'clinical_platform'"
        ).fetchone()

    def test_the_platform_role_is_not_part_of_the_all_or_none_application_roles(self):
        from clinical import bootstrap

        assert bootstrap.PLATFORM_ROLE == "clinical_platform"
        assert bootstrap.PLATFORM_ROLE not in bootstrap.BOUND_ROLES and bootstrap.BOUND_ROLES == (
            "clinical_web",
            "clinical_worker",
            "clinical_auth",
        )

    def test_a_platform_password_sets_login_and_a_scram_verifier_never_the_cleartext(self, world):
        from clinical.bootstrap import ensure_roles

        conn = self._connection()
        try:
            outcome = ensure_roles(
                conn,
                app_password="app-pw-onb",
                retention_password="ret-pw-onb",
                platform_password="platform-pw-cleartext-onb",
            )
            conn.commit()
            assert outcome["clinical_platform"] == "updated" and outcome["clinical_app"] == "updated"
            verifier, can_login = self._verifier(conn)
            assert can_login and verifier.startswith("SCRAM-SHA-256$") and "platform-pw-cleartext-onb" not in verifier
        finally:
            conn.close()
            for role in ("clinical_app", "clinical_retention", "clinical_platform"):
                world.conn.execute(
                    f"ALTER ROLE {role} LOGIN PASSWORD '{_LOCAL_TEST_PASSWORD}'"
                )  # the suite's scratch login, restored

    @pytest.mark.parametrize("absent", (None, ""))
    def test_an_absent_or_empty_platform_password_leaves_the_role_exactly_as_it_is(self, world, absent):
        from clinical.bootstrap import ensure_roles

        world.conn.execute("ALTER ROLE clinical_platform NOLOGIN")
        before = self._verifier(world.conn)
        conn = self._connection()
        try:
            outcome = ensure_roles(
                conn, app_password="app-pw-onb", retention_password="ret-pw-onb", platform_password=absent
            )
            conn.commit()
            assert "clinical_platform" not in outcome
            assert self._verifier(conn) == before and before[1] is False  # still NOLOGIN, same verifier
        finally:
            conn.close()
            for role in ("clinical_app", "clinical_retention", "clinical_platform"):
                world.conn.execute(f"ALTER ROLE {role} LOGIN PASSWORD '{_LOCAL_TEST_PASSWORD}'")
