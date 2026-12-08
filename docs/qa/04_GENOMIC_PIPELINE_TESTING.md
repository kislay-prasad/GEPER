# 04 · Genomic Pipeline Testing

**Method:** new tests `qa/pipeline/test_qa_fastq.py` (Kim FASTQ validator) and `test_qa_interpretation.py` (VCF parser section); existing suites `kim_pipeline/tests`, `geper/tests`, `bridge/tests`; perf scripts `qa/pipeline/perf_pipeline.py`.
**Verdict:** FASTQ and VCF handling PASS. **Alignment, variant calling and the real-model annotation path were NOT executed end-to-end in this environment** (no freebayes build, no model weights, no GPU, no network); they are covered only by the repository's mocked / recorded-fixture tests. One known protected-test failure is carried (QA-BUG-005).

| ID | Scenario | Expected | Result |
|---|---|---|---|
| PIPE-01 | Valid FASTQ and FASTQ.gz (single) | accepted, stats | **PASS** |
| PIPE-02 | Valid paired-end | accepted | **PASS** |
| PIPE-03 | Invalid / corrupt single FASTQ: empty, no `@`, seq/qual length mismatch, bad `+` line, truncated record, non-ACGT bases, out-of-range quality, binary garbage, header only, blank lines | `FastqValidationError` (clean) | **PASS** (10/10) |
| PIPE-04 | Truncated (half) gzip | clean error | **PASS** |
| PIPE-05 | Missing file | clean error | **PASS** |
| PIPE-06 | Paired: different read counts / mismatched read names / same file twice / both mates R1 / mates swapped | rejected | **PASS** (5/5) |
| PIPE-07 | Late corruption (record 550 000 of 600 000, beyond the 500 000 full-check limit) | detected | **PASS** (structure still checked in count-only mode) |
| PIPE-08 | VCF: valid SNV; empty body; header-less file; missing file; truncated gzip | parsed / clean error | **PASS** |
| PIPE-09 | VCF malformed rows (non-numeric POS, too few columns, trailing comma ALT, negative POS, empty REF, no tabs, extra columns) | error or skipped, never a crash or bogus record | **PASS** (7/7) |
| PIPE-10 | VCF symbolic (`<DEL>`) and `*` alleles | counted as *not analysed* (not silently dropped) | **PASS** (`unanalysed_summary().total == 2`) |
| PIPE-11 | Alignment (minimap2/bwa) and variant calling (freebayes) end-to-end | BAM + VCF | **NOT RUN** — freebayes absent; `kim_pipeline/tests/test_freebayes_real.py`, `bridge/tests/test_e2e_real_components.py` skip with reason |
| PIPE-12 | Annotation, AI models, evidence collection (ClinVar, gnomAD, ClinGen, UniProt…) with real weights / live services | evidence attached | **NOT RUN** live; replayed-fixture tests pass (see 06) |
| PIPE-13 | Pipeline failure and recovery | no misleading report | see 12 |
| PIPE-14 | Results linked to the correct patient | sample identity bound | existing tests `test_stab_rpt02_platform_sample_id`, `test_rpt02_platform_sample_id_on_the_final_report`; sign-off refuses a run with no sample identity (`sample_identity_missing`) |
| PIPE-15 | Full real-engine GRCh37/38 drive (C3, protected) | completes and signs off | **FAIL (carried)** QA-BUG-005 |

## Findings
* **QA-BUG-005 (Medium, carried from `docs/review/INFRASTRUCTURE_VERIFICATION_REPORT.md` §6.1, reproduced here):** `geper/tests/test_c3_grch37_full_engine.py` — 17 errors. The real engine completes (`Successful predictions: 4, Failed: 0`) and then the protected driver's `signoff.approve()` raises `SignoffError … sample_identity_missing` because the driver feeds a sites-only VCF with no sample column. The guard is *correct* (it protects against unattributed sign-off); the test fixture is stale. The only real-engine end-to-end gate is therefore red until the lead edits the protected driver or relaxes the rule.
* **QA-OBS-007 (Low/Medium, scalability):** `VCFParser.parse()` materialises every record: 1 M records → 540 MB peak RSS (≈ 244 k rec/s). A whole-genome VCF (~5 M) would need ≈ 2.7 GB; prefer `iter_variants()` in the orchestrator.
* **Setup note:** two Kim tests (`test_offline_mode_and_vep_wiring`, `test_vcf_full_pipeline_wiring`) fail with `No module named 'shared'` in a fresh checkout until `pip install -e .` is run (documented in `pyproject.toml`, absent from the quick-start). Environment, not a product defect.
