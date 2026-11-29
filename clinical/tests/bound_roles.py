"""
B11 -- run the clinical suite UNDER THE BOUND DATABASE ROLES (opt-in: `CLINICAL_TEST_BOUND_ROLES=1`; the default run is unchanged).

THE GAP THIS CLOSES. `clinical/tests/conftest.py` pins `CLINICAL_TENANT_MODE=legacy` for ~4,800 tests, which call the data-access layer
over the database OWNER's connection (a superuser: no privilege check, no row-level security). Those tests prove behaviour, not that the
behaviour survives the restricted roles the product actually connects as. The cutover suites (`test_stab_data11_*`, `test_verify_data11_*`)
exercise the roles directly but with their own fixtures. This harness runs the EXISTING suite so that the code under test uses the real
restricted roles.

TWO MECHANISMS, ONE SWITCH (`install()` below; nothing else in the suite changes):

  1. DAO LEVEL. `DataAccess.__init__` is wrapped: a data-access object constructed over a superuser connection in the legacy mode gets a
     role-routing connection (`_RoleConnection`), and every PUBLIC method is wrapped so that, for the duration of the outermost call, every
     statement runs under `SET LOCAL ROLE clinical_web | clinical_worker | clinical_auth` with the matching `tenant_mode` (the routing
     table is `bound_roles_classification.py`). Setup and assertions keep using the owner connection, and the SAME TRANSACTION, so
     uncommitted fixture data is visible to the role under test. PostgreSQL then applies the role's table/column/function privileges and its
     row-level-security policies exactly as for a login as that role; `current_user` is the role, definer functions run as their owner.
     WHAT THIS DOES NOT REPRODUCE: per-role connection settings (`ALTER ROLE ... SET`), `pg_hba.conf`, the role's CONNECT/connection
     limits, and `session_user` (still the owner). Real logins are exercised by (2) and by the cutover suites.
     Sessions are REAL bound tokens: `login` runs as `clinical_auth` and mints one (`mint_session`); every later call binds the tenant from
     it (`bind_tenant_by_hash`). A session that a test assembled by hand (a row inserted as the owner, a `Session` without a token) is
     ADOPTED: the owner stamps a fresh token hash on that row, so the role under test still binds from a live token.
  2. HTTP LEVEL. The tenant mode is the production default (bound), the app connects with REAL logins -- `CLINICAL_WEB_DSN`
     (`clinical_web`), `CLINICAL_AUTH_DSN` (`clinical_auth`), `CLINICAL_WORKER_DSN` (`clinical_worker`) -- and the session cookie a test
     presents (a legacy session id the test read off the session it built) is translated to the token minted for that session.

Honest limits are written down in `docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md`: which modules are exempt and why, which methods run as
the owner (fixture builders with no served route), and what the DAO-level mechanism cannot see.
"""

from __future__ import annotations

import base64
import dataclasses
import functools
import hashlib
import inspect
import json
import os
import re
import threading
import uuid
from collections import Counter
from typing import Any, Optional

ENV = "CLINICAL_TEST_BOUND_ROLES"
STATS_ENV = "CLINICAL_TEST_BOUND_ROLES_STATS"  # a JSONL file: one record per test (routed calls per role, owner calls, refusals)
PASSWORD = "not-a-secret-local-test-only"  # the same scratch credential test_privilege_boundary uses
_ROLE = {"web": "clinical_web", "worker": "clinical_worker", "auth": "clinical_auth", "provision": "clinical_app"}
_SESSION_COOKIES = ("clinical_session", "clinical_patient_session")
MFA_ENV = "CLINICAL_TEST_BOUND_ROLES_MFA"  # W9: with CLINICAL_TEST_BOUND_ROLES=1, run with the AUTH-15 mandatory second factor ON (see "MFA" below)


def enabled() -> bool:
    return os.environ.get(ENV, "").strip() not in ("", "0", "false", "False")


def mfa_requested() -> bool:
    """`CLINICAL_TEST_BOUND_ROLES_MFA=1` (only meaningful together with `CLINICAL_TEST_BOUND_ROLES=1`)."""
    return enabled() and os.environ.get(MFA_ENV, "").strip() not in ("", "0", "false", "False")


def mfa_assist_for(nodeid: str, mandatory_mfa_marker: bool) -> bool:
    """Does THIS test run with the mandatory second factor ON and the harness enrolling its users? Not for an exempt test (it runs as in the
    default run), not for a test that carries `@pytest.mark.mandatory_mfa` (it already runs ON and builds its own factors: assisting it would
    enrol the very accounts it asserts are unenrolled), and not for a module / test classified in `MFA_EXEMPT_MODULES` / `MFA_EXEMPT_TESTS`."""
    from clinical.tests import bound_roles_classification as c

    if not mfa_requested() or mandatory_mfa_marker or exemption(nodeid) is not None:
        return False
    module = re.search(r"([^/]+)\.py", nodeid)
    if module and module.group(1) in c.MFA_EXEMPT_MODULES:
        return False
    return not any(fragment in nodeid for fragment in c.MFA_EXEMPT_TESTS)


# ── the token registry: legacy session id -> the bound token minted for it ───────────────────────────────────────────────────────

_TOKENS: dict[str, str] = {}
_LOCK = threading.RLock()


def _remember(session: Any) -> None:
    token = getattr(session, "token", None)
    if token:
        with _LOCK:
            _TOKENS[str(session.session_id)] = token


def token_for(session_id: Any) -> Optional[str]:
    with _LOCK:
        return _TOKENS.get(str(session_id))


# ── per-test counters ────────────────────────────────────────────────────────────────────────────────────────────────────────────

