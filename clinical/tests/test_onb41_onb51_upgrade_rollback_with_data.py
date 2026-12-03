"""
Migration 0025 on a database that ALREADY HOLDS operator credentials (the hospital's case): upgrade 0024 -> 0025 through the real runner, every existing hash
keeps verifying through the database verifier, no existing row is rewritten, the rollback returns the catalogue to the state after 0024 and leaves the data
alone, and a re-apply reproduces the 0025 state. Runs on whatever PostgreSQL major version CLINICAL_TEST_DSN points at (15, 16 and 17 are the measured ones).
"""
from __future__ import annotations

import hashlib
import pathlib
import uuid

from clinical import migrate
from clinical.data_access import BcryptHasher
from clinical.tests.migration_db import connect, scratch_database
from clinical.tests.test_verify_data11_migrations_and_rollback import ROLLBACKS, catalogue_snapshot, diff

HASHER = BcryptHasher(rounds=4)


def _prehash(password: str) -> str:
    import base64
    import hmac

    return base64.b64encode(hmac.new(b"geper.password.prehash.v1", password.encode("utf-8"), hashlib.sha256).digest()).decode()


def _operators_digest(c) -> str:
    rows = c.execute(
        "SELECT operator_id::text || '|' || email || '|' || coalesce(password_hash,'') || '|' || coalesce(totp_secret,'') || '|' || status || '|' || "
        "failed_login_attempts::text || '|' || coalesce(activation_code_hash,'') FROM platform_operators ORDER BY operator_id"
    ).fetchall()
    codes = c.execute("SELECT code_id::text || '|' || code_hash || '|' || coalesce(used_at::text,'') FROM platform_operator_backup_codes ORDER BY code_id").fetchall()
    return hashlib.sha256(repr((rows, codes)).encode()).hexdigest()


def test_upgrade_with_existing_credentials_preserves_them_and_the_rollback_restores_the_catalogue():
    rollback_25 = (ROLLBACKS / "0025_platform_credential_verifier_and_onboarding_audit.rollback.sql").read_text(encoding="utf-8")
    all_migrations = migrate.discover()
    with scratch_database("v25_data") as dsn, connect(dsn) as c:
        migrate.migrate(c, tuple(m for m in all_migrations if m.version <= 24))
        c.commit()
        snap24 = catalogue_snapshot(c)

        cases = {
            "python-2b": ("pw-2b-ünïcode-πass", HASHER.hash("pw-2b-ünïcode-πass")),                    # what the application writes today ($2b$)
            "pgcrypto-2a": ("pw-2a-plain", c.execute("SELECT crypt('pw-2a-plain', gen_salt('bf', 5))").fetchone()[0]),
            "legacy-2y": ("pw-2y-plain", c.execute("SELECT crypt('pw-2y-plain', gen_salt('bf', 5))").fetchone()[0].replace("$2a$", "$2y$", 1)),
            "long-gs256": ("L" * 100, "$gs256$" + HASHER.hash(_prehash("L" * 100)).replace("$2b$", "$2a$", 1)),
            "cost-12": ("pw-cost-12", HASHER.__class__(rounds=12).hash("pw-cost-12")),
        }
        ids = {}
        for name, (_password, hashed) in cases.items():
            ids[name] = c.execute(
                "INSERT INTO platform_operators (operator_id, email, display_name, role, status, password_hash, password_changed_at, totp_secret, totp_enrolled_at, bootstrap_origin) "
                "VALUES (gen_random_uuid(), %s, %s, 'operator_admin', 'active', %s, now(), 'enc-secret', now(), true) RETURNING operator_id",
                (f"{name}@op.test", name, hashed),
            ).fetchone()[0]
            c.execute("INSERT INTO platform_operator_backup_codes (operator_id, code_hash) VALUES (%s, %s)", (ids[name], HASHER.hash(f"backup-{name}")))
        c.commit()
        before = _operators_digest(c)

        assert migrate.migrate(c, tuple(m for m in all_migrations if m.version <= 25)) == (25,)
        c.commit()
        snap25 = catalogue_snapshot(c)
        assert snap25 != snap24
        assert _operators_digest(c) == before, "0025 rewrote an existing credential row"
        assert c.execute("SELECT count(*) FROM platform_operators WHERE activation_code_set IS NOT NULL").fetchone()[0] == len(cases)

        now = c.execute("SELECT now()").fetchone()[0]
        for name, (password, _hashed) in cases.items():
            row = c.execute("SELECT * FROM platform_cred_password_check(%s, %s, %s)", (f"{name}@op.test", password, now)).fetchone()
            assert row is not None and row[4] is True, (name, row)                 # password_ok
            wrong = c.execute("SELECT * FROM platform_cred_password_check(%s, %s, %s)", (f"{name}@op.test", password + "x", now)).fetchone()
            assert wrong is not None and wrong[4] is False, (name, wrong)
        c.rollback()

        # rollback: catalogue back to the state after 0024; every credential row untouched
        c.execute(rollback_25)
        c.commit()
        d = diff(snap24, catalogue_snapshot(c))
        assert d == {}, {k: ([x for x in v[0] if x not in v[1]], [x for x in v[1] if x not in v[0]]) for k, v in d.items()}
        assert _operators_digest(c) == before

        # re-apply is reproducible
        c.execute("DELETE FROM schema_migrations WHERE version = 25")
        c.commit()
        assert migrate.migrate(c, tuple(m for m in all_migrations if m.version <= 25)) == (25,)
        c.commit()
        assert diff(snap25, catalogue_snapshot(c)) == {}
        assert _operators_digest(c) == before
        assert uuid.UUID(str(ids["python-2b"]))
        assert isinstance(ROLLBACKS, pathlib.Path)
