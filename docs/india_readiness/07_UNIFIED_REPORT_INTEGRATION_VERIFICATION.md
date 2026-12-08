# 07. Unified doctor/patient report: integration verification

**Finding: the unified report module is NOT integrated with the clinical report or the release workflow.** It must not be
described as part of the clinical product until the gaps below are closed.

## What was checked

* `build_unified_report` (the unified doctor/patient report builder) exists only on branch
  `claude/geper-genomic-expansion-qwubkr`. It is **not merged** into the branch this workstream is built on.
* A search for non-test callers on that branch found **none**. Nothing in the submission worker, the clinical platform's release
  path, or the patient portal calls it.

## Gaps (verified by reading the code on that branch)

| # | Gap | Consequence | Fix (Engineering) |
|---|---|---|---|
| U-1 | It takes the review status from the caller (`review.status`), not from the database | A caller can render the patient section for an unreleased report | Read the state from `reports` inside the clinical platform; never accept it as input |
| U-2 | Its `REVIEW_STATES` has no "retracted" state. The database keeps `reports.state='released'` after a retraction (retractions live in `report_retractions`) | A retracted report would still render patient sections | Join `report_retractions`. The portal already hides retracted reports (DATA-16); reuse that query |
| U-3 | Not tied to consent withdrawal | A report could render after the consent behind it was withdrawn | Apply the same consent predicate the release path uses |
| U-4 | Amendments are not handled | The patient could see a superseded version | Render only the current amendment |
| U-5 | Does not write `release_events` | Patient views are invisible to the DPDP recipients summary (doc 06, G-3) and to the audit | Route every release through the existing `release_report` path |
| U-6 | Not connected to the patient-portal PDF route | Two report formats with no single source of truth | One renderer, called only after release |

## What is safe today

The clinical platform's own report, approval, release, amendment and retraction workflow is tested end to end. The patient
portal serves only released, non-retracted reports. Neither depends on the unified module.

## Gate

Merge the unified module only behind the release path: it renders from a released, non-retracted, consented report fetched by
the platform itself, and every patient view writes a release event. Owner: Engineering. Clinical lead signs off the
patient-facing wording.

No code was changed for this item in this workstream, because the module lives on another, unmerged branch.