_STATE = threading.local()
CALLS: Counter = Counter()  # (role, method) -> calls, whole session
REFUSED = Counter()  # exception class name of every call that raised under a routed role
_CURRENT: Counter = Counter()  # this test


def reset_test_counters() -> None:
    _CURRENT.clear()


def test_counters() -> dict[str, int]:
    return dict(_CURRENT)


# ── the role-routing connection ──────────────────────────────────────────────────────────────────────────────────────────────────


DETECT_ENV = "CLINICAL_TEST_BOUND_ROLES_DETECT"  # a JSON file: statements that ran under a request/worker role in an UNBOUND transaction
_DETECT = bool(os.environ.get(DETECT_ENV))
_UNBOUND: Counter = Counter()
_LAST_CALL: dict[str, str] = {}


def dump_unbound() -> None:
    path = os.environ.get(DETECT_ENV)
    if not path or not _UNBOUND:
        return
    existing: dict[str, int] = {}
    try:
        with open(path, encoding="utf-8") as handle:
            existing = json.load(handle)
    except (OSError, ValueError):
        pass
    for key, count in _UNBOUND.items():
        text = json.dumps(list(key))
        existing[text] = existing.get(text, 0) + count
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(existing, handle)
    _UNBOUND.clear()


SQL_ENV = "CLINICAL_TEST_BOUND_ROLES_SQL"  # a JSON file: every distinct statement text the data-access layer ran, per role, with its count
_SQL: Counter = Counter()


TRACE_ENV = (
    "CLINICAL_TEST_BOUND_ROLES_TRACE"  # a text file: every statement in order, with the role it ran under (triage aid)
)


def _trace(text: str) -> None:
    trace = os.environ.get(TRACE_ENV)
    if trace:
        with open(trace, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def _record_sql(role: Optional[str], sql: Any) -> None:
    _trace(f"[{role}] {' '.join(str(sql).split())[:220]}")
    if role is None or not os.environ.get(SQL_ENV):
        return
    text = (
        sql
        if isinstance(sql, str)
        else getattr(sql, "as_string", lambda *_: repr(sql))(None)
        if hasattr(sql, "as_string")
        else repr(sql)
    )
    _SQL[(role, " ".join(str(text).split()))] += 1


HTTP_ENV = "CLINICAL_TEST_BOUND_ROLES_HTTP"  # a JSON file: (method, path, status) -> count of every request the TestClient made under the harness
_HTTP: Counter = Counter()


def dump_http() -> None:
    path = os.environ.get(HTTP_ENV)
    if not path or not _HTTP:
        return
    existing: dict[str, int] = {}
    try:
        with open(path, encoding="utf-8") as handle:
            existing = json.load(handle)
    except (OSError, ValueError):
        pass
    for key, count in _HTTP.items():
        text = json.dumps(list(key))
        existing[text] = existing.get(text, 0) + count
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(existing, handle)
    _HTTP.clear()


def dump_sql() -> None:
    path = os.environ.get(SQL_ENV)
    if not path or not _SQL:
        return
    existing: dict[str, int] = {}
    try:
        with open(path, encoding="utf-8") as handle:
            existing = json.load(handle)
    except (OSError, ValueError):
        pass
    for (role, text), count in _SQL.items():
        key = json.dumps([role, text])
        existing[key] = existing.get(key, 0) + count
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(existing, handle)
    _SQL.clear()


class _RoleCursor:
    def __init__(self, owner: "_RoleConnection", cursor: Any) -> None:
        self._owner, self._cursor = owner, cursor

    def execute(self, *args: Any, **kwargs: Any) -> "_RoleCursor":
        self._owner._arm()
        _record_sql(self._owner.role, args[0] if args else kwargs.get("query"))
        if _DETECT:
            self._owner.detect_unbound(args[0] if args else kwargs.get("query"))
        self._cursor.execute(*args, **kwargs)
        return self

    def executemany(self, *args: Any, **kwargs: Any) -> Any:
        self._owner._arm()
        _record_sql(self._owner.role, args[0] if args else kwargs.get("query"))
        return self._cursor.executemany(*args, **kwargs)

    def __enter__(self) -> "_RoleCursor":
        return self

    def __exit__(self, *exc: Any) -> None:
        self._cursor.close()

    def __iter__(self) -> Any:
        return iter(self._cursor)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)


