# C1 analysis: controlled cancellation (decisions 2 and 14) versus immediate safety retraction (decision 7)

Status: **analysis only. Nothing in this document is implemented.** Written during Batch 2 from the code as it stands; no database was used for it.

## 1. The question

Decision 2 (DATA-03 / DATA-04 / TST-N01): order cancellation and consent withdrawal must *stop queued jobs, safely interrupt running jobs, prevent new interpretation, preserve audit history, and keep already released reports subject to retention*.
Decision 14 (RPT-03): *the engine result may be recorded as a draft; approval and release are blocked* after withdrawal or cancellation (implemented in Batch 1).
Decision 7 (RPT-04): *immediate controlled safety retraction of an already released report by an authorised person, with mandatory audit, notifications and subsequent review, not delayed by the ordinary approval workflow.*

Asked: can cancellation be implemented as a workflow **separate** from retraction, **without changing either approved decision**?

**Short answer: yes, for retraction versus cancellation, and yes for decision 2 versus 14 once one reading is confirmed.** There are really two separate questions, and only the second needs you.

## 2. Question A: cancellation/withdrawal versus safety retraction. No conflict; they act on different things.

| | Cancellation / withdrawal (decision 2) | Safety retraction (decision 7) |
|---|---|---|
| Trigger | Orderer cancels an order; staff record a consent withdrawal | An authorised person judges a *released or approved* report unsafe |
| Acts on | the order (`orders.state='cancelled'`), the consent (`withdrawn_at`), the SQLite **submission queue** (queued / running jobs), draft and under-review reports | one report, by appending a `report_retractions` row (append-only, never reversible) |
| Report states it touches | `draft`, `under_review`, `approved` (approval/release refused) | `approved`, `released` only |
| Code | `cancel_order`, `withdraw_consent`, `_require_report_consent_and_order_active` (approve and release), the worker | `retract_report` |
| Reads consent / order state? | **yes** | **no** (verified: `retract_report` takes the report lock, checks state in (`approved`, `released`), reason, not-already-retracted, replacement same patient; it never reads consent or order state) |
| Affected by the new two-person rule? | approval only | **no** (the rule is in `_approve_report` only; retraction needs the Approver role and nothing about who prepared the report) |

Points where they could collide, each checked:

1. **Retracting after a withdrawal or cancellation.** Works today and must keep working. The RPT-03 check is in `_approve_report` and `_release_report` only. A test in this batch pins it (see section 5).
2. **Retraction that names a replacement.** A replacement is a *new* report. If "prevent new interpretation" were applied to replacements, a safety retraction with a replacement could be blocked for a patient who withdrew consent. Retraction does not require a replacement (`replacement_report_id` is optional), so a safety retraction can always be made without one. Decision for the future cancellation work: **never make retraction depend on a replacement**, and do not apply the new-interpretation block to `retract_report`.
3. **"Keep already released reports subject to retention"** (decision 2) is compatible with retraction: cancellation must not delete, hide or alter a released report or its `release_events`, and must not touch `report_retractions`. Retention remains governed by `retention_days` and the retention principal, unchanged.
4. **Jobs.** Retraction never touches the submission queue. Cancellation never touches `reports` rows in `approved`/`released` state. No shared write set.
5. **Audit.** Both use the existing append-only audit trail. Cancellation adds audit rows; it removes none (decision 2: preserve history).

So the two can be implemented as **two independent workflows** with the boundary: *cancellation acts upstream of release and never changes a released report; retraction acts on an approved or released report and never reads consent or order state*. Neither approved decision needs to change.

## 3. Question B: decision 2 versus decision 14, the in-flight job. One reading needs your confirmation.

Today's job life cycle (SQLite store `queued -> running -> complete | failed | interrupted`; status is free text, no CHECK constraint, so a new status needs no PostgreSQL migration):

| Moment of withdrawal/cancellation | Today | Decision 2 wants | Decision 14 wants |
|---|---|---|---|
| Job **queued**, not yet claimed | Claim runs `validate_order_for_submission`; consent withdrawn or order cancelled -> the attempt **fails**, an exception is opened for the Orderer, **no engine run** (pinned, matrix row 5). The job is not proactively cancelled and a *failed* row can be retried or resolved. | stop queued jobs | nothing recorded, so no conflict |
| Job **running** | Nothing re-checks. `proc.communicate(timeout=...)` blocks; the engine finishes and the result **is recorded** (matrix rows 6 and 7, pinned by two tests). | safely interrupt | "the engine result may be recorded as a draft" |
| Result **finished and recorded** | Draft report exists; (Batch 1) approval and release now refused | preserve audit history | draft allowed, approval/release blocked |

