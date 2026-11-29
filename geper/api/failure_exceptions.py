"""
api/failure_exceptions.py
─────────────────────────

The one place that turns a FAILED submission into its clinical exception (or, when the order is not in the organisation,
into an audit record). Used by the submission worker at the moment of failure and by the retry worker's recovery pass
(WRK-07) for failures whose exception could not be created at the time because the clinical database was unreachable.

Idempotent by construction: `create_or_reopen_exception` reopens an existing open exception for the same order and reason
code instead of creating a second one, so calling this twice for the same failure leaves one exception.

It takes the system session as an ARGUMENT and never mints one: the places that may mint system sessions are pinned by
name (`clinical/tests/test_identity.py::TestStructuralIsolation`).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

logger = logging.getLogger("geper.api.failure_exceptions")

CREATED = "exception"
UNLINKED = "unlinked"


def known_reason_codes() -> list:
    """Every failure code the clinical layer can attach to an order (the closed vocabulary)."""
    from clinical.models.exception import ExceptionReasonCode

    return [code.value for code in ExceptionReasonCode]


def record_failure_exception(
    data_access: Any,
    system_session: Any,
    *,
    submission_id: str,
    order_id: str,
    reason_code: str,
    error_message: str,
) -> str:
    """
    Make sure the failure has its clinical record. Returns `CREATED` when an exception was created or reopened on the
    order, `UNLINKED` when the order is not in the organisation and an audit record was written instead. Raises on any
    database or mapping error (the caller decides whether that is retried).

    An exception hangs off an order IN THIS ORGANISATION. If the order is not there (never named, unknown, or another
    organisation's) there is nothing to attach it to, and trying would be refused by the database and abort the
    transaction. Operators get an audit record instead, and nothing is ever written onto an order that is not this
    organisation's.
    """
    from clinical.models.exception import REASON_CODE_TO_CATEGORY, REASON_CODE_TO_OWNER

    order = data_access.get_order(system_session, uuid.UUID(order_id))
    if order is None:
        data_access.record_unlinked_submission_failure(system_session, submission_id, reason_code, order_id)
        logger.error(
            f"[{submission_id}] Failed with {reason_code} and has no order in its organisation; "
            "recorded in the audit log as submission_failed_unlinked"
        )
        return UNLINKED
    data_access.create_or_reopen_exception(
        system_session,
        uuid.UUID(order_id),
        REASON_CODE_TO_CATEGORY[reason_code].value,
        reason_code,
        error_message,
        REASON_CODE_TO_OWNER[reason_code],
        "system",
    )
    logger.info(f"[{submission_id}] Created exception: {reason_code}")
    return CREATED