class _RoleConnection:
    """Delegates to the real (owner) connection; while a role is active, runs every statement under it."""

    def __init__(self, real: Any) -> None:
        self._real = real
        self.role: Optional[str] = None
        self.depth = 0
        self._armed = False

    # the role is applied TRANSACTION-LOCALLY: a rollback inside the call (the data-access layer rolls back on every refusal and then
    # writes the refusal's audit row) drops it, so it is re-applied before the next statement. It can never leak into the owner's
    # fixture code: a commit or rollback ends it, and `finish()` resets it when the call returns inside an open transaction.
    def _arm(self) -> None:
        if self.role is None or self._armed or self._real.closed:
            return  # (a closed connection: the statement fails exactly as it would without the harness, e.g. `ping()` answers False)
        from psycopg.pq import TransactionStatus

        status = self._real.info.transaction_status
        if status == TransactionStatus.INERROR:
            return  # the statement will fail with the transaction's own error; do not mask it
        with self._real.cursor() as c:
            c.execute(f"SET ROLE {self.role}" if self._real.autocommit else f"SET LOCAL ROLE {self.role}")
        self._armed = True

    def cursor(self, *args: Any, **kwargs: Any) -> _RoleCursor:
        return _RoleCursor(self, self._real.cursor(*args, **kwargs))

    def commit(self) -> None:
        _trace("-- COMMIT")
        try:
            self._real.commit()
        finally:
            if not self._real.autocommit:
                self._armed = False

    def rollback(self) -> None:
        _trace("-- ROLLBACK")
        try:
            self._real.rollback()
        finally:
            if not self._real.autocommit:
                self._armed = False

    def detect_unbound(self, sql: Any) -> None:
        """Diagnostic (CLINICAL_TEST_BOUND_ROLES_DETECT=<file>): a statement a request/worker role runs in a transaction that is NOT bound to
        a tenant. Such a statement sees no rows and writes none (row-level security fails closed) -- the tenant-binding invariant is that
        there are none of these in a correct application. Records (method, statement) for the census."""
        text = " ".join(str(sql).split())
        if self.role not in ("clinical_web", "clinical_worker") or "bind_tenant" in text or "worker_job_bind" in text:
            return
        if text.upper().startswith(
            ("SET ", "RESET ", "SAVEPOINT", "RELEASE", "ROLLBACK", "SELECT PUBLIC.BOUND_TENANT")
        ):
            return
        from psycopg.pq import TransactionStatus

        if self._real.info.transaction_status == TransactionStatus.INERROR:
            return
        with self._real.cursor() as c:
            c.execute("SELECT public.bound_tenant()")
            bound = c.fetchone()[0]
        if bound is None:
            _UNBOUND[(_LAST_CALL.get("name", "?"), text[:240])] += 1

    def begin(self, role: str) -> None:
        self.role, self._armed = role, False

    def finish(self) -> None:
        from psycopg.pq import TransactionStatus

        try:
            if self._armed:
                status = self._real.info.transaction_status
                if self._real.autocommit or status == TransactionStatus.INTRANS:
                    with self._real.cursor() as c:
                        c.execute("RESET ROLE")
        except Exception:  # noqa: BLE001 -- an aborted transaction: the owner's rollback ends the role with it
            pass
        finally:
            self.role, self._armed = None, False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def _is_owner_connection(connection: Any) -> bool:
    """True for a live psycopg connection whose login is a superuser (the tests' owner connection). Leaves its transaction state as it
    found it (a probe that opened a transaction would break a test that later switches `autocommit`)."""
    try:
        if not hasattr(connection, "cursor") or not hasattr(connection, "info") or getattr(connection, "closed", True):
            return False
        was_idle = connection.info.transaction_status.name == "IDLE"
        with connection.cursor() as cur:
            cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            row = cur.fetchone()
        if was_idle and not connection.autocommit:
            connection.rollback()
        return bool(row and row[0])
    except Exception:  # noqa: BLE001
        return False


# ── what role a call runs as ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _route(name: str, args: tuple, kwargs: dict) -> str:
    from clinical.data_access import Session
    from clinical.tests import bound_roles_classification as c

    if name in c.OWNER_METHODS:
        return "owner"
    if name in c.PROVISION_METHODS:
        return "provision"
    if name in c.AUTH_METHODS:
        return "auth"
    if name in c.WORKER_METHODS:
        return "worker"
    from clinical.data_access import PatientSession

    carriers = [a for a in (*args, *kwargs.values()) if isinstance(a, (Session, PatientSession))]
    if any(isinstance(a, Session) and a.system for a in carriers):
        return "worker"
    if name.startswith("_") and (not carriers or name not in _BINDING_PRIVATE):
        # an internal helper a test calls directly: when it carries no audit/binding decorator (or no session) nothing binds a tenant
        # for it, and in production it only ever runs INSIDE a routed public call (which this suite also runs bound). Owner, and counted.
        return "owner"
    return "web"


def _adopt(owner_connection: Any, session: Any) -> Any:
    """A staff/patient session object the test built by hand (no token): the OWNER stamps a fresh token hash on its row, so the role
    under test binds from a live token like every other request. Returns the object unchanged when no live row backs it."""
    from clinical.data_access import PatientSession, Session
    from clinical.session_tokens import encode_token, new_token, token_hash

    if isinstance(session, Session):
        _enrol_session_user(owner_connection, session)
    if getattr(session, "token", None):
        return session
    known = token_for(session.session_id)
    if known:
        _CURRENT["adapt:legacy_session_id_to_token"] += 1
        return dataclasses.replace(session, token=known)
    if isinstance(session, Session) and session.system:
        return session
    raw = new_token()
    table = "patient_sessions" if isinstance(session, PatientSession) else "sessions"
    try:
        cur = owner_connection.cursor()
        try:
            cur.execute(
                f"UPDATE {table} SET token_hash = %s WHERE session_id = %s AND token_hash IS NULL",  # noqa: S608
                (token_hash(raw), session.session_id),
            )
            if cur.rowcount != 1:
                return session
        finally:
            cur.close()
    except Exception:  # noqa: BLE001 -- not a session row the owner can stamp: the role under test refuses it, as it should
        return session
    token = encode_token(raw)
    with _LOCK:
        _TOKENS[str(session.session_id)] = token
    _CURRENT["adapt:adopted_hand_built_session"] += 1
    return dataclasses.replace(session, token=token)


def _translate_args(owner_connection: Any, name: str, args: tuple, kwargs: dict) -> tuple[tuple, dict]:
    from clinical.data_access import PatientSession, Session

    def one(value: Any) -> Any:
        if isinstance(value, (Session, PatientSession)):
            return _adopt(owner_connection, value)
        return value

    if name in ("session_valid", "patient_session_valid"):
        first = args[0] if args else kwargs.get("session_id")
        translated = token_for(first) if isinstance(first, (uuid.UUID, str)) else None
        if translated is None and isinstance(first, (uuid.UUID, str)) and _looks_like_uuid(first):
            translated = _stamp_row_token(owner_connection, name, first)
        if translated is not None:
            _CURRENT["adapt:session_valid_id_to_token"] += 1
            if args:
                args = (translated, *args[1:])
            else:
                kwargs = {**kwargs, "session_id": translated}
        return args, kwargs
    return tuple(one(a) for a in args), {k: one(v) for k, v in kwargs.items()}


