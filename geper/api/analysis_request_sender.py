"""
geper/api/analysis_request_sender.py
────────────────────────────────────

Staff UI route 4: hand each queued analysis request (clinical table `analysis_requests`, migration 0046) to the Bij AI
interpretation service (`POST /interpretations`, geper/api/main.py), then follow it (`GET /interpretations/{id}`) until the
service reports the run complete or failed, and record what it said.

NOT FOR REAL PATIENT DATA YET. Where the Bij AI service runs (in India or not) and who operates it is an open DPDP processor /
transfer decision. Until it is recorded, this sender is for SYNTHETIC data only, and it refuses to start unless
GEPER_ANALYSIS_SENDER_DATA_CLASS=synthetic says so. That guard is removed only together with the recorded decision.

One pass, per active organisation that has an API key configured:
  1. `claim_due_analysis_requests` (the database re-checks the order and the consent, cancels what may no longer be sent, counts
     the attempt and pushes the next one back, so a sender that dies mid-send leaves the request to be tried again later);
  2. for each claimed request, `POST /interpretations` with `submission_key = "geper-ar-<request_id>"`, so a resend after a crash
     is a REPLAY on the service (200), never a second run. 202/200 -> dispatched. 400 (the service refused the VCF path or the
     body) and 409 (the key is on file with different work) -> failed, with a clinical exception on the order. 401/403 -> retry
     (a key problem an operator fixes; the attempts still run out). 5xx, 429 or no answer -> retry;
  3. for each dispatched request, `GET /interpretations/{id}`: `complete` with an interpretation id -> completed; `failed` or
     `cancelled` -> failed (the service's own worker records the clinical exception for a failed run, so this does not add one).

Configuration (nothing has a default that sends anything):
  BIJ_AI_API_URL                      the service's base URL. https, or http only with ANALYSIS_SENDER_ALLOW_HTTP=1 (a local stack).
  ANALYSIS_SENDER_API_KEYS(_FILE)     "org_uuid:key,org_uuid:key" -- the key the service binds to each organisation
                                      (GEPER_API_KEYS on the service side). An organisation without a key is skipped.
  GEPER_ANALYSIS_SENDER_DATA_CLASS    must be "synthetic" (see above).
  CLINICAL_WORKER_DSN(_FILE)          the clinical database, as the other workers.
  ANALYSIS_SENDER_POLL_INTERVAL       seconds between passes (default 30).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger("geper.api.analysis_request_sender")

SUBMISSION_KEY_PREFIX = "geper-ar-"
DATA_CLASS_ENV = "GEPER_ANALYSIS_SENDER_DATA_CLASS"
API_URL_ENV = "BIJ_AI_API_URL"
API_KEYS_ENV = "ANALYSIS_SENDER_API_KEYS"
ALLOW_HTTP_ENV = "ANALYSIS_SENDER_ALLOW_HTTP"
_HTTP_TIMEOUT_SECONDS = 30
_SYSTEM_SESSION_REUSE_SECONDS = 12 * 3600  # as exception_retry_worker (IDN-13)
_DB_LOSS_LIMIT = 3

# (status code, parsed JSON body or None). Raises OSError when there is no answer at all.
Transport = Callable[[str, str, Dict[str, str], Optional[Dict[str, Any]]], Tuple[int, Optional[Any]]]


class SenderConfigError(ValueError):
    """The sender's configuration is unusable. The message names the variable, never its value."""


