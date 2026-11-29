"""
clinical/bootstrap.py
─────────────────────
Creates the two Postgres login roles that ``clinical/schema.sql`` grants to,
so the schema can be applied to an empty database.

WHY THIS FILE EXISTS AT ALL. ``schema.sql`` carried two comments --
``-- CREATE ROLE clinical_app LOGIN PASSWORD '...';   -- deployment, not here``
and the same for ``clinical_retention`` -- while every GRANT and REVOKE naming
those roles was a real statement. On a database where neither role existed,
applying the schema failed at the first ``GRANT USAGE ON SCHEMA public TO
clinical_app``. The handoff named a "there" that did not exist. This file is
that "there".

WHY THE TEST SUITE DID NOT CATCH IT, which is the part worth remembering: the
``conn`` fixture in ``tests/test_clinical_domain.py`` creates both roles before
applying the schema, so the schema was only ever exercised against a database
that had been prepared by hand. It creates them with neither LOGIN nor a
password, so even the green path never produced a role a service could connect
as. The grants and the refusals verified against those roles are real -- the
privilege model is not in question here -- but the deployment path had never
been run. ``tests/test_bootstrap_empty_database.py`` is the test that would
have caught it, and it deliberately does not use that fixture.

PASSWORDS COME FROM THE OPERATOR, NOT FROM THIS REPOSITORY. There is no secret
store here and this file does not invent one: the two passwords are read from
the environment and have NO DEFAULTS. A missing one is a hard refusal, never a
fallback -- a bootstrap that quietly picks its own password would produce a
database whose credentials nobody knows, which is worse than one that refuses
to be created. How the operator supplies them (a secrets manager, a CI secret,
an interactive shell) is a deployment decision this file deliberately does not
make.

IDEMPOTENT, and deliberately so rather than single-use: a role that already
exists is ALTERed to the supplied password with LOGIN set, not skipped. That
matters beyond re-runs -- it is also what converges a role created the old way
(NOLOGIN, no password, as the test fixture makes them) into one a service can
actually connect as.

PRIVILEGE MODEL (2026-11, see `check_privileges`): a superuser is never required. Default: a role with CREATEROLE that
may also alter any role that already exists (on PostgreSQL 16+ that needs ADMIN OPTION on it). Alternative:
`--roles-managed-externally`, where an administrator creates both roles and this command only verifies them. The
privileges are checked BEFORE any statement runs; a shortfall exits 2 with the exact fix and changes nothing.

RUN IT, against an empty database, as a superuser or a role with CREATEROLE:

    export CLINICAL_BOOTSTRAP_DSN=postgresql://postgres:...@host:5432/clinical
    export CLINICAL_APP_PASSWORD=...
    export CLINICAL_RETENTION_PASSWORD=...
    python -m clinical.bootstrap --apply-schema

``--apply-schema`` then applies ``schema.sql`` in the same connection and the
same transaction, so an empty database reaches a usable state in one command
and a failure leaves nothing half-applied. Without the flag it creates the
roles only, for a deployment that applies the schema by some other route
(``psql -f``, a migration tool). The DSN it connects with is the ADMINISTRATIVE
one; it is not ``CLINICAL_DSN``, which is what the application later connects
with as ``clinical_app``.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from typing import Dict, List

# The role names are fixed identifiers that must match schema.sql's GRANT
# targets exactly. They are not configurable: a deployment that renamed them
# would have to edit the grants too, and then the schema and the bootstrap
# would disagree silently.
APP_ROLE = "clinical_app"
RETENTION_ROLE = "clinical_retention"
# DATA-11 cutover (migrations 0022/0023): the three roles the running application connects as. `APP_ROLE` is retired to operator
# provisioning (INSERT-only on four tables) and `RETENTION_ROLE` binds one organisation per transaction.
WEB_ROLE = "clinical_web"
WORKER_ROLE = "clinical_worker"
AUTH_ROLE = "clinical_auth"
BOUND_ROLES = (WEB_ROLE, WORKER_ROLE, AUTH_ROLE)
# Migration 0024 (onboarding): the SIXTH role, the operator plane of the platform that onboards hospitals. It is NOT part of `BOUND_ROLES` on purpose:
# the three bound roles are all-or-none (an application that runs needs all three), whereas the platform plane is optional (a hospital-on-premises
# deployment may omit it, design D12). Its password is therefore its own optional variable: without it the role stays NOLOGIN, exactly as 0024 creates it.
PLATFORM_ROLE = "clinical_platform"

SCHEMA_PATH = pathlib.Path(__file__).resolve().parent / "schema.sql"

#: Serialises concurrent bootstrap runs (several replicas, or a retried job, starting together). Role DDL is not safe to run
#: twice at once on the same role: the second writer fails with SQLSTATE XX000 "tuple concurrently updated". Measured: eight
#: concurrent `python -m clinical.bootstrap` against one database, three rounds, failed with exit 4 in 3 of 24 runs before this
#: lock. A TRANSACTION-scoped advisory lock (pooler-safe; released by PostgreSQL at commit or rollback). A different key from
#: the migration runner's, so the two never wait on each other.
BOOTSTRAP_ADVISORY_LOCK_KEY = 0x47455042  # "GEPB"

_APP_PASSWORD_ENV = "CLINICAL_APP_PASSWORD"
_RETENTION_PASSWORD_ENV = "CLINICAL_RETENTION_PASSWORD"
_BOOTSTRAP_DSN_ENV = "CLINICAL_BOOTSTRAP_DSN"
_PLATFORM_PASSWORD_ENV = "CLINICAL_PLATFORM_PASSWORD"
_BOUND_PASSWORD_ENVS = {
    WEB_ROLE: "CLINICAL_WEB_PASSWORD",
    WORKER_ROLE: "CLINICAL_WORKER_PASSWORD",
    AUTH_ROLE: "CLINICAL_AUTH_PASSWORD",
}


def _password_verifier(connection, role: str, password: str) -> str:
    """OPS-N12: a SCRAM-SHA-256 verifier for `password`, computed HERE by libpq (PQencryptPasswordConn), not by the server.

    PostgreSQL has no bind parameter for a role password, so the old statement carried the CLEARTEXT password as a literal and any
    server that logs statements (`log_statement` = ddl or all, `log_min_error_statement` after a failed statement, a monitoring
    extension that records query text) wrote it to its log. Sending the verifier instead means the statement text, and so the log,
    holds only a salted, iterated hash -- the same string the server stores in pg_authid. It is a hash, not a secret-free value
    (it permits an offline guess), but it is not the password and cannot be replayed to log in. A SCRAM verifier is accepted for
    SCRAM and md5 `pg_hba` methods alike. The salt is random, so each run stores a different (equally valid) verifier for the same
    password: harmless, the roles are re-set on every run anyway. Raises rather than falling back to the cleartext literal."""
    try:
        raw = connection.pgconn.encrypt_password(password.encode("utf-8"), role.encode("utf-8"), b"scram-sha-256")
    except Exception as exc:  # no connection with a libpq handle, or a libpq without scram support
        raise RuntimeError(
            f"could not compute a SCRAM-SHA-256 verifier for {role}: {type(exc).__name__}; refusing to send the "
            "password to the server as cleartext"
        ) from None
    verifier = raw.decode("ascii")
    if not verifier.startswith("SCRAM-SHA-256$"):
        raise RuntimeError(f"libpq returned an unexpected password hash format for {role}; refusing to continue")
    return verifier


def ensure_roles(
    connection,
    *,
    app_password: str,
    retention_password: str,
    bound_passwords: Dict[str, str] | None = None,
    platform_password: str | None = None,
) -> Dict[str, str]:
    """
    Create or update the two login roles ``schema.sql`` grants to.

    Returns a dict mapping role name to ``"created"`` or ``"updated"``, so a
    caller can report what actually happened rather than assuming. Does not
    commit -- the caller owns the transaction, which is what lets
    ``--apply-schema`` put role creation and schema application in one.

    An empty password is refused rather than passed through: Postgres accepts
    ``PASSWORD ''`` and produces a role that cannot authenticate, which is the
    same silent-nothing this file exists to end.

    `bound_passwords` (DATA-11 cutover) maps any of ``clinical_web`` / ``clinical_worker`` / ``clinical_auth`` to the password its
    LOGIN is given. A role that is not named keeps what the schema gives it: NOLOGIN, so it cannot connect until an administrator
    decides to let it. All three must be named for the application to run in its default (bound) mode.

    `platform_password` (migration 0024) is the password of the optional operator-plane role ``clinical_platform``: given, the role is created or
    altered with LOGIN and that password (the same SCRAM verifier path as the others); not given (None or empty), the role is not touched here and
    stays what the schema makes it, NOLOGIN. An empty STRING is treated as "not given", which is what an unset environment variable looks like.
    """
    from psycopg import sql

    if not app_password:
        raise ValueError(f"{APP_ROLE} password is empty; refusing to create a role that cannot authenticate")
    if not retention_password:
        raise ValueError(f"{RETENTION_ROLE} password is empty; refusing to create a role that cannot authenticate")

    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (BOOTSTRAP_ADVISORY_LOCK_KEY,))

    bound = dict(bound_passwords or {})
    for role, password in bound.items():
        if role not in BOUND_ROLES:
            raise ValueError(f"{role!r} is not one of {BOUND_ROLES}")
        if not password:
            raise ValueError(f"{role} password is empty; refusing to create a role that cannot authenticate")

    result: Dict[str, str] = {}
    for role, password in (
        (APP_ROLE, app_password),
        (RETENTION_ROLE, retention_password),
        *((r, bound[r]) for r in BOUND_ROLES if r in bound),
        *(((PLATFORM_ROLE, platform_password),) if platform_password else ()),
    ):
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
            exists = cur.fetchone() is not None
            # CREATE/ALTER ROLE are utility statements: Postgres does not
            # accept bound parameters in them, so the password operand is
            # composed as a literal by psycopg.sql, which quotes it correctly
            # (passing it through %s would fail at the server, and building
            # the string by hand would be an injection). OPS-N12: the literal
            # is a client-side SCRAM-SHA-256 VERIFIER, never the cleartext
            # password, so a statement log holds only a hash.
            verifier = _password_verifier(connection, role, password)
            if exists:
                cur.execute(
                    sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(verifier))
                )
                result[role] = "updated"
            else:
                cur.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(verifier))
                )
                result[role] = "created"
    return result


def apply_schema(connection) -> None:
    """Apply ``schema.sql`` on an open connection. Does not commit."""
    with connection.cursor() as cur:
        cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))


def check_privileges(connection, *, roles_managed_externally: bool = False, apply_schema: bool = False) -> List[str]:
    """
    READ-ONLY PRIVILEGE PREFLIGHT, run BEFORE any role or schema statement. Returns a list of actionable problems
    (empty = go ahead). It exists because the failure it replaces is `permission denied to alter role`, raised in the
    middle of a transaction, naming nothing.

    THE MINIMUM SUPPORTED PRIVILEGE MODEL (superuser is NEVER required):
      A. DEFAULT. The administrative role may create roles (CREATEROLE) and, for a role that ALREADY exists, must be
         allowed to change it. PostgreSQL 16 changed this: CREATEROLE alone no longer lets a role alter roles it did
         not create, it needs ADMIN OPTION on each one (the creator gets it automatically). On PostgreSQL 15 and
         earlier CREATEROLE alone suffices for any non-superuser role. A superuser passes everything.
      B. `--roles-managed-externally`. An administrator creates `clinical_app` and `clinical_retention` (LOGIN, with
         the passwords the deployment will use) and this command only VERIFIES they exist and can log in. It needs no
         CREATEROLE at all and never changes a role or a password. This is the model for managed services that withhold
         role administration.
      `--apply-schema` additionally needs CREATE on schema public.
    Never granted here as a shortcut: superuser, or ADMIN OPTION on a role the operator did not choose to hand over.
    """
    problems: List[str] = []
    with connection.cursor() as cur:
        cur.execute(
            "SELECT current_user, r.rolsuper, r.rolcreaterole, current_setting('server_version_num')::int "
            "FROM pg_roles r WHERE r.rolname = current_user"
        )
        me, is_super, can_create_role, version = cur.fetchone()
        existing = {}
        for role in (APP_ROLE, RETENTION_ROLE):
            cur.execute("SELECT rolsuper, rolcanlogin FROM pg_roles WHERE rolname = %s", (role,))
            row = cur.fetchone()
            existing[role] = row
        admin_option = {}
        if version >= 160000:
            for role, row in existing.items():
                if row is not None:
                    cur.execute("SELECT pg_has_role(current_user, %s, 'MEMBER WITH ADMIN OPTION')", (role,))
                    admin_option[role] = cur.fetchone()[0]
        cur.execute("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
        can_create_in_public = cur.fetchone()[0]
    connection.rollback()

    for role in (APP_ROLE, RETENTION_ROLE):
        row = existing[role]
        if roles_managed_externally:
            if row is None:
                problems.append(
                    f"role {role} does not exist. With --roles-managed-externally an administrator must create it first "
                    f"(CREATE ROLE {role} LOGIN PASSWORD '...'); this command will not."
                )
            elif not row[1]:
                problems.append(
                    f"role {role} exists but cannot log in (NOLOGIN). An administrator must ALTER ROLE {role} LOGIN."
                )
            continue
        if is_super:
            continue
        if row is None:
            if not can_create_role:
                problems.append(
                    f"{me} cannot create role {role}: it lacks CREATEROLE (and is not a superuser). Either use an "
                    f"administrative role that has CREATEROLE, or have an administrator create {role} and "
                    f"{RETENTION_ROLE if role == APP_ROLE else APP_ROLE} (LOGIN, with passwords) and re-run with "
                    "--roles-managed-externally."
                )
        else:
            if row[0]:
                problems.append(f"role {role} is a superuser; refusing to manage it from a non-superuser role.")
            elif version >= 160000 and not admin_option.get(role, False):
                problems.append(
                    f"role {role} already exists and {me} has no ADMIN OPTION on it. On PostgreSQL 16 and later CREATEROLE "
                    f"does not allow altering a role someone else created. Ask an administrator to run "
                    f"`GRANT {role} TO {me} WITH ADMIN OPTION;`, or set its LOGIN and password themselves and re-run "
                    "with --roles-managed-externally."
                )
            elif version < 160000 and not can_create_role:
                problems.append(f"{me} lacks CREATEROLE, so it cannot alter the existing role {role}.")
    if apply_schema and not can_create_in_public and not is_super:
        problems.append(f"{me} lacks CREATE on schema public, so --apply-schema cannot run. Use the database owner.")
    return problems


def verify_externally_managed_roles(connection) -> Dict[str, str]:
    """The `--roles-managed-externally` outcome: nothing is changed, so every role is reported as verified."""
    return {APP_ROLE: "verified (not modified)", RETENTION_ROLE: "verified (not modified)"}


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        print(
            f"clinical.bootstrap: {name} is not set. It has no default on purpose -- "
            "see this module's docstring on why a bootstrap must refuse rather than "
            "invent a credential.",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m clinical.bootstrap",
        description="Create the clinical_app and clinical_retention login roles that clinical/schema.sql grants to.",
    )
    parser.add_argument(
        "--apply-schema",
        action="store_true",
        help="also apply clinical/schema.sql, in the same transaction as the role creation",
    )
    parser.add_argument(
        "--roles-managed-externally",
        action="store_true",
        help="the two roles already exist (created by an administrator, LOGIN, passwords set there): only verify them, "
        "change nothing, need no CREATEROLE",
    )
    args = parser.parse_args(argv)

    dsn = _require_env(_BOOTSTRAP_DSN_ENV)
    if args.roles_managed_externally:
        app_password = retention_password = ""
        bound_passwords: Dict[str, str] = {}
        platform_password = ""
    else:
        app_password = _require_env(_APP_PASSWORD_ENV)
        retention_password = _require_env(_RETENTION_PASSWORD_ENV)
        # all-or-none: a half-configured set of application roles would start some processes and not others
        named = {role: os.environ.get(env, "") for role, env in _BOUND_PASSWORD_ENVS.items()}
        bound_passwords = {role: value for role, value in named.items() if value}
        platform_password = os.environ.get(_PLATFORM_PASSWORD_ENV, "")
        if bound_passwords and len(bound_passwords) != len(BOUND_ROLES):
            missing = ", ".join(_BOUND_PASSWORD_ENVS[r] for r in BOUND_ROLES if r not in bound_passwords)
            print(
                f"clinical.bootstrap: some of the application-role passwords are set but not all ({missing} missing). "
                "Set all three or none.",
                file=sys.stderr,
            )
            return 1

    import psycopg

    try:
        with psycopg.connect(
            dsn, autocommit=False, prepare_threshold=None
        ) as connection:  # pooler-safe; see migrate.main
            problems = check_privileges(
                connection,
                roles_managed_externally=args.roles_managed_externally,
                apply_schema=args.apply_schema,
            )
            if problems:
                print("clinical.bootstrap: privilege check failed; NOTHING was changed:", file=sys.stderr)
                for problem in problems:
                    print(f"  - {problem}", file=sys.stderr)
                return 2
            if args.roles_managed_externally:
                outcome = verify_externally_managed_roles(connection)
            else:
                outcome = ensure_roles(
                    connection,
                    app_password=app_password,
                    retention_password=retention_password,
                    bound_passwords=bound_passwords,
                    platform_password=platform_password,
                )
            if args.apply_schema:
                apply_schema(connection)
            connection.commit()
    except psycopg.OperationalError as exc:
        print(
            f"clinical.bootstrap: could not connect or the connection failed: {str(exc).splitlines()[0]}",
            file=sys.stderr,
        )
        return 1
    except psycopg.Error as exc:
        message = exc.diag.message_primary if exc.diag and exc.diag.message_primary else str(exc).splitlines()[0]
        print(
            f"clinical.bootstrap: database error (SQLSTATE {exc.sqlstate or '?'}): {message}. Nothing was committed.",
            file=sys.stderr,
        )
        return 4

    for role, what in sorted(outcome.items()):
        print(f"{role}: {what}" if args.roles_managed_externally else f"{role}: {what} (LOGIN, password set)")
    print(f"schema.sql: {'applied' if args.apply_schema else 'not applied (--apply-schema not given)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