def _looks_like_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError):
        return False


def _stamp_row_token(owner_connection: Any, method: str, session_id: Any) -> Optional[str]:
    """`session_valid(<the row id of a session the test inserted>)`: stamp a token on that row and present it."""
    from clinical.session_tokens import encode_token, new_token, token_hash

    raw = new_token()
    table = "patient_sessions" if method == "patient_session_valid" else "sessions"
    try:
        cur = owner_connection.cursor()
        try:
            cur.execute(
                f"UPDATE {table} SET token_hash = %s WHERE session_id = %s AND token_hash IS NULL",  # noqa: S608
                (token_hash(raw), str(session_id)),
            )
            if cur.rowcount != 1:
                return None
            if _ACTIVE.mfa and table == "sessions":
                cur.execute("SELECT user_id FROM sessions WHERE session_id = %s", (str(session_id),))
                owner_row = cur.fetchone()
                if owner_row is not None:
                    _ensure_enrolled(owner_connection, owner_row[0])
        finally:
            cur.close()
    except Exception:  # noqa: BLE001
        return None
    token = encode_token(raw)
    with _LOCK:
        _TOKENS[str(session_id)] = token
    return token


# ── MFA (W9): the mandatory second factor ON ─────────────────────────────────────────────────────────────────────────────────────
#
# `CLINICAL_TEST_BOUND_ROLES_MFA=1` (with `CLINICAL_TEST_BOUND_ROLES=1`) removes the suite's per-test MFA pin (`_staff_mfa_is_off_unless_asked`
# in conftest.py), so `_STAFF_MFA_MANDATORY` is True, the PRODUCTION default: no session at login for an account without an enrolled factor, no
# surviving session, no gated action. The older tests build users with a password only. The harness does what a finished enrolment would, at
# the moment the account is first USED, and nothing else:
#   * `_ensure_enrolled`: an account with no factor gets a random TOTP secret, encrypted with the test key, and `totp_enrolled_at` (the
#     owner writes the row, in the test's own transaction for the DAO level, over a separate autocommit connection for HTTP);
#   * a staff login that presents no code (DAO `login`, or `POST /auth/login`) gets the CURRENT code for that account;
#   * `totp_last_used_step` is cleared before each such login: the replay guard (a step is accepted once) would otherwise refuse the 2nd..Nth
#     login of one account inside one 30-second step, which dozens of tests do. The replay guard itself, the enrolment flow, recovery and the
#     refusals of unenrolled accounts are asserted by the tests that carry `@pytest.mark.mandatory_mfa` (not assisted) and by
#     test_b11_http_real_login_bound_roles.py.
# A test that presents a code of its own is never touched.

MFA_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode(
    "ascii"
)  # the key every test of the suite that enrols a factor uses
_SECRETS: dict[str, str] = {}  # user_id -> the TOTP secret this harness enrolled
_CIPHERTEXT: dict[
    str, str
] = {}  # user_id -> what was stored for it (a different stored value means the test replaced the factor)
_MFA_HTTP: dict[str, Any] = {}  # one owner connection (autocommit) for the HTTP-level assistance
_HTTP_ENROLMENTS: Counter = Counter()


def _cipher() -> Any:
    from clinical.data_access import FernetSecretCipher

    return FernetSecretCipher([MFA_KEY])


def _owner_http_connection() -> Any:
    import psycopg

    connection = _MFA_HTTP.get("conn")
    if connection is None or connection.closed:
        connection = psycopg.connect(os.environ["CLINICAL_TEST_DSN"], autocommit=True, connect_timeout=10)
        connection.execute(
            "SET lock_timeout = '5s'"
        )  # never hang a test on a row the test's own open transaction holds
        _MFA_HTTP["conn"] = connection
    return connection


def _ensure_enrolled(owner_connection: Any, user_id: Any) -> Optional[str]:
    """Give the account a factor if it has none; returns the secret this harness holds for it (None when the account was enrolled by someone
    else, or does not exist). System accounts are not staff and are never enrolled."""
    import pyotp
    from psycopg.pq import TransactionStatus

    uid = str(user_id)
    secret = pyotp.random_base32()
    cipher = (
        getattr(_STATE, "cipher", None) or _cipher()
    )  # the layer under test's own cipher (a test may inject a stand-in)
    done = False
    sql = (
        "UPDATE users SET totp_secret = %s, totp_enrolled_at = now(), totp_last_used_step = NULL "
        "WHERE user_id = %s AND totp_secret IS NULL AND NOT is_system_account"
    )
    try:
        if owner_connection.info.transaction_status == TransactionStatus.INERROR:
            return None
        guarded = not owner_connection.autocommit
        with owner_connection.cursor() as cur:
            if guarded:
                cur.execute("SAVEPOINT w9_mfa_enrol")  # a failure here must not abort the test's own transaction
            try:
                stored_text = cipher.encrypt(secret)
                cur.execute(sql, (stored_text, uid))
                done = cur.rowcount == 1
                if not done and uid in _SECRETS:
                    # enrolled earlier: is it still OUR factor? (a test that enrols or replaces one itself makes the registry stale)
                    cur.execute("SELECT totp_secret FROM users WHERE user_id = %s", (uid,))
                    row = cur.fetchone()
                    if row is None or row[0] != _CIPHERTEXT.get(uid):
                        _SECRETS.pop(uid, None)
                        _CIPHERTEXT.pop(uid, None)
            except Exception:  # noqa: BLE001
                if guarded:
                    cur.execute("ROLLBACK TO SAVEPOINT w9_mfa_enrol")
                return None
            finally:
                if guarded and owner_connection.info.transaction_status != TransactionStatus.INERROR:
                    cur.execute("RELEASE SAVEPOINT w9_mfa_enrol")
    except Exception:  # noqa: BLE001
        return None
    if done:
        _SECRETS[uid] = secret
        _CIPHERTEXT[uid] = stored_text
        return secret
    return _SECRETS.get(
        uid
    )  # already enrolled: by this harness earlier (the secret is known) or by the test itself (unknown: no assistance)