def urllib_transport(method: str, url: str, headers: Dict[str, str], body: Optional[Dict[str, Any]]) -> Tuple[int, Optional[Any]]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers={**headers, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310 -- scheme checked in parse_base_url
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


def parse_base_url(value: Optional[str], allow_http: bool) -> str:
    raw = (value or "").strip()
    if not raw:
        raise SenderConfigError(f"{API_URL_ENV} is not set")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.query or parsed.fragment:
        raise SenderConfigError(f"{API_URL_ENV} must be an https URL with no query or fragment")
    if parsed.scheme == "http" and not allow_http:
        raise SenderConfigError(f"{API_URL_ENV} is http; set {ALLOW_HTTP_ENV}=1 only for a local stack")
    return raw.rstrip("/")


def parse_api_keys(value: Optional[str]) -> Dict[uuid.UUID, str]:
    """`org_uuid:key,org_uuid:key` -> {org: key}. A malformed entry is a configuration error naming its position, not its text."""
    keys: Dict[uuid.UUID, str] = {}
    for position, entry in enumerate((value or "").split(","), start=1):
        entry = entry.strip()
        if not entry:
            continue
        org, sep, key = entry.partition(":")
        try:
            org_id = uuid.UUID(org.strip())
        except ValueError:
            raise SenderConfigError(f"{API_KEYS_ENV} entry {position} does not start with an organisation id") from None
        if not sep or not key.strip():
            raise SenderConfigError(f"{API_KEYS_ENV} entry {position} has no key")
        if org_id in keys:
            raise SenderConfigError(f"{API_KEYS_ENV} names an organisation twice (entry {position})")
        keys[org_id] = key.strip()
    if not keys:
        raise SenderConfigError(f"{API_KEYS_ENV} names no organisation")
    return keys


def submission_key(request_id: Any) -> str:
    return f"{SUBMISSION_KEY_PREFIX}{request_id}"


class AnalysisRequestSender:
    def __init__(self, data_access, base_url: str, api_keys: Dict[uuid.UUID, str], transport: Transport = urllib_transport):
        self.data_access = data_access
        self.base_url = base_url
        self.api_keys = dict(api_keys)
        self.transport = transport
        self._stop = threading.Event()
        self.exit_code = 0
        self.heartbeat = None
        self._system_sessions: dict = {}
        self._skipped_logged: set = set()

    def request_stop(self) -> None:
        self._stop.set()

    def run_loop(self, poll_interval: int = 30) -> None:
        logger.info("Starting analysis-request sender loop")
        lost = 0
        while not self._stop.is_set():
            if not self.data_access.ping():
                lost += 1
                logger.error(f"Clinical database unreachable ({lost}/{_DB_LOSS_LIMIT})")
                if lost >= _DB_LOSS_LIMIT:
                    self.exit_code = 1
                    break
                self._stop.wait(poll_interval)
                continue
            lost = 0
            if self.heartbeat is not None:
                self.heartbeat()
            try:
                self.run_once()
            except Exception as exc:  # one bad pass is logged; the loop goes on
                logger.exception(f"Sender pass failed: {type(exc).__name__}")
            self._stop.wait(poll_interval)
        logger.info("Analysis-request sender stopped")

    def _session(self, org_id):
        cached = self._system_sessions.get(org_id)
        if cached is None or time.monotonic() - cached[1] >= _SYSTEM_SESSION_REUSE_SECONDS:
            session = self.data_access._create_system_session(org_id)
            self._system_sessions[org_id] = (session, time.monotonic())
            return session
        return cached[0]

    def run_once(self) -> Dict[str, int]:
        """One pass over every active organisation with a key. Returns counts, for logs and tests."""
        counts = {"dispatched": 0, "completed": 0, "failed": 0, "retry": 0}
        for org_id in self.data_access.list_active_organisation_ids():
            key = self.api_keys.get(org_id)
            if key is None:
                if org_id not in self._skipped_logged:
                    self._skipped_logged.add(org_id)
                    logger.info(f"Organisation {org_id} has no analysis-sender API key; its requests stay queued")
                continue
            try:
                session = self._session(org_id)
                for request in self.data_access.claim_due_analysis_requests(session):
                    counts[self._send(session, key, request)] += 1
                for request in self.data_access.list_dispatched_analysis_requests(session):
                    outcome = self._follow(session, key, request)
                    if outcome:
                        counts[outcome] += 1
            except Exception as exc:
                logger.error(f"Organisation {org_id}: sender pass failed ({type(exc).__name__})")
        return counts

    def _record(self, session, request_id, outcome, **kwargs) -> None:
        if not self.data_access.record_analysis_request_outcome(session, request_id, outcome, **kwargs):
            logger.info(f"Analysis request {request_id}: {outcome} not recorded (its status changed meanwhile)")

    def _send(self, session, key: str, request: Dict[str, Any]) -> str:
        request_id = request["request_id"]
        body = {
            "submission_key": submission_key(request_id),
            "vcf_path": request["vcf_path"],
            "assembly": request["assembly"],
            "sample_ref": request["sample_ref"],
            "consent_ref": str(request["consent_id"]),
            "order_id": str(request["order_id"]),
            "sample_id": str(request["sample_id"]),
        }
        try:
            status, answer = self.transport("POST", f"{self.base_url}/interpretations", {"X-Api-Key": key}, body)
        except OSError:
            self._record(session, request_id, "retry", error_code="bij_ai_unreachable")
            return "retry"
        if status in (200, 202) and isinstance(answer, dict) and isinstance(answer.get("id"), str) and answer["id"]:
            self._record(session, request_id, "dispatched", submission_id=answer["id"][:128])
            return "dispatched"
        if status in (400, 409, 422):
            code = "vcf_path_invalid" if status == 400 else "bij_ai_error_other"
            self._record(session, request_id, "failed", error_code=f"bij_ai_refused_{status}")
            self._exception(session, request, code, f"The interpretation service refused the request (HTTP {status}).")
            return "failed"
        if status in (401, 403):
            logger.error(f"Analysis request {request_id}: the service refused the organisation's API key (HTTP {status})")
            self._record(session, request_id, "retry", error_code="bij_ai_key_refused")
            return "retry"
        self._record(session, request_id, "retry", error_code=f"bij_ai_http_{status}" if 100 <= status <= 599 else "bij_ai_bad_answer")
        return "retry"

    def _follow(self, session, key: str, request: Dict[str, Any]) -> Optional[str]:
        request_id, submission_id = request["request_id"], request["submission_id"]
        url = f"{self.base_url}/interpretations/{urllib.parse.quote(submission_id, safe='')}"
        try:
            status, answer = self.transport("GET", url, {"X-Api-Key": key}, None)
        except OSError:
            return None
        if status != 200 or not isinstance(answer, dict):
            return None
        state = answer.get("status")
        if state == "complete" and answer.get("interpretation_id"):
            try:
                interpretation_id = uuid.UUID(str(answer["interpretation_id"]))
            except ValueError:
                return None
            self._record(session, request_id, "completed", interpretation_id=interpretation_id)
            return "completed"
        if state in ("failed", "cancelled"):
            self._record(session, request_id, "failed", error_code=f"bij_ai_run_{state}")
            return "failed"
        return None

    def _exception(self, session, request: Dict[str, Any], reason_code: str, message: str) -> None:
        from .failure_exceptions import record_failure_exception

        try:
            record_failure_exception(
                self.data_access,
                session,
                submission_id=submission_key(request["request_id"]),
                order_id=str(request["order_id"]),
                reason_code=reason_code,
                error_message=message,
            )
        except Exception as exc:  # the request is already recorded as failed; the exception is best effort and logged
            logger.error(f"Analysis request {request['request_id']}: clinical exception not recorded ({type(exc).__name__})")


def load_config(environ=None) -> Tuple[str, Dict[uuid.UUID, str]]:
    """(base URL, keys by organisation), or SenderConfigError. Refuses to start without the synthetic-data acknowledgement."""
    from clinical import secret_files

    env = os.environ if environ is None else environ
    if (env.get(DATA_CLASS_ENV) or "").strip() != "synthetic":
        raise SenderConfigError(
            f"{DATA_CLASS_ENV} must be 'synthetic': where the Bij AI service runs is an open DPDP decision, and until it is "
            "recorded this sender is for synthetic data only"
        )
    allow_http = (env.get(ALLOW_HTTP_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}
    base_url = parse_base_url(env.get(API_URL_ENV), allow_http)
    try:
        keys = parse_api_keys(secret_files.read(API_KEYS_ENV, env))
    except secret_files.SecretFileError as exc:
        raise SenderConfigError(str(exc)) from None
    return base_url, keys


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    from .service_health import CLINICAL_CONNECT_KWARGS, heartbeat_path, install_stop_handlers, load_secret_files, start_watchdog

    try:
        base_url, keys = load_config()
    except SenderConfigError as exc:
        sys.stderr.write(f"ERROR: refusing to start (analysis_request_sender) -- {exc}\n")
        sys.exit(1)
    problems = load_secret_files()
    for code, message in problems:
        sys.stderr.write(f"ERROR: refusing to start (analysis_request_sender) -- {code}: {message}\n")
    if problems:
        sys.exit(1)

    from clinical import tenancy

    dsn = tenancy.dsn_for("worker")
    if not dsn:
        sys.stderr.write(f"ERROR: refusing to start -- {tenancy.dsn_env_name('worker')} is not set.\n")
        sys.exit(1)
    try:
        import psycopg

        from clinical.data_access import DataAccess

        connection = psycopg.connect(dsn, autocommit=False, **CLINICAL_CONNECT_KWARGS)
        data_access = DataAccess(connection, tenant_mode=tenancy.data_access_mode("worker"))
    except Exception as exc:
        sys.stderr.write(f"ERROR: refusing to start -- initialization failed: {type(exc).__name__}\n")
        sys.exit(1)

    sender = AnalysisRequestSender(data_access, base_url, keys)
    beat_file = heartbeat_path("analysis_request_sender")

    def beat() -> None:
        # The file beat only: the API's store heartbeat (make_heartbeat) lists the services it knows, and this is not one of them.
        try:
            beat_file.write_text(repr(time.time()), encoding="utf-8")
        except OSError:
            pass

    sender.heartbeat = beat
    start_watchdog("analysis_request_sender")
    install_stop_handlers(sender)
    sender.run_loop(poll_interval=int(os.getenv("ANALYSIS_SENDER_POLL_INTERVAL", "30")))
    if sender.exit_code:
        sys.exit(sender.exit_code)


if __name__ == "__main__":
    main()
