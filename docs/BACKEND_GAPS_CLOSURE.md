# Backend gaps closure -- evidence (branch `backend-gaps-closure`, local, not pushed)

Scope: the six remaining backend gaps after PR #53/#54. Backend only. No clinical-validity claim is made by any test below.

| WS | Gap | What changed | Evidence / doc |
|---|---|---|---|
| 1 | mtDNA interpretation | gnomAD-mt population evidence (separate from nuclear gnomAD); McCormick 2020 PM2_Supporting/BA1/BS1; heteroplasmy context; integrity-checked snapshot (never committed) | `docs/MTDNA_EVIDENCE.md`, `geper/tests/test_mtdna_population_evidence.py` (40) |
| 2 | Model execution | `pipeline/models/capability.py`: hardware/dependency detection with real reasons; no silent substitution; OOM reported as failed (attempted); CPU opt-in for Enformer/Borzoi (**behaviour change**) | `geper/MODEL_HARDWARE_REQUIREMENTS.md`, `geper/tests/test_model_capability.py` |
| 3 | Negative results | `report/negative_result.py`; four distinct outcomes; opt-in via `GeperPipeline(negative_result_report=True, variant_caller_completed=...)`; default stays fail-closed | `docs/NEGATIVE_RESULT_REPORTS.md`, 23 + 4 tests |
| 4 | Checkpoint integrity | Kim hashes paired FASTQ/reference/config; resume refused on any change; R1/R2 identity/order validated | `docs/BACKEND_FINAL_ACCEPTANCE.md` 4.4, `kim_pipeline/tests/test_checkpoint_input_integrity.py` (17) |
| 5 | Audit semantics | cross-tenant by-id lookups returning nothing and failed logins are `denied` (was `success`); HTTP answers unchanged; no migration (outcome is free text) | `clinical/tests/test_audit_outcome_refused_lookups.py` |
| 6 | QC + E2E | QC contract chain test; non-finite `found` QC value now refused; automated FASTQ->report E2E on simulated data | `docs/E2E_VALIDATION.md`, `bridge/tests/test_qc_contract_chain.py`, `bridge/tests/test_e2e_fastq_to_vcf_bridge.py`, `geper/api/tests/test_e2e_fastq_to_report.py` |

Also fixed: the slim clinical image did not copy `geper/pipeline/mtdna/` (final-report renderer would fail to import); caught by `test_stab_slim_image_renderer.py`.

## Results (this sandbox: CPU only, no torch, no GPU, Docker image absent)

| Suite | Result |
|---|---|
| clinical/tests (PostgreSQL 16, throwaway) | Full run: 6,642 passed, 2 skipped, 30 failed, 56 errors (all in 15 files; see artefacts below). Re-run of those files in isolation: 606 passed, 20 failed; after removing the agent worktrees: 404 passed, 4 failed (slim image, real, since fixed): `test_stab_slim_image_renderer.py` 14 passed. No full clean single run was repeated after the fixes (~50 min). |
| geper/api/tests + bridge/tests | 1,204 passed, 6 skipped, 1 failed + 27 errors, all in `test_c3_grch37_full_engine_platform_identity.py`: they run the real engine, which needs torch (not installed here); environment limit, not a code regression |
| kim_pipeline integrity tests | 17 passed |
| geper light tests (mtDNA, negative result, model capability, ACMG) | 165 passed, 7 skipped, 2 failed (`test_model_capability` plugin-integration tests need `huggingface_hub`, absent on this host) |
| ruff (whole repo, 0.17.6; CI pins 0.16.1) | clean |
| mypy (`mypy.ini`) | clean |

Artefacts seen and resolved, stated for honesty: (a) the first full clinical run overlapped with another session using the same test database (fixtures drop the schema) -> 56 errors, all pass in isolation; (b) agent worktrees under `.claude/worktrees/` made source-scanning guard tests count duplicate files -> 16 failures, all pass once the worktrees were removed; (c) 4 real failures (slim image) fixed.

## Not verified here (must run in the full container / CI)

* The CI `geper` job (full model stack, 18 pinned `--deselect`s) was not run.
* `geper/tests/test_negative_result_orchestrator.py` (4 tests, `GeperPipeline.run()` wiring) skipped on this host.
* Real GPU inference: none (no GPU). Evo2 has no CPU path. Enformer/Borzoi/SpliceFormer/SpliceBERT ran on CPU in the WS2 agent's environment only (see requirements doc).
* `test_wrk07_recovery.py` / `test_s4_worker_and_retry.py` not re-run for the E2E agent's checks (they ran in the full clinical run).

## Decisions needed from clinical / product owners

1. Is gnomAD-mt alone an acceptable "reliable mitochondrial database"? MITOMAP (Cloudflare-blocked) and HelixMTdb (404) could not be integrated; pathogenic mtDNA variants stay VUS (no segregation/functional/phenotype evidence path).
2. Reportable classes for negative reports; QC thresholds are still placeholders; Kim never computes `bases_at_20x`, so Kim-produced runs can only reach `analysis_incomplete`, never a clean negative.
3. ~~Route zero-variant orders to the negative-result report instead of the `vcf_no_variants` exception?~~ **Decided and implemented** (owner decision): yes, when QC and completion are established; see `docs/NEGATIVE_RESULT_REPORTS.md`.
4. Should a platform gate on submitted run-level QC values when LIMS QC says passed (currently carried as a WARNING for the reviewer)?
5. Report reads (`report_read`, `report_status_read`) are not audited, so a cross-tenant probe of a report id leaves no `denied` row. Auditing them is a policy/volume decision.
6. CPU-opt-in change for Enformer/Borzoi (`GEPER_ALLOW_CPU_LARGE_MODELS=1`) alters previous behaviour (tried CPU whenever installed).

## Migrations

None added.