def _login_code(owner_connection: Any, email: Any, org_id: Any, now: Any = None) -> Optional[str]:
    """The current code for the account `(org_id, email)`, enrolling it first when it has no factor and clearing the replay mark."""
    import datetime as _dt

    import pyotp

    try:
        with owner_connection.cursor() as cur:
            cur.execute("SELECT user_id FROM users WHERE org_id = %s AND email = %s", (str(org_id), str(email)))
            row = cur.fetchone()
    except Exception:  # noqa: BLE001
        return None
    if row is None:
        return None
    secret = _ensure_enrolled(owner_connection, row[0])
    if secret is None:
        return None
    try:
        with owner_connection.cursor() as cur:
            cur.execute(
                "UPDATE users SET totp_last_used_step = NULL WHERE user_id = %s AND totp_last_used_step IS NOT NULL",
                (str(row[0]),),
            )  # conditional: a row that needs no change is not locked (parallel logins of one account must not queue behind the harness)
    except Exception:  # noqa: BLE001
        return None
    moment = now or _dt.datetime.now(_dt.timezone.utc)
    code = pyotp.TOTP(secret).at(moment)
    verifier = getattr(_STATE, "verifier", None)
    if verifier is not None:
        try:
            accepted = verifier.matching_step(secret, code, moment) is not None
        except Exception:  # noqa: BLE001
            accepted = False
        if not accepted and getattr(verifier, "VALID", None):
            code = verifier.VALID  # a test's stand-in verifier that accepts one known code
    return code


def _assist_dao_login(dao: Any, owner_connection: Any, args: tuple, kwargs: dict) -> tuple[tuple, dict]:
    if args[3] if len(args) > 3 else kwargs.get("totp_code"):
        return args, kwargs  # the test presents a code of its own
    email = args[0] if args else kwargs.get("email")
    org_id = args[1] if len(args) > 1 else kwargs.get("org_id")
    if email is None or org_id is None:
        return args, kwargs
    if getattr(dao, "_cipher", None) is None:
        dao._cipher = _cipher()  # a DataAccess built before the harness was active (module-scoped fixtures)
    code = _login_code(owner_connection, email, org_id, dao._clock.now())
    if code is None:
        return args, kwargs
    _CURRENT["adapt:mfa_login_code"] += 1
    if len(args) > 3:
        return (*args[:3], code, *args[4:]), kwargs
    return args, {**kwargs, "totp_code": code}


def _assist_dao_login_resolving(dao: Any, owner_connection: Any, args: tuple, kwargs: dict) -> tuple[tuple, dict]:
    """MIGRATION 0024 (hospital onboarding): `login_resolving(email, password, org_id=None, totp_code=None, ...)`, the login that may name no
    organisation. The harness supplies the current authenticator code exactly as for `login`, once the ACCOUNT is known: the given `org_id`, or, when
    none is given, the ONE account the address resolves to (an address with accounts in several organisations gets no assistance: the call is answered
    `organisation_choice_required` before any code is looked at, and the retry names the organisation)."""
    names = ("email", "password", "org_id", "totp_code")
    given = dict(zip(names, args))
    given.update({k: v for k, v in kwargs.items() if k in names})
    if given.get("totp_code") or given.get("email") is None:
        return args, kwargs
    org_id = given.get("org_id")
    if org_id is None:
        try:
            with owner_connection.cursor() as cur:
                cur.execute(
                    "SELECT org_id FROM users WHERE lower(email) = lower(%s) AND NOT is_system_account LIMIT 2", (str(given["email"]),)
                )
                found = cur.fetchall()
        except Exception:  # noqa: BLE001
            return args, kwargs
        if len(found) != 1:
            return args, kwargs
        org_id = found[0][0]
    if getattr(dao, "_cipher", None) is None:
        dao._cipher = _cipher()
    code = _login_code(owner_connection, given["email"], org_id, dao._clock.now())
    if code is None:
        return args, kwargs
    _CURRENT["adapt:mfa_login_code"] += 1
    if len(args) > 3:
        return (*args[:3], code, *args[4:]), kwargs
    return args, {**kwargs, "totp_code": code}


