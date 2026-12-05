# Clinical review workflow: verification map (D6)

Flow under verification: analysis completion → QC / evidence validation → report generation → pending review → authorized reviewer → approve / reject (return) / request correction. All transitions are server-side (`clinical/data_access.py`), enforced by the database where a row-level rule can express it (`enforce_content_immutability()` trigger, composite foreign keys, append-only grants).

Status of each requirement: **implemented and tested** unless marked. This map says which test pins what; it does not claim clinical validation, and it does not record who approved the workflow rules (see `docs/FOUNDER_ENGINEERING_DECISIONS.md`, D6).

| Requirement | Mechanism | Pinned by |
| --- | --- | --- |
| Analysis completion before a report exists | The worker stores only a document with `run_complete` exactly true, not degraded, a QC verdict, and (negative) an established outcome; a document claiming a negative while listing a VUS is refused (D3) | `geper/api/tests/test_processing_handoff.py`, `test_e2e_fastq_to_report.py`, `geper/tests/test_findings_classification.py` |
| QC / evidence validation | QC gate blocks before the engine; contradiction record (D4) | `test_e2e_fastq_to_report.py` (QC gate, D4 tests) |
| Report generation is a draft | `review_status` draft, `reviewed_by` null; a document claiming review is refused (`engine_output_claims_review`) | `test_e2e_fastq_to_report.py`, `test_processing_handoff.py` |
| Pending review needs a claim | `submit_for_review` refuses zero claims, non-draft states, resubmission; Interpreter role only | `clinical/tests/test_phase_6_submit_for_review.py` |
| Only an authorized reviewer approves | `_approve_report` needs the Approver role on the session AND on the recorded actor | `test_phase_6_approval_release.py`, `test_w168_review_workflow.py::test_only_the_approver_approves_or_releases` |
| Two-person rule | the preparer (creator or claim author) cannot approve | `test_stab_founder_batch2_two_person.py` |
| Incomplete analysis cannot be approved | `_require_analysis_complete` (new in this closure) | `test_fc_d6_analysis_completeness_gate.py` |
| Open disagreement blocks approval until resolved | `_require_no_open_disagreements` (RPT-06) | `test_stab_overnight_report_workflow.py`, `test_stab_migrations_0014_0017.py` |
| Document the signer saw is the document stored | `expected_document_sha256` binding (RPT-01) | `test_w168_review_workflow.py`, report-binding suites |
| Reviewer identity, timestamp and decision recorded | `reports.approver_id`, `approved_at`; `report_returns` rows (who, when, why, required corrections); audit rows per step | `test_phase_6_approval_release.py::TestApproveReport`, `test_w168_review_workflow.py::test_every_step_is_audited_with_the_acting_user` |
| Version and content hash preserved | `content_hash` stored at approval over run document and claims; versioned hash (v1/v2/v3 incl. negative result and findings classification) | `test_approval_hash_timezone.py`, `geper/tests/test_rpt20_assembly_is_part_of_the_content_hash.py`, `geper/tests/test_content_verification.py`, `geper/tests/test_clinvar_c2_remediation.py`, `test_findings_classification.py::test_the_classification_is_covered_by_the_content_hash…` |
| Approved reports cannot silently change | `enforce_content_immutability()` trigger refuses edits of approved content, hash, approver, interpretation, run document; state cannot be walked back | `test_content_immutability_trigger.py`, `test_report_state_is_a_control.py` |
| Revisions create new versions | amendment creates a new report that supersedes the original on its own approval; the original stays | `test_w118_report_revision_reader.py` |
| Rejected / returned cannot be presented as approved | reject = return with reasons (`returned`), re-review required; approval only from `under_review` | `test_stab_overnight_report_workflow.py` (`report_returns`), `test_w168_review_workflow.py` |
| Immutable review / audit history | `claim_resolutions`, `report_returns`, `reviewer_claims`, `audit_log` are append-only by grant | `test_stab_migrations_0014_0017.py`, `test_content_immutability_trigger.py` |
| Transitions validated server-side | HTTP routes call the DAO; the DAO re-checks state and role; unauthenticated 401, patient session refused | `test_w168_review_workflow.py::test_unauthenticated_requests_are_401`, `…patient_session_is_not_a_staff_credential` |

## Known limits

* The gate in `_require_analysis_complete` refuses on explicit incompleteness signals. A run document that carries none of the keys (written before they existed, or inserted directly rather than through the worker) is not refused at approval; completeness is enforced at ingestion (`validate_engine_output`), and this gate is the second, independent line.
* "Reject" and "request correction" are one mechanism (`return_report`: state `returned`, reasons and required corrections recorded). A terminal rejection that forbids further revision of the same report is not implemented; a rejected report is revised and re-reviewed, or retracted.
* Which roles are authorized reviewers, and whether a second reviewer is required for particular findings (for example a VUS-only report), is a clinical-owner decision; the workflow enforces the roles the organisation assigns.
