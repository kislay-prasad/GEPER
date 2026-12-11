"""
DATA-11 cutover (migration 0023) retires the legacy `clinical_app` login and binds `clinical_retention` to one organisation per
transaction. Test modules whose subject is something OTHER than that -- the call-set rules, the report state machine, the FASTQ
registry, an upgrade path -- were written to run the data-access layer as `clinical_app` under its real grants. They keep doing that on
the database as it stood BEFORE the cutover migration: the schema is built, then the 0023 rollback script (which restores the legacy
roles exactly, from the snapshot the migration itself takes) is applied.

What each such module verifies is unchanged; what is NOT verified there is the final state's privileges, and that is asserted
elsewhere: `test_privilege_boundary.py` (the request role under every historical privilege assertion, bound as the application binds it),
`test_stab_data11_application_cutover.py` (all five roles, all 40 tables, the HTTP application) and
`TestTheNewRolesHoldWhatTheLegacyRoleHeld` there, which proves from the snapshot that `clinical_web` and `clinical_worker` hold every
privilege `clinical_app` held, minus exactly the credential tables and the two secret columns.
"""

import pathlib

ROLLBACK_0023 = (
    pathlib.Path(__file__).resolve().parent.parent
    / "migrations_rollback"
    / "0023_application_cutover_legacy_role_retirement.rollback.sql"
)
# MIGRATION 0024 (hospital onboarding) sits ON TOP of 0023: the state "before the cutover" is reached by rolling the migrations back in REVERSE order,
# 0024 first (it narrows `organisations` for the request roles and adds tables whose policies the 0023 rollback would otherwise meet), then 0023.
ROLLBACK_0024 = (
    pathlib.Path(__file__).resolve().parent.parent
    / "migrations_rollback"
    / "0024_platform_operators_and_onboarding.rollback.sql"
)


# MIGRATION 0028 (hospital directory) references `platform_operators`, so it is rolled back before 0024.
ROLLBACK_0028 = (
    pathlib.Path(__file__).resolve().parent.parent
    / "migrations_rollback"
    / "0028_hospital_directory.rollback.sql"
)


ROLLBACK_0029 = ROLLBACK_0028.with_name("0029_order_cancellation_reason.rollback.sql")


ROLLBACK_0030 = ROLLBACK_0028.with_name("0030_patient_login_phone.rollback.sql")


def sql() -> str:
    return ROLLBACK_0030.read_text(encoding="utf-8") + "\n" + ROLLBACK_0029.read_text(encoding="utf-8") + "\n" + ROLLBACK_0028.read_text(encoding="utf-8") + "\n" + ROLLBACK_0024.read_text(encoding="utf-8") + "\n" + ROLLBACK_0023.read_text(encoding="utf-8")


def apply(connection) -> None:
    """Return the schema in `connection` to the state before the cutover migration (a no-op if it already is). Does not commit."""
    with connection.cursor() as cur:
        cur.execute("SELECT to_regclass('clinical_private.legacy_app_grants') IS NOT NULL")
        if cur.fetchone()[0]:
            cur.execute(sql())


def apply_dsn(dsn: str) -> None:
    """The same, for a test that is already running and only needs the legacy roles back before it connects as them."""
    import psycopg

    with psycopg.connect(dsn, autocommit=False) as connection:
        apply(connection)
        connection.commit()