def _assist_unwrapped_login(dao: Any, args: tuple, kwargs: dict) -> tuple[tuple, dict]:
    """A `DataAccess` the test built over its OWN real role connection (the cutover / verification modules): it is not routed, so the account
    is enrolled and its code computed over the separate autocommit owner connection (the data those modules log in with is committed: a
    real-role connection could not see it otherwise)."""
    if (args[3] if len(args) > 3 else kwargs.get("totp_code")) or len(args) < 2 and not kwargs:
        return args, kwargs
    email = args[0] if args else kwargs.get("email")
    org_id = args[1] if len(args) > 1 else kwargs.get("org_id")
    if email is None or org_id is None:
        return args, kwargs
    if getattr(dao, "_cipher", None) is None:
        dao._cipher = _cipher()
    _STATE.cipher, _STATE.verifier = getattr(dao, "_cipher", None), getattr(dao, "_totp", None)
    try:
        code = _login_code(_owner_http_connection(), email, org_id, dao._clock.now())
    except Exception:  # noqa: BLE001
        _MFA_HTTP.pop("conn", None)
        return args, kwargs
    if code is None:
        return args, kwargs
    _CURRENT["adapt:mfa_login_code_own_connection"] += 1
    if len(args) > 3:
        return (*args[:3], code, *args[4:]), kwargs
    return args, {**kwargs, "totp_code": code}


def _assist_http_login(request: Any) -> None:
    """`POST /auth/login` with a body that carries no `totp_code`: add the current one for that account."""
    if request.method != "POST" or request.url.path != "/auth/login":
        return
    _STATE.cipher = _STATE.verifier = None  # the app's own (production) cipher and verifier
    try:
        raw = getattr(request, "_content", None)
        if raw is None:
            raw = request.read()
        body = json.loads(raw)
    except Exception:  # noqa: BLE001
        return
    if not isinstance(body, dict) or body.get("totp_code") or "email" not in body or "org_id" not in body:
        return
    try:
        code = _login_code(_owner_http_connection(), body["email"], body["org_id"])
    except Exception:  # noqa: BLE001
        _MFA_HTTP.pop("conn", None)
        return
    if code is None:
        return
    _CURRENT["adapt:mfa_http_login_code"] += 1
    data = json.dumps({**body, "totp_code": code}).encode()
    import httpx

    request.stream = httpx.ByteStream(data)
    request._content = data
    request.headers["content-length"] = str(len(data))


def _enrol_session_user(owner_connection: Any, session: Any) -> None:
    if _ACTIVE.mfa and not getattr(session, "system", False) and getattr(session, "user_id", None) is not None:
        _ensure_enrolled(owner_connection, session.user_id)


def enrol_accounts_when_mfa_is_on(connection: Any, *user_ids: Any) -> None:
    """WPfix (hospital onboarding test-infrastructure pass). The harness enrols an account at the moment a ROUTED call first uses it
    (`_adopt` / `_enrol_session_user`). A test that builds its `DataAccess` over its OWN restricted-role connection in its OWN scratch
    database (`SET ROLE clinical_app`, hand-built `Session` objects for accounts that never log in; e.g. the 0012/0013 upgrade-path test)
    is not routed, so nothing enrols its accounts and, with the mandatory second factor ON (`CLINICAL_TEST_BOUND_ROLES_MFA=1`), the first gated act
    is refused by `_enforce_second_factor`. That test is about the upgrade path, not the factor, so it enrols the accounts it acts as through
    THIS function, on the owner connection, before it drops to the role. The enrolment is the harness's own (`_ensure_enrolled`: a real,
    encrypted secret and `totp_enrolled_at`); a no-op in every run where the option is off (default and plain bound runs are unchanged)."""
    if not _ACTIVE.mfa:
        return
    for user_id in user_ids:
        _ensure_enrolled(connection, user_id)


# ── installation ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

_ORIGINALS: dict[str, Any] = {}


class _Active:
    on = False  # process-global on purpose: a handler thread of the TestClient must see the test's setting
    mfa = False  # the mandatory second factor is ON for this test and the harness enrols its users (W9)


_ACTIVE = _Active()


def _wrap_method(name: str, original: Any) -> Any:
    @functools.wraps(original)
    def routed(self: Any, *args: Any, **kwargs: Any) -> Any:
        proxy = getattr(self, "_bound_roles_proxy", None)
        if proxy is None and _ACTIVE.mfa and name == "login":
            args, kwargs = _assist_unwrapped_login(self, args, kwargs)
        if proxy is None or proxy.depth > 0 or not _ACTIVE.on:
            return original(
                self, *args, **kwargs
            )  # not under a role, or a nested call inside the outermost routed call
        kind = _route(name, args, kwargs)
        if kind == "owner":
            _CURRENT[f"owner:{name}"] += 1
            CALLS[("owner", name)] += 1
            proxy.depth = (
                1  # its nested calls are part of the owner-level fixture builder: they must not be routed on their own
            )
            try:
                built = original(self, *args, **kwargs)
                if _ACTIVE.mfa and name == "create_user" and built is not None:
                    # W9: a fixture-built account gets its factor at once, in the creating thread: a test that then races several
                    # logins of it in parallel must not find the harness enrolling it (a row write) inside the race
                    _STATE.cipher, _STATE.verifier = getattr(self, "_cipher", None), getattr(self, "_totp", None)
                    _ensure_enrolled(proxy._real, built)
                return built
            finally:
                proxy.depth = 0
        previous_mode = self._tenant_mode
        real = proxy._real
        if _ACTIVE.mfa:
            _STATE.cipher, _STATE.verifier = getattr(self, "_cipher", None), getattr(self, "_totp", None)
        args, kwargs = _translate_args(real, name, args, kwargs)
        if _ACTIVE.mfa and name == "login":
            args, kwargs = _assist_dao_login(self, real, args, kwargs)
        elif _ACTIVE.mfa and name == "login_resolving":
            args, kwargs = _assist_dao_login_resolving(self, real, args, kwargs)
        proxy.depth = 1
        proxy.begin(_ROLE[kind])
        self._tenant_mode = kind
        _CURRENT[f"{kind}:{name}"] += 1
        CALLS[(kind, name)] += 1
        _LAST_CALL["name"] = f"{kind}:{name}"
        if os.environ.get(TRACE_ENV):
            with open(os.environ[TRACE_ENV], "a", encoding="utf-8") as handle:
                handle.write(f"== {kind}:{name}\n")
        try:
            result = original(self, *args, **kwargs)
        except BaseException as exc:
            REFUSED[type(exc).__name__] += 1
            raise
        finally:
            self._tenant_mode = previous_mode
            proxy.depth = 0
            proxy.finish()
        from clinical.data_access import PatientSession as _PatientSession
        from clinical.data_access import Session as _Session

        if isinstance(
            result, (_Session, _PatientSession)
        ):  # login, patient_login, complete_second_factor_enrolment, session_valid ...
            _remember(result)
        return result

    routed._bound_roles_wrapped = True  # type: ignore[attr-defined]
    return routed


