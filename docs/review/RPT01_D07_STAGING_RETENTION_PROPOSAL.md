# D-07: the staging retention period, an evidence-based proposal for the founder to approve

**Status: a proposal and a method, NOT a number.** The founder has said not to invent the duration and that they will approve it. No value is set anywhere in
the code: `CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS` has no default, and without it finalising refuses. Legal/Privacy and Clinical input is needed, and none is claimed.

## 1. What the staging period is, exactly

When the service writes a final artefact (after sign-off, at finalise) the object is locked with an initial retain-until date: the **staging retention**. At the report's **first
release** the lock is **extended** to *first release + the report's own retention days* (ruling D3: the clock starts at release; the report's retention is 5 years for an adult and 10 for a
minor by product default, per ruling D2, configurable per organisation). So the staging period only has to cover the interval **between the object being written and the first release**, plus
whatever is written but never referenced.

It also determines how long two kinds of object stay in the store regardless of anything else:
* **Never-released artefacts** (approved and finalised but never released, for example because the report was later retracted or the order cancelled): they stay at least until the staging date and, in Compliance mode, cannot be removed before it.
* **Orphans** from a failed finalise (written and verified but never recorded): the same, and they contain a rendered patient report.

## 2. What the evidence in the repository does and does not say

| Fact | Where it comes from | What it implies |
|---|---|---|
| Release happens after approval and (now) after finalise; both are manual acts of a person | `release_report` and `finalise_report` | The interval is human-scale; nothing in the code bounds it |
| Retention clock starts at the first release, never earlier (ruling D3) | `clinical/retention.py` | The staging period is **not** part of the retention of record; it must not be mistaken for it |
| A lock can only be **extended**, never shortened (product documentation; enforced in the interface) | `clinical/artifact_store.py`, S3 documentation | **A staging period that is too long cannot be corrected downward for objects already written** in Compliance mode (Governance: only through the bypass right). **Too short** can be corrected by extension while the lock is still active |
| A locked version cannot be expired by a lifecycle rule (product documentation) | S3 documentation | Expiry after the date is an operator act; it is not automatic in this software |
| **The real interval between approval and first release in any hospital** | **Not in this repository.** It exists only in a hospital database | **Unknown to me.** I have not measured it and will not guess it |

## 3. What a too-short period risks, and what a too-long one costs

* **Too short:** if the staging date passes before the first release, the lock lapses. If something outside this software (a lifecycle rule, an administrator) then removes the unlocked object, the report can no longer be released:
  the release gate refuses (fail closed) and the report must be re-finalised. No wrong report is ever released; the cost is an operational delay and a re-render. (Whether S3 allows setting a new retention on a version whose lock has already
  lapsed was **not verified**; do not rely on it.)
* **Too long:** objects that never lead to a release (retracted before release, cancelled, orphans) stay for that long, and in Compliance mode cannot be removed earlier. They hold patient-derived report content for that period without a retention clock
  of record: Legal/Privacy should say whether that is acceptable and for how long.

## 4. A method, not a number

1. **Clinical** states the longest acceptable delay between approval and first release for a report the laboratory still intends to release (a maximum, not an average).
2. **The hospital DBA** (read-only, on the hospital's own database, no patient data leaves it) runs the query below and returns only the **distribution** (percentiles), never rows:

```sql
-- Interval between approval and first release, in days, by percentile (read-only; returns no patient data)
SELECT percentile_cont(ARRAY[0.5, 0.9, 0.99, 1.0]) WITHIN GROUP (ORDER BY extract(epoch FROM (fr.first_release - r.approved_at)) / 86400.0)
  FROM reports r
  JOIN (SELECT report_id, org_id, MIN(released_at) AS first_release FROM release_events GROUP BY report_id, org_id) fr
    ON fr.report_id = r.id AND fr.org_id = r.org_id
 WHERE r.approved_at IS NOT NULL;
-- Reports approved and still never released, and how long they have waited (count and oldest age only)
SELECT count(*) AS never_released, max(extract(epoch FROM (now() - r.approved_at)) / 86400.0) AS oldest_days
  FROM reports r
 WHERE r.state = 'approved' AND NOT EXISTS (SELECT 1 FROM release_events e WHERE e.report_id = r.id AND e.org_id = r.org_id);
```
3. **Legal/Privacy** states (a) how long patient-derived content that never reaches release may be held in locked storage, and (b) whether a retracted or cancelled report's final artefact must be removable earlier (this is the Governance versus Compliance question again).
4. **The founder** chooses the period as at least the Clinical maximum plus a stated margin and at most the Legal/Privacy ceiling. If those two bounds do not overlap, that conflict is itself the finding to escalate, not something to resolve by picking a number.

## 5. What would change the answer

* A hospital that always releases within the same working day needs a short staging period; one whose reports wait for a clinical review round needs a longer one.
* If **release becomes automatic** at approval, the period can be very short. If a **second reviewer** is added before release (the review workflow already supports holds and returns), it must exceed the review round.
* If **Governance** mode is chosen, an over-long staging period is correctable by a controlled bypass, which lowers the cost of erring long; in **Compliance** mode it is not, which raises the cost of erring long.
