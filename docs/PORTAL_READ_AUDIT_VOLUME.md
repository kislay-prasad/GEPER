# Patient-portal report-read audit: design, volume and policy evaluation

Status: **implemented behaviour** (engineering). **Policy items below are NOT approved**; they need compliance/security approval and are listed in `docs/FOUNDER_ENGINEERING_DECISIONS.md` (D5).

## What is recorded

Every call of `DataAccess.get_my_released_report` and `DataAccess.list_my_released_reports` writes one `audit_log` row (clinical/data_access.py, `@auditable`, atomic):

| Case | action | outcome | resource_id | org_id |
| --- | --- | --- | --- | --- |
| one report served | `portal_report_read` | `success` | the report id | the patient's organisation |
| another patient's / another organisation's / unreleased / invented id | `portal_report_read` | `denied` | the id the caller supplied | the CALLER's organisation |
| the caller's own withdrawn report (notice served) | `portal_report_read` `success` plus the existing `portal_withdrawn_report_read` `denied` | | the report id | the patient's organisation |
| list | `portal_reports_read` | `success` | `list` | the patient's organisation |
| patient session not valid on the call | intended: a `denied` row under the session's organisation; **not covered by a test, not verified** | | | |

`details` holds only: `surface`, `actor` (`patient_login:<id>`), `patient_id`, `correlation_id`, and for a list `report_count`, `report_ids` (capped at 100, `report_ids_truncated`). No report content, no variant, no hash, no credential, no free text. The correlation id is the caller's `X-Request-ID` / `X-Correlation-ID` when it is a short token of `[A-Za-z0-9._-]`, otherwise a fresh id; an unsafe value never reaches the append-only row.

Properties: repeated reads are separate rows; the audit row and the read commit in one transaction, so a read cannot be served without its row and a failed audit insert fails the read (never silently dropped); rows are written under the caller's organisation, so tenant isolation of the audit is unchanged (the owner's partition learns nothing of a foreign probe); `audit_log` is append-only by grant (`INSERT`, `SELECT` only for the application role). A request that is not a report read (a malformed report id, an anonymous caller with no session) writes no report-read row; failed portal authentication is audited by the login path.

## Volume

One narrow row (about 250 bytes of heap plus index entries) per read. Reads per patient are few (a patient opens a handful of reports a handful of times), but a list read also happens on every page load of the portal's report page, and a client that polls multiplies it. Planning figure for sizing, **not measured on production traffic**: 100,000 patients × 20 portal read events a year = 2 million rows a year, about 0.5 GB of heap plus indexes. A client polling every 10 seconds for an hour adds 360 rows per session, so rate limiting at the HTTP layer is the volume control, not sampling: the audit must not drop events.

## Indexing (proposal)

Existing: `audit_org_user (org_id, user_id, timestamp)`, `audit_action_timestamp (action, timestamp)`, `audit_outcome_timestamp (outcome, timestamp)`, `audit_org_timestamp (org_id, timestamp, log_id)`. The portal rows have `user_id` NULL, so `audit_org_user` does not serve them. The two questions an auditor asks are "who read report R" and "what did patient P read". At the planning volume `audit_org_timestamp` plus a filter on `action` is adequate for a bounded time window. If those lookups must be fast over the whole history, add `CREATE INDEX CONCURRENTLY audit_org_resource ON audit_log (org_id, resource_id, "timestamp")` (report id) and an expression index on `(org_id, (details->>'patient_id'), "timestamp")`. **Not added**: it is a migration on a large append-only table (build CONCURRENTLY, validate upgrade and rollback per `docs/` migration practice) and the need is not yet measured.

## Retention and partitioning (not decided)

`audit_log` is exempt from retention purge by ruling D7. Whether portal read events need a different (shorter) retention than other audit rows is a compliance decision; the engineering constraint is that nothing may weaken append-only (no UPDATE/DELETE grant). If retention is shortened, the safe mechanism is time-range partitioning with `DETACH`/archive of whole partitions by a privileged role, not row deletion by the application. Partitioning `audit_log` by month is not started: it changes the primary key (`log_id` alone is unique today) and every foreign reader of the table, and is worth doing only when volume demands it. No partition, retention or archive policy is implemented or implied.

## Approval needed

Compliance/security: retention period for patient-access events; whether the access record may be shown to the patient; whether the list read should write one row per listed report instead of one row with ids; whether the indexes above are required; the rate-limit policy for the portal. None is approved by this implementation.