def _wrap_retention_method(name: str, original: Any) -> Any:
    @functools.wraps(original)
    def routed(self: Any, *args: Any, **kwargs: Any) -> Any:
        proxy = getattr(self, "_bound_roles_proxy", None)
        if proxy is None or proxy.depth > 0 or not _ACTIVE.on:
            return original(self, *args, **kwargs)
        proxy.depth = 1
        proxy.begin("clinical_retention")
        _CURRENT[f"retention:{name}"] += 1
        CALLS[("retention", name)] += 1
        try:
            return original(self, *args, **kwargs)
        except BaseException as exc:
            REFUSED[type(exc).__name__] += 1
            raise
        finally:
            proxy.depth = 0
            proxy.finish()

    return routed


#: private methods whose decorators bind the tenant (so a test calling one directly is a legitimate outermost call); filled by install()
_BINDING_PRIVATE: set[str] = set()


def _binds_tenant(fn: Any) -> bool:
    """Does CALLING this method bind the tenant? Only two decorators do: `@transactional` (the outermost one) and `@auditable` when it
    audits (`auditable=True` or a denials-only wrapper). `@auditable(auditable=False)` returns the function straight away, so a read
    method carrying only that decorator reaches the database UNBOUND (clinical/data_access.py, `if not auditable and not
    audit_denials_only: return func(...)`). Read from the decorators' code objects and closures, not from names."""
    from clinical import data_access as da

    transactional_code = da.transactional(lambda self: None).__code__
    auditable_code = da.auditable("a", "b")(lambda self: None).__code__
    depth = 0
    while fn is not None and depth < 12:
        code = getattr(fn, "__code__", None)
        free = dict(zip(getattr(code, "co_freevars", ()), (c.cell_contents for c in (fn.__closure__ or ()))))
        if code is transactional_code:
            return True
        if code is auditable_code:
            if free.get("auditable") or free.get("audit_denials_only"):
                return True
            fn = free.get("func")
        else:
            nxt = getattr(fn, "__wrapped__", None)
            fn = nxt if nxt is not None else free.get("func")
        depth += 1
    return False


def install() -> None:
    """Idempotent. Wrap `DataAccess` (and `RetentionPrincipal`) so objects built over a superuser connection run under restricted roles."""
    if _ORIGINALS:
        return
    from clinical import retention
    from clinical.data_access import DataAccess

    _ORIGINALS["init"] = DataAccess.__init__
    original_init = DataAccess.__init__

    @functools.wraps(original_init)
    def init(self: Any, connection: Any, *args: Any, **kwargs: Any) -> None:
        mode = kwargs.get("tenant_mode", "legacy")
        wrapped = connection
        if mode == "legacy" and not isinstance(connection, _RoleConnection) and _is_owner_connection(connection):
            wrapped = _RoleConnection(connection)
        original_init(self, wrapped, *args, **kwargs)
        self._bound_roles_proxy = wrapped if wrapped is not connection else None
        if _ACTIVE.mfa and self._bound_roles_proxy is not None and getattr(self, "_cipher", None) is None:
            self._cipher = (
                _cipher()
            )  # W9: the layer that verifies the harness's factors needs the key the harness encrypted them with

    DataAccess.__init__ = init  # type: ignore[method-assign]
    for name, fn in list(vars(DataAccess).items()):
        if not inspect.isfunction(fn) or (name.startswith("__") and name.endswith("__")):
            continue  # PRIVATE methods are routed too: a test that calls one directly is the outermost call, and the tenant binding
            # happens in the outermost decorated call (a nested call passes through it), so a private entry point must bind as `web`
        _ORIGINALS[name] = fn
        if name.startswith("_") and _binds_tenant(fn):
            _BINDING_PRIVATE.add(name)
        setattr(DataAccess, name, _wrap_method(name, fn))

    # the retention principal: a test hands it the owner connection; it runs as `clinical_retention`, bound per organisation
    _ORIGINALS["retention_init"] = retention.RetentionPrincipal.__init__
    original_retention_init = retention.RetentionPrincipal.__init__

    @functools.wraps(original_retention_init)
    def retention_init(self: Any, connection: Any, *args: Any, **kwargs: Any) -> None:
        proxy = None
        if not isinstance(connection, _RoleConnection) and _is_owner_connection(connection):
            proxy = _RoleConnection(connection)
            connection = proxy
            kwargs = {**kwargs, "tenant_mode": "bound"}
        original_retention_init(self, connection, *args, **kwargs)
        self._bound_roles_proxy = proxy

    for name, fn in list(vars(retention.RetentionPrincipal).items()):
        if inspect.isfunction(fn) and not name.startswith("_"):
            _ORIGINALS[f"retention.{name}"] = fn
            setattr(retention.RetentionPrincipal, name, _wrap_retention_method(name, fn))

    retention.RetentionPrincipal.__init__ = retention_init  # type: ignore[method-assign]
    _install_cookie_translation()


