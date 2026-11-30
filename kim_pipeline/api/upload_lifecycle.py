"""
JOB-14: the lifecycle of uploaded inputs in GEPER_UPLOAD_DIR.

Uploads used to live for ever (`/tmp/geper_uploads` was never cleaned by a run, DELETE or a TTL) and any API-key holder could add
`GEPER_MAX_UPLOAD_MB` per request without bound. Two controls, both settable and both off-switchable (0):

  * a per-key QUOTA (`GEPER_UPLOAD_QUOTA_MB`, default 8192): what one key already has in the directory plus the file it is sending
    may not exceed it. The owner is the first 12 hex characters of the SHA-256 of the API key, carried in the stored file's name
    (`<owner>-<uuid>_<name>`), so no key is ever written to disk and no second index has to be kept in step with the files.
  * a RETENTION sweep (`GEPER_UPLOAD_TTL_HOURS`, default 168): an upload not modified for that long is deleted unless a pending or
    running run still names it. It runs once at start-up and at most every `SWEEP_MIN_INTERVAL` seconds on an upload.

Only files that have the stored-name shape are ever considered; anything else in the directory is left alone.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Iterable, List, Optional

ANONYMOUS_OWNER = "anonymous0"  # dev mode (no GEPER_API_KEYS): everyone shares one allowance
SWEEP_MIN_INTERVAL = 600.0
_STORED_NAME = re.compile(r"^(?P<owner>[0-9a-f]{12}|anonymous0)-[0-9a-f]{32}_")
_LEGACY_NAME = re.compile(
    r"^[0-9a-f]{32}_"
)  # before JOB-14: no owner; swept by age, never counted against anyone

# -inf, not 0.0: time.monotonic() is the host UPTIME on Linux, so on a host up for less than SWEEP_MIN_INTERVAL (a freshly booted CI runner or
# container host) a start of 0.0 made the FIRST upload-triggered sweep look "not yet due" and skip it (found by the first real CI run, 2026-11-30).
_last_sweep = [float("-inf")]


def owner_id(api_key: Optional[str]) -> str:
    if not api_key:
        return ANONYMOUS_OWNER
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def stored_name(owner: str, unique: str, original_name: str) -> str:
    return f"{owner}-{unique}_{original_name}"


def owner_usage_bytes(upload_dir: Path, owner: str) -> int:
    total = 0
    try:
        entries = list(os.scandir(upload_dir))
    except OSError:
        return 0
    for entry in entries:
        match = _STORED_NAME.match(entry.name)
        if match and match.group("owner") == owner and entry.is_file(follow_symlinks=False):
            try:
                total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                pass
    return total


def sweep_expired(
    upload_dir: Path,
    ttl_seconds: float,
    protected: Iterable[str] = (),
    *,
    now: Optional[float] = None,
) -> List[str]:
    """Delete stored-name files older than `ttl_seconds` that are not in `protected` (paths named by live runs). Returns the
    names removed. A `ttl_seconds` of 0 or less deletes nothing."""
    if ttl_seconds <= 0:
        return []
    moment = time.time() if now is None else now
    keep = {os.path.normcase(os.path.abspath(p)) for p in protected if p}
    removed: List[str] = []
    try:
        entries = list(os.scandir(upload_dir))
    except OSError:
        return removed
    for entry in entries:
        if not (_STORED_NAME.match(entry.name) or _LEGACY_NAME.match(entry.name)):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            if moment - entry.stat(follow_symlinks=False).st_mtime < ttl_seconds:
                continue
            if os.path.normcase(os.path.abspath(entry.path)) in keep:
                continue
            os.unlink(entry.path)
            removed.append(entry.name)
        except OSError:
            continue
    return removed


def sweep_if_due(upload_dir: Path, ttl_seconds: float, protected: Iterable[str] = ()) -> List[str]:
    """`sweep_expired`, but at most once per `SWEEP_MIN_INTERVAL` seconds in this process."""
    now = time.monotonic()
    if now - _last_sweep[0] < SWEEP_MIN_INTERVAL:
        return []
    _last_sweep[0] = now
    return sweep_expired(upload_dir, ttl_seconds, protected)