The only real tension is the **running** row. "Safely interrupt running jobs" and "allow the engine result to be recorded as a draft" cannot both be absolute. They are consistent under this reading, which I recommend and which I will implement only if you confirm it:

> **Reading R-b.** Interruption is *best effort and prompt*: the worker re-checks the order and consent while the engine runs and stops it safely when either has changed, so in normal cases no result exists. If a result completes anyway (the engine finished before the interrupt landed, or the check could not run), it **is recorded as a draft**, flagged, and approval and release remain blocked. "Prevent new interpretation" means *no new run is started* after withdrawal or cancellation (already enforced at claim time; to be extended to the retry path).

The strict alternative, **R-a**: *never* record a result for a withdrawn or cancelled case; discard it from the clinical record (the output directory stays on disk, audited). R-a is the stronger privacy reading but contradicts decision 14's literal words, so it needs a founder (and Legal/Privacy) ruling rather than my choice.

**Your one-line answer needed:** *R-b (interrupt best-effort, otherwise record as a blocked draft)* or *R-a (never record)*.

## 4. What implementing cancellation would involve (not started)

All inside the worker and the data layer; **no PostgreSQL migration, no production database, no protected file**.

| Step | Change | Notes |
|---|---|---|
| 1 | Re-check order state and consent immediately before the engine starts (after claim), and in the retry/recovery path | Closes the "queued then withdrawn" window; today only the claim-time validation sees it |
| 2 | Safe interruption: replace the single blocking `communicate(timeout=...)` with a poll loop (for example every 5-15 s, configurable) that reads order/consent through a **read-only** system-session query and, on change, performs a graceful stop of the process group (SIGTERM, then a bounded wait, then kill) using the existing `shared.process_control` helpers | The helpers exist (`spawn_tracked`, `kill_process_tree_now`, graceful stop); no new process machinery |
| 3 | A new terminal submission status `cancelled` with a reason (`order_cancelled` / `consent_withdrawn`), and JOB-13's transition table updated so `cancelled` is terminal and never re-queued by `requeue` or the exception-retry worker | SQLite status is free text; no migration; the `ExceptionReasonCode` vocabulary already has both codes |
| 4 | A final check immediately before `_record_run`: under R-b record as a flagged draft, under R-a refuse and keep the output | The residual race (engine finishes between the last poll and recording) remains by nature; approval and release are blocked either way |
| 5 | Set aside the WRK-07 `record_pending` note for a cancelled run so a later retry cannot adopt it | Otherwise a cancelled run could be recorded after a restart |
| 6 | Flip the pinned tests (two TST-N01 rows: `test_a_withdrawal_while_the_engine_runs_is_currently_recorded_as_a_completed_result`, `test_result_recording_after_a_passed_validation_and_a_withdrawal_is_currently_accepted`) and add: queued cancelled before claim, running interrupted, finished-then-recorded flagged, never re-queued, retraction unaffected | Contract flips authorised only after your R-a/R-b answer |
| 7 | Align `check_consent` with Policy C (DATA-04) | Separate, small; the call-set path already uses Policy C |

Risks: killing a process group mid-run leaves a partial output directory (kept for audit, marked cancelled); a poll adds one small read per running job per interval; clock/lock behaviour on the clinical database should be measured with the existing harness before enabling in production; the interrupt cannot make a recorded draft disappear.

## 5. Evidence added in this batch

`clinical/tests/test_stab_founder_batch2_two_person.py` pins, on a real database, that **retraction is not blocked** by the new two-person rule (the preparer may retract) **or** by consent withdrawal / order cancellation. That is the executable form of rows 1 and 4 of the table in section 2.

## 6. Recommendation

1. Treat cancellation (decisions 2 and 14) and safety retraction (decision 7) as **two workflows** with the boundary stated above.
2. Answer R-a or R-b; I recommend **R-b**.
3. Then I implement steps 1-7 in one batch with negative controls, and re-run the full suites. Legal/Privacy sign-off is still needed for R-a/R-b as a consent-policy matter; the engineering change is not.
