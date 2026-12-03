"""
ONB-41: the platform service sends a candidate password / activation code / backup code to the database as a BIND PARAMETER of a definer function call
(migration 0025). The database must never write it to its log. Measured on PostgreSQL 15, 16 and 17 (docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md):

  * safe at PostgreSQL defaults; pg_stat_activity and pg_stat_statements never hold a parameter value;
  * EXPOSED when `log_statement = 'all'`, or `log_min_duration_statement >= 0` (any threshold that a call can exceed), or
    `log_parameter_max_length_on_error <> 0`, each while `log_parameter_max_length <> 0` (the first two) , and, on PostgreSQL 16+, when `auto_explain`
    is active with `auto_explain.log_parameter_max_length <> 0`;
  * all of these become silent with `log_parameter_max_length = 0`, `log_parameter_max_length_on_error = 0` (default) and
    `auto_explain.log_parameter_max_length = 0`, which a DBA can pin for the role: `ALTER ROLE clinical_platform SET log_parameter_max_length = 0`.

The application cannot change these settings (they are superuser-only) but it CAN read the values in force for its own connection and refuse to send a
secret into a statement that would be logged. `exposures()` reports setting NAMES only (never a value of a credential).
`CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING=1` is an explicit, loud opt-out for development.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, List, Optional

_ENV_ALLOW = "CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING"
_TTL_SECONDS = 300.0
_cache: dict = {}


def _int(value: Optional[str]) -> Optional[int]:
    """Leading integer of a PostgreSQL setting such as '-1', '0' or '250ms'; None when absent / unparsable."""
    if value is None:
        return None
    match = re.match(r"^\s*(-?\d+)", value)
    return int(match.group(1)) if match else None


def _setting(conn: Any, name: str) -> Optional[str]:
    row = conn.execute("SELECT pg_catalog.current_setting(%s, true)", (name,)).fetchone()
    return None if row is None else row[0]


def exposures(conn: Any) -> List[str]:
    """Names of the settings, in force for THIS connection, under which a bind parameter would be written to the server log. Empty = none found."""
    found: List[str] = []
    plen = _int(_setting(conn, "log_parameter_max_length"))
    plen = -1 if plen is None else plen                      # absent on a pre-13 server: treated as unbounded
    elen = _int(_setting(conn, "log_parameter_max_length_on_error"))
    if elen not in (None, 0):
        found.append("log_parameter_max_length_on_error")
    if plen != 0:
        if (_setting(conn, "log_statement") or "none") == "all":
            found.append("log_statement")
        duration = _int(_setting(conn, "log_min_duration_statement"))
        if duration is not None and duration >= 0:
            found.append("log_min_duration_statement")
        for name in ("log_min_duration_sample",):
            sample = _int(_setting(conn, name))
            if sample is not None and sample >= 0 and (_int(_setting(conn, "log_statement_sample_rate") or "0") or 0) != 0:
                found.append(name)
    ae_duration = _int(_setting(conn, "auto_explain.log_min_duration"))
    if ae_duration is not None and ae_duration >= 0:
        ae_len = _int(_setting(conn, "auto_explain.log_parameter_max_length"))     # absent on PostgreSQL 15 (auto_explain never logs parameters there)
        if ae_len is not None and ae_len != 0:
            found.append("auto_explain.log_parameter_max_length")
    return found


def allowed_by_operator() -> bool:
    return os.environ.get(_ENV_ALLOW, "").strip() == "1"


def require_safe(conn: Any, *, now: Optional[float] = None) -> Optional[List[str]]:
    """None when the connection is safe (or the operator opted out); otherwise the exposed setting names. Cached per server connection identity for 5 minutes
    so the check is not paid on every login."""
    if allowed_by_operator():
        return None
    clock = time.monotonic() if now is None else now
    key = id(conn)
    hit = _cache.get(key)
    if hit is not None and clock - hit[0] < _TTL_SECONDS:
        return hit[1] or None
    result = exposures(conn)
    _cache[key] = (clock, result)
    if len(_cache) > 256:
        _cache.clear()
    return result or None
