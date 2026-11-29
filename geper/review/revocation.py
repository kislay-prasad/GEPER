"""
review/revocation.py
────────────────────

RPT-13 (founder decision, Option A): how a report retraction reaches the signed files that are ALREADY on disk.

THE CONSTRAINT. The signed results JSON and PDFs cannot be stamped: the signed manifest hashes them, and "the approved report stays
byte-identical" is the point of how retraction was modelled. So the signal is a SEPARATE record next to the run: a REVOCATION
NOTICE (`geper_revocation_notice.json`), signed with the same Ed25519 machinery as the manifest (review/manifest_signing.py), plus
an audit-log line that names it (so deleting the file is itself evidence, see `revocation_state`).

WHO WRITES IT. Any credentialed local operation that LEARNS from the clinical service that the run's report is retracted writes it,
automatically: `refresh-revision`, a LIMS export of a linked run (which always reads the status first and FAILS CLOSED if it cannot),
and `list-pending` with credentials. It is written once (idempotent) and never removed by this code.

WHO CHECKS IT, FIRST. Every local gate reads the notice before anything else it believes: `require_reviewed` (and so every
automated consumer), the LIMS export (JSON and CSV), `list-pending`, `status`, and `approve`/`prepare`/`finalise`/`override`/
`record-artifacts`. THE PRESENCE OF A NOTICE REFUSES, WHATEVER ITS CONTENT OR SIGNATURE: a retraction is never undone (ruling E5), so
the safe reading of a forged, damaged or wrongly signed notice is still "refuse" (a forger can only block, never release). The
signature says WHO WROTE it and that it is genuine; `revocation_state` reports whether it verifies.

THE NOTICE CARRIES NO CLINICAL CONTENT: ids, times and one FIXED non-clinical sentence. The retraction reason stays on the server.

THE RESIDUAL, STATED. A copy of the signed PDF/JSON that someone already took elsewhere (an e-mail attachment, a USB stick, a LIMS
that already imported it) cannot be recalled by anything this tool does; the notice protects the run directory and every GEPER
consumer of it. Deleting the notice together with the audit log leaves a directory that looks as it did before the retraction,
until the next credentialed check against the clinical service (the server is authoritative for a linked run).
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from review import manifest_signing as _signing
from utils.exceptions import SignoffError

REVOCATION_NOTICE_FILENAME = "geper_revocation_notice.json"
_AUDIT_LOG_FILENAME = "geper_signoff_audit.log"
_REVISION_STATUS_FILENAME = "report_revision_status.json"
AUDIT_ACTION = "revocation_notice_written"

NOTICE_TEXT = (
    "This report has been withdrawn by the laboratory and is no longer valid. Do not rely on it, export it or forward it. "
    "Contact the laboratory or the clinician."
)
REFUSAL_MESSAGE = (
    "{consumer} refused: this report has been RETRACTED (withdrawn by the laboratory) and is no longer valid. A retracted report "
    "is not used, exported or forwarded. The signed files in this directory are unchanged and still read 'reviewed' because they "
    "are never altered after sign-off; the withdrawal is recorded in '" + REVOCATION_NOTICE_FILENAME + "'."
)


def notice_path(output_dir: str) -> str:
    return os.path.join(output_dir, REVOCATION_NOTICE_FILENAME)


def _audit_path(output_dir: str) -> str:
    return os.path.join(output_dir, _AUDIT_LOG_FILENAME)


def _audit_records_notice(output_dir: str) -> bool:
    """True when the audit log has a `revocation_notice_written` line. An unreadable log proves nothing (False)."""
    try:
        with open(_audit_path(output_dir), "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get("action") == AUDIT_ACTION:
                    return True
    except (OSError, ValueError):
        return False
    return False


def _status_file_says_retracted(output_dir: str) -> bool:
    try:
        with open(os.path.join(output_dir, _REVISION_STATUS_FILENAME), "r", encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError):
        return False
    return isinstance(record, dict) and record.get("is_retracted") is True


def revocation_state(output_dir: str) -> Dict[str, Any]:
    """
    What this directory says about a retraction, never more. `revoked` is True when ANY of: the notice file exists (even if
    unreadable or wrongly signed), the audit log records a notice that is no longer there (`notice_missing`), or the last
    `refresh-revision` record says retracted. `signature` is `verified` | `unsigned` | `invalid:<code>` | `unreadable` | None (no
    notice file). Reads only.
    """
    path = notice_path(output_dir)
    present = os.path.lexists(path)
    state: Dict[str, Any] = {
        "revoked": False,
        "sources": [],
        "signature": None,
        "key_id": None,
        "report_id": None,
        "recorded_at": None,
    }
    if present:
        state["revoked"] = True
        state["sources"].append("revocation_notice")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                notice = json.load(fh)
        except (OSError, ValueError):
            state["signature"] = "unreadable"
            notice = None
        if isinstance(notice, dict):
            state["report_id"] = notice.get("report_id")
            state["recorded_at"] = notice.get("recorded_at")
            if not isinstance(notice.get("signature"), dict):
                state["signature"] = "unsigned"
            else:
                try:
                    check = _signing.verify_body(_signing.PURPOSE_REVOCATION, notice, output_dir)
                    state["signature"] = "verified"
                    state["key_id"] = check.key_id
                except _signing.ManifestSignatureError as exc:
                    state["signature"] = f"invalid:{exc.code}"
        elif state["signature"] is None:
            state["signature"] = "unreadable"
    elif _audit_records_notice(output_dir):
        state["revoked"] = True
        state["sources"].append("notice_missing")
    if _status_file_says_retracted(output_dir):
        state["revoked"] = True
        state["sources"].append("refresh_status_file")
    return state


def is_revoked(output_dir: str) -> bool:
    return bool(revocation_state(output_dir)["revoked"])


def require_no_revocation_notice(output_dir: str, consumer: str = "This system") -> None:
    """THE local gate, called FIRST by every consumer. Raises `SignoffError` (one fixed, non-clinical message) when the run's
    report is recorded as retracted. READ-ONLY."""
    if is_revoked(output_dir):
        raise SignoffError(REFUSAL_MESSAGE.format(consumer=consumer))


def write_revocation_notice(
    output_dir: str,
    *,
    org_id: str,
    interpretation_id: str,
    report_id: str,
    retracted_at: Optional[str],
    checked_at: str,
    actor_user_id: Optional[str] = None,
    source: str = "clinical_service",
) -> Dict[str, Any]:
    """
    Record, next to the run, that the clinical service says the report is retracted. IDEMPOTENT: an existing notice is never
    rewritten (returns `created: False`). Signed when this host can sign; otherwise written UNSIGNED (still refusing: see the
    module docstring) and the result says `signed: False` with the reason code. Never raises for a signing problem; raises
    `SignoffError` only if the file cannot be written at all.
    """
    path = notice_path(output_dir)
    if os.path.lexists(path):
        return {"created": False, "path": path}
    try:
        with open(os.path.join(output_dir, "geper_results.json"), "rb") as results_fh:
            results_sha: Optional[str] = hashlib.sha256(results_fh.read()).hexdigest()
    except OSError:
        results_sha = None
    body: Dict[str, Any] = {
        "kind": "geper_report_revocation_notice",
        "version": 1,
        "notice": NOTICE_TEXT,
        "status": "retracted",
        "org_id": str(org_id),
        "interpretation_id": str(interpretation_id),
        "report_id": str(report_id),
        "retracted_at": retracted_at,
        "checked_at": checked_at,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "recorded_by_user_id": actor_user_id,
        "source": source,
        "results_json_sha256": results_sha,
    }
    signed = False
    signing_problem: Optional[str] = None
    try:
        document: Dict[str, Any] = {**body, "signature": _signing.sign_body(_signing.PURPOSE_REVOCATION, body, output_dir)}
        signed = True
    except _signing.ManifestSignatureError as exc:
        signing_problem = exc.code
        document = {**body, "signature": None}
    data = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        fd, tmp = tempfile.mkstemp(prefix=".revocation-", dir=output_dir)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        raise SignoffError(f"The revocation notice could not be written to '{output_dir}': {exc}") from exc
    sha = hashlib.sha256(data).hexdigest()
    with open(_audit_path(output_dir), "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "action": AUDIT_ACTION,
                    "report_id": str(report_id),
                    "notice_sha256": sha,
                    "signed": signed,
                    "signing_problem": signing_problem,
                    "source": source,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
            + "\n"
        )
        fh.flush()
        os.fsync(fh.fileno())
    return {"created": True, "path": path, "sha256": sha, "signed": signed, "signing_problem": signing_problem}


def record_from_status(output_dir: str, status: Any, actor_user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Write the notice from a validated `ReportRevisionStatus` when (and only when) it says retracted. Best effort for callers that
    must not fail because of it: returns None when not retracted, else the `write_revocation_notice` result. A write failure is
    re-raised as `SignoffError` (callers that are themselves refusing may ignore it)."""
    if not getattr(status, "is_retracted", False):
        return None
    block = status.retraction or {}
    return write_revocation_notice(
        output_dir,
        org_id=status.org_id,
        interpretation_id=status.interpretation_id,
        report_id=status.report_id,
        retracted_at=str(block.get("retracted_at")) if block.get("retracted_at") else None,
        checked_at=status.checked_at,
        actor_user_id=actor_user_id,
    )


__all__: List[str] = [
    "REVOCATION_NOTICE_FILENAME",
    "NOTICE_TEXT",
    "revocation_state",
    "is_revoked",
    "require_no_revocation_notice",
    "write_revocation_notice",
    "record_from_status",
]
