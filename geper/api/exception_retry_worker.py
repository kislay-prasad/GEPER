"""
geper/api/exception_retry_worker.py
───────────────────────────────────

Background worker for retrying transient submission failures.

Polls clinical database for exceptions with next_retry_at <= now and:
- Re-attempts failed submissions via exponential backoff
- Escalates to manual review after 6 counted attempts. The backoff schedule is 30, 60, 120, 240, 480, 900 and 900 seconds
  (2730 s, about 45 minutes in all); a pass that finds the previous retry still queued or running is not counted (WRK-08)
- Re-queues associated submissions for reinterpretation by GEPER

This worker runs independently of the submission_worker. Submission failures
trigger exceptions in the clinical database; this worker manages their retry
lifecycle.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path

logger = logging.getLogger("geper.api.exception_retry_worker")

# IDN-13: how long a minted system session is reused. Half the session's 24-hour absolute lifetime, so a reused session
# is never close to expiry and the table gains about two rows per organisation per day instead of thousands.
_SYSTEM_SESSION_REUSE_SECONDS = 12 * 3600

# WRK-07 recovery: a failure whose clinical exception could not be created when it happened (the clinical database was
# unreachable) gets it on a later pass. Bounded on purpose: only failures from the last RECOVERY_WINDOW_DAYS days, and at
# most RECOVERY_PER_PASS per organisation per pass, oldest first.
RECOVERY_WINDOW_DAYS = 7
RECOVERY_PER_PASS = 20
# A row whose exception creation FAILS is not retried on the very next pass: it waits this long (doubling, capped), so a
# permanently failing row cannot occupy the per-pass budget and starve the rows behind it. In memory only: a restart
# starts the clock again, which is harmless because nothing is lost (the row stays unmarked in the store).
_RECOVERY_RETRY_FLOOR_SECONDS = 60.0
_RECOVERY_RETRY_CEILING_SECONDS = 3600.0

# Consecutive passes with the clinical database unreachable before the loop gives up (the process then exits 1).
_DB_LOSS_LIMIT = 3


class ExceptionRetryWorker:
    """Poll and retry transient submission failures."""

    def __init__(self, data_access, submission_store=None):
        """
        Initialize the exception retry worker.

        Args:
            data_access: DataAccess instance for clinical database
            submission_store: Optional SubmissionStore for re-queueing submissions
        """
        self.data_access = data_access
        self.submission_store = submission_store
        self._stop = threading.Event()  # set by a stop signal: the loop ends after the pass it is on
        self.exit_code = 0  # 1 when the loop ended because the clinical database was lost
        self.heartbeat = None  # called on every pass so a supervisor can tell a live loop from a stuck process
        # IDN-13: one system session per organisation, reused. `_create_system_session` mints a NEW `sessions` row on every
        # call and nothing deletes them, so minting one per organisation per 30 s pass accumulated thousands of valid
        # bearer credentials a day. org_id -> (Session, time.monotonic() when minted).
        self._system_sessions: dict = {}
        # WRK-07: submission_id -> (monotonic time before which it is not retried, current delay) for rows whose recovery failed.
        self._recovery_backoff: dict = {}

    def request_stop(self) -> None:
        self._stop.set()

    def run_loop(self, poll_interval: int = 30) -> None:
        """Run the main worker loop.

        Polls for retryable exceptions every poll_interval seconds.

        Args:
            poll_interval: Seconds between polls (default: 30s)
        """
        logger.info("Starting exception retry worker loop")

        lost = 0
        while not self._stop.is_set():
            # No beat while the clinical database is unreachable, and after _DB_LOSS_LIMIT passes in a row the loop
            # ends non-zero so the supervisor starts a process that reconnects (see submission_worker.run_loop).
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
                # Run retry scheduler for all organisations
                # Note: In a multi-tenant deployment, this should iterate over
                # organisations or use a system-level session
                self._process_all_orgs()

                self._stop.wait(poll_interval)

            except KeyboardInterrupt:
                logger.info("Worker interrupted by user")
                break
            except Exception as e:
                logger.exception(f"Worker loop error: {e}")
                self._stop.wait(poll_interval)
        logger.info("Exception retry worker stopped")

    def _process_all_orgs(self) -> None:
        """Process retryable exceptions for all organisations.

        Iterates each organisation, creates a system session, and runs the retry scheduler.
        """

        # Query all organisations
        try:
            # (This used to read `data_access._conn` and a column called `id`; neither exists, so the query failed on
            # every pass, was logged, and the whole retry lifecycle -- retries, escalation, recovery -- never ran.)
            orgs = self.data_access.list_active_organisation_ids()
        except Exception as e:
            logger.error(f"Failed to list organisations: {e}")
            return

        if not orgs:
            logger.debug("No organisations found")
            return

        # Process each organisation
        for org_id in orgs:
            try:
                # System session for this organisation: reused for _SYSTEM_SESSION_REUSE_SECONDS, then re-minted. (The
                # DAO methods called below authorise through the principal's role assignments, not the `sessions` row, so
                # a reused Session object is as valid as a fresh one; re-minting is only housekeeping.)
                cached = self._system_sessions.get(org_id)
                if cached is None or time.monotonic() - cached[1] >= _SYSTEM_SESSION_REUSE_SECONDS:
                    system_session = self.data_access._create_system_session(org_id)
                    self._system_sessions[org_id] = (system_session, time.monotonic())
                else:
                    system_session = cached[0]

                # Run retry scheduler for this organisation
                self.data_access.retry_scheduler(system_session, self.submission_store)
                # And act on any failure an operator has resolved with retry_check since the last pass.
                self.data_access.requeue_resolved_exceptions(system_session, self.submission_store)

                self.recover_failures_without_exception(org_id, system_session)

                logger.debug(f"Processed retry queue for org {org_id}")
            except Exception as e:
                logger.error(f"Error processing org {org_id}: {e}")

    def recover_failures_without_exception(self, org_id, system_session) -> int:
        """
        WRK-07. Give every recent FAILED submission whose clinical exception was never confirmed its exception now. This
        runs only when the pass already reached the clinical database for this organisation, so it is the "database is
        back" moment. It creates records only: it never starts, requeues or re-runs an engine; the existing retry
        scheduler does the requeueing once the (transient) exception exists, and the worker then records the saved
        output instead of running the engine again.

        Idempotent (`create_or_reopen_exception`), bounded (RECOVERY_WINDOW_DAYS, RECOVERY_PER_PASS), scoped to this
        organisation (the store query and the system session are both bound to `org_id`). Returns how many failures were
        given their record on this pass.
        """
        if self.submission_store is None or not hasattr(self.submission_store, "failed_without_exception"):
            return 0
        import time
        from datetime import datetime, timedelta

        from .failure_exceptions import known_reason_codes, record_failure_exception

        since = (datetime.utcnow() - timedelta(days=RECOVERY_WINDOW_DAYS)).isoformat()
        if len(self._recovery_backoff) > 5000:  # bounded memory; losing the delays only brings forward a retry
            self._recovery_backoff.clear()
        recovered = 0
        for submission_id, order_id, reason_code, message in self.submission_store.failed_without_exception(
            str(org_id), since, known_reason_codes(), RECOVERY_PER_PASS
        ):
            wait = self._recovery_backoff.get(submission_id)
            if wait is not None and time.monotonic() < wait[0]:
                continue
            if not self.submission_store.claim_exception_creation(submission_id):
                continue  # another creator holds it or has finished it
            try:
                record_failure_exception(
                    self.data_access,
                    system_session,
                    submission_id=submission_id,
                    order_id=order_id,
                    reason_code=reason_code,
                    error_message=message or "",
                )
                self.submission_store.mark_exception_recorded(submission_id)
                self._recovery_backoff.pop(submission_id, None)
                recovered += 1
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the others
                self.submission_store.release_exception_claim(submission_id)
                delay = min(
                    _RECOVERY_RETRY_CEILING_SECONDS,
                    (wait[1] * 2) if wait is not None else _RECOVERY_RETRY_FLOOR_SECONDS,
                )
                self._recovery_backoff[submission_id] = (time.monotonic() + delay, delay)
                logger.error(
                    f"[{submission_id}] could not create its failure exception yet ({type(exc).__name__}); will retry in {delay:.0f}s"
                )
        if recovered:
            logger.info(f"Recovered {recovered} failure exception(s) for org {org_id}")
        return recovered


def main():
    """Entry point for exception retry worker process."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    # Refuse to start on bad configuration before connecting to anything (api/service_health.py).
    from .service_health import (
        CLINICAL_CONNECT_KWARGS,
        install_stop_handlers,
        make_heartbeat,
        require_valid,
        start_watchdog,
    )

    require_valid("retry_worker")

    # Initialize DataAccess from environment
    data_access = None
    submission_store = None

    try:
        from clinical import tenancy

        # DATA-11 cutover: see geper/api/submission_worker.py -- `clinical_worker` through CLINICAL_WORKER_DSN, never CLINICAL_DSN.
        dsn = tenancy.dsn_for("worker")
        dsn_env = tenancy.dsn_env_name("worker")
        if not dsn:
            # 2026-09-08 (F4): this already refused to run the worker, but
            # returning from main() exits 0 -- which a process supervisor
            # reads as "the job finished successfully", so the retry lifecycle
            # stops dead with nothing restarting it and nothing alerting. The
            # same silent-nothing shape, one layer up. Exit non-zero so the
            # refusal is visible to whatever supervises the process, matching
            # the posture in api/main.py.
            sys.stderr.write(
                f"ERROR: refusing to start -- {dsn_env} is not set. Set it to the clinical database DSN.\n"
            )
            sys.exit(1)

        import psycopg

        connection = psycopg.connect(dsn, autocommit=False, **CLINICAL_CONNECT_KWARGS)
        from clinical.data_access import DataAccess

        data_access = DataAccess(connection, tenant_mode=tenancy.data_access_mode("worker"))
        logger.info("DataAccess initialized")

        # Initialize submission store if path is provided
        store_path = os.getenv(
            "GEPER_SUBMISSION_STORE_PATH",
            str(Path(__file__).parent / ".submissions.db"),
        )
        from .submission_store import SubmissionStore

        submission_store = SubmissionStore(
            store_path, reconcile_on_open=False
        )  # only the interpretation worker reconciles
        logger.info("SubmissionStore initialized")

    except Exception as e:
        # As above: returning here reported a failed startup as a clean run.
        # (SystemExit raised by the CLINICAL_DSN refusal above is a
        # BaseException and deliberately passes through this handler.)
        logger.error(f"Failed to initialize: {e}; exiting")
        sys.stderr.write(f"ERROR: refusing to start -- initialization failed: {e}\n")
        sys.exit(1)

    # Run the worker
    worker = ExceptionRetryWorker(data_access, submission_store)
    worker.heartbeat = make_heartbeat("retry_worker")
    start_watchdog("retry_worker")  # OPS-N06: opt-in (GEPER_WORKER_WATCHDOG=1)
    install_stop_handlers(worker)
    poll_interval = int(os.getenv("EXCEPTION_RETRY_POLL_INTERVAL", "30"))
    worker.run_loop(poll_interval=poll_interval)
    if worker.exit_code:
        sys.exit(worker.exit_code)


if __name__ == "__main__":
    main()