def _install_cookie_translation() -> None:
    """HTTP: a test presents the session id it read off the session it built; the bound app wants the token minted for it."""
    try:
        from starlette import testclient
    except Exception:  # noqa: BLE001
        return
    transport = testclient._TestClientTransport
    if "cookie" in _ORIGINALS:
        return
    original = transport.handle_request
    _ORIGINALS["cookie"] = original

    @functools.wraps(original)
    def handle_request(self: Any, request: Any) -> Any:
        if _ACTIVE.mfa:
            _assist_http_login(request)
        header = request.headers.get("cookie")
        if header and _ACTIVE.on:
            pieces = []
            for piece in header.split(";"):
                key, sep, value = piece.strip().partition("=")
                if sep and key in _SESSION_COOKIES:
                    translated = token_for(value.strip().strip('"'))
                    if translated is not None:
                        _CURRENT["adapt:cookie_to_token"] += 1
                        value = translated
                pieces.append(f"{key}={value}" if sep else key)
            request.headers["cookie"] = "; ".join(pieces)
        authorization = request.headers.get("authorization")
        if authorization and _ACTIVE.on and authorization.lower().startswith("bearer "):
            translated = token_for(authorization[7:].strip())
            if translated is not None:
                _CURRENT["adapt:cookie_to_token"] += 1
                request.headers["authorization"] = f"Bearer {translated}"
        response = original(self, request)
        if _ACTIVE.on and os.environ.get(HTTP_ENV):
            _HTTP[(request.method, request.url.path, int(response.status_code))] += 1
        if _ACTIVE.on and response.status_code >= 500:
            shape = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "{id}", request.url.path)
            _CURRENT[f"http5xx:{response.status_code}:{request.method} {shape}"] += 1
        return response

    transport.handle_request = handle_request  # type: ignore[method-assign]


def uninstall() -> None:
    from clinical import retention
    from clinical.data_access import DataAccess

    if not _ORIGINALS:
        return
    for name, fn in list(_ORIGINALS.items()):
        if name == "init":
            DataAccess.__init__ = fn  # type: ignore[method-assign]
        elif name == "retention_init":
            retention.RetentionPrincipal.__init__ = fn  # type: ignore[method-assign]
        elif name.startswith("retention."):
            setattr(retention.RetentionPrincipal, name.split(".", 1)[1], fn)
        elif name == "cookie":
            from starlette import testclient

            testclient._TestClientTransport.handle_request = fn  # type: ignore[method-assign]
        else:
            setattr(DataAccess, name, fn)
    _ORIGINALS.clear()


def activate(on: bool, mfa: bool = False) -> None:
    _ACTIVE.on = on
    _ACTIVE.mfa = bool(on and mfa)


# ── the HTTP-level environment ───────────────────────────────────────────────────────────────────────────────────────────────────


def role_dsn(base_dsn: str, role: str) -> str:
    from psycopg.conninfo import make_conninfo

    return make_conninfo(base_dsn, user=role, password=PASSWORD)


def ensure_login_roles(base_dsn: str, roles: tuple = ("clinical_web", "clinical_worker", "clinical_auth")) -> None:
    """Make the request roles loginable with the scratch password (roles are cluster-wide and survive `DROP SCHEMA public`). Called once per
    session for all five roles, and before every test that runs on the bound environment for the three request roles ONLY: a module that
    sets `clinical_app` / `clinical_retention` passwords for itself keeps them."""
    import psycopg

    with psycopg.connect(base_dsn, autocommit=True, connect_timeout=10) as conn:
        for role in roles:
            conn.execute(f"DO $$ BEGIN CREATE ROLE {role}; EXCEPTION WHEN duplicate_object THEN NULL; END $$;")
            conn.execute(f"ALTER ROLE {role} LOGIN PASSWORD '{PASSWORD}'")  # noqa: S608


def bound_environment(monkeypatch: Any, base_dsn: str, mfa_assist: bool = False) -> None:
    """The production default: bound tenant mode, one real DSN per role."""
    ensure_login_roles(
        base_dsn
    )  # tests that exercise role provisioning change the cluster-wide role passwords; restore the scratch ones
    monkeypatch.delenv("CLINICAL_TENANT_MODE", raising=False)
    monkeypatch.setenv("CLINICAL_WEB_DSN", role_dsn(base_dsn, "clinical_web"))
    monkeypatch.setenv("CLINICAL_AUTH_DSN", role_dsn(base_dsn, "clinical_auth"))
    monkeypatch.setenv("CLINICAL_WORKER_DSN", role_dsn(base_dsn, "clinical_worker"))
    if mfa_assist:
        monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", MFA_KEY)  # the app decrypts the factors the harness enrols (W9)


# ── classification lookup ────────────────────────────────────────────────────────────────────────────────────────────────────────


def exemption(nodeid: str) -> Optional[str]:
    from clinical.tests import bound_roles_classification as c

    module = re.search(r"([^/]+)\.py", nodeid)
    name = module.group(1) if module else ""
    if name in c.EXEMPT_MODULES:
        return c.EXEMPT_MODULES[name]
    for suffix, reason in c.EXEMPT_TESTS.items():
        if nodeid.endswith(suffix) or suffix in nodeid:
            return reason
    return None


def write_stats(path: str, record: dict) -> None:
    with _LOCK, open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def _sha(text: str) -> str:  # pragma: no cover - helper kept for the coverage generator
    return hashlib.sha256(text.encode()).hexdigest()
