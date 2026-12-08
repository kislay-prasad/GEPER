# Shared genomic result format and validated-analysis registry (Step 1)

Status: **implemented as stdlib modules with tests; not wired into any pipeline, report or route.** This is Step 1
("Phase 3.0") of `docs/GENOMIC_EXPANSION_AUDIT.md`. Nothing here changes how GEPER interprets or reports a variant.

| File | What it is |
|---|---|
| `shared/genomic_result.py` | Document format `geper-genomic-result/1`, the five section states and the fail-closed derivation rule, a validator and builder, an integrity digest, and the mapping from the existing small-variant categories to section states. |
| `shared/analysis_registry.py` | One reviewed row per analysis layer: implementation state, validation state, input requirements, output schemas, components, features present and missing, evidence sources, limitations and tests. Also the clinical-reporting gate. `python -m shared.analysis_registry` prints it as JSON. |
| `shared/tests/test_genomic_result.py` | Section states, missing-fact rules, validation refusals and the small-variant mapping. |
| `shared/tests/test_analysis_registry.py` | The registry cannot claim more than the repository holds; the gate; nothing in production imports these modules yet. |
| `shared/tests/test_genomic_result_alignment.py` | Goes RED if the shared vocabulary drifts from the existing modules it reuses. |

Why `shared/`: it is already importable from geper/, clinical/, kim_pipeline/ and bridge/, and the modules are pure stdlib,
so they add no dependency to any image.

## 1. Two separate axes: implemented vs validated

The registry never folds "the code exists" into "the result is correct".

| Axis | Values | Meaning |
|---|---|---|
| `implementation_state` | `implemented`, `partially_implemented`, `missing` | What code exists. |
| `validation_state` | `not_validated`, `analytically_validated`, `clinically_validated` | What evidence exists that the output is correct. Engineering tests are not validation. |
| `status_label` | `clinically_validated` if the validation axis says so; otherwise the implementation state | The single word for a reader. |

Current registry (2026-12-08):

| Layer | Status label | Validation | What exists | What is missing |
|---|---|---|---|---|
| `small_variant` | implemented | not_validated | FreeBayes calling, VCF parsing, 19/28 ACMG criteria, fail-closed negative pathway | 9 ACMG criteria; gVCF, BAM, CRAM input |
| `copy_number_variant` | partially_implemented | not_validated | External-caller ingestion, validation, storage (0010), map, API | Detection, Riggs 2020 interpretation, population frequency, report inclusion |
| `structural_variant` | partially_implemented | not_validated | Same as CNV, plus breakend pairing | Detection, gene-overlap interpretation, population frequency, report inclusion |
| `mitochondrial` | partially_implemented | not_validated | gnomAD-mt PM2_Supporting/BA1/BS1, heteroplasmy context, compartment gate | Low-level heteroplasmy detection, haplogroup, MITOMAP/HelixMTdb, mt predictors, large deletions |
| `repeat_expansion` | missing | not_validated | — | Everything |
| `rna` | missing | not_validated | — (DNA splice prediction belongs to `small_variant`) | Everything |
| `methylation` | missing | not_validated | — | Everything |

**No layer is clinically or analytically validated**, the small-variant pipeline included: its clinical validation
(`VALIDATION_READINESS_RUBRIC.md` domain D1) is unscored. That matches what the repository already says about itself; its
reports remain drafts for mandatory human review.

Rules enforced by `test_analysis_registry.py`:

- every component and test path exists;
- a validation state above `not_validated` requires `validation_report` to name an existing file under `docs/validation/`;
- `clinically_validated` requires `implemented`;
- a `missing` layer lists no code, and a non-missing layer lists code, tests, features and input requirements;
- every unvalidated, non-missing layer carries the "Not validated" limitation;
- a snapshot test pins the table above. Changing a layer's state means editing that test in the same commit as the
  evidence for the change.

## 2. Document format `geper-genomic-result/1`

One document per analysis layer per sample.

| Field | Content |
|---|---|
| `schema_version` | `geper-genomic-result/1` |
| `analysis_type` | One of the seven layers |
| `performed`, `not_tested_reason` | `false` + reason → `not_tested`; such a document may carry no inputs, findings or scope |
| `sample_id`, `run_id` | The pipeline's opaque identifiers; no patient identity |
| `engine` | `{name, version, ruleset_version}`; required when performed |
| `assembly` | `GRCh37` or `GRCh38`; required when performed (the registry states which builds each layer supports) |
| `inputs` | `[{role, name, sha256, size_bytes, ...producer}]`, mirroring `geper-caller-manifest/1` identities |
| `completion` | `{status: completed / failed / not_attested, attested_by}` |
| `qc` | `{verdict: pass / fail / not_assessed, metrics: [{name, value, threshold, comparison, threshold_source, verdict}]}` |
| `analysed_scope`, `unanalysed_scope` | `[{kind, id, reason?}]`; every unanalysed item needs a reason |
| `record_counts` | `{detected, uncertain, unsupported, invalid}`: the per-record outcomes of `structural_vcf` |
| `findings` | `[{finding_id, locus, call_status: detected / uncertain, interpretation: {scheme, classification, category, ruleset}, evidence: [provenance], raw_record}]` |
| `provenance` | A subset of `DataSourceProvenance` fields: `source, status, version, release_date, content_hash, hash_algorithm, notes` |
| `limitations` | Text |
| `section_state`, `section_state_reasons` | Derived by the module, never trusted from a producer |
| `digest_sha256` | sha256 of the canonical JSON (the `caller_manifest` convention). It detects damage and naive edits; it is not a signature. |

## 3. Section states and the fail-closed rule

The first state that applies wins:

1. **not_tested**: `performed` is false.
2. **unavailable**: any of the following (each has its own reason code):
   - QC failed or was not assessed;
   - any QC metric lacks an explicitly configured threshold and its source;
   - completion was not attested;
   - no inputs recorded;
   - no analysed scope stated;
   - any `unsupported` or `invalid` input record left unanalysed;
   - any finding without an interpretation category;
   - any malformed part.
3. **positive**: a `detected` finding with category `positive`.
4. **uncertain**: findings that are not benign (`uncertain`, `unclassified`, or a positive interpretation of a non-PASS
   call). A positive interpretation of a non-PASS call is never promoted to positive.
5. **negative**: everything established, and every finding (if any) benign.

This is `geper/report/negative_result.py`'s rule ("a missing fact never yields a clean negative") applied per layer.
`validate_document` refuses a document whose declared `section_state` differs from what its facts derive.

**Small-variant mapping** (`small_variant_section_state`) reads the existing outputs and recomputes nothing:

| `findings_classification` category | `negative_result` outcome | Section state |
|---|---|---|
| `qc_failed`, `analysis_incomplete` | any | unavailable |
| `pathogenic_or_likely_pathogenic`, `mixed_pathogenic_and_vus` | any | positive |
| `vus_only`, `insufficient_evidence` | any | uncertain |
| `no_findings`, `no_reportable_findings` | `no_variants_in_validated_scope` / `no_reportable_variants` | negative |
| `no_findings`, `no_reportable_findings` | anything else, or none | unavailable |
| unknown | any | unavailable |

## 4. Clinical presentation gate

`presented_section_state(document)` is what a unified report will call:

- an invalid document → `unavailable`;
- `not_tested` → `not_tested`;
- any other state of a layer that `validated_for_clinical_reporting` refuses → `unavailable` (findings are not shown, and
  the derived state is kept in the reasons for audit);
- otherwise the derived state.

Today the gate refuses every layer.

## 5. Decision needed before wiring (Step 6, not now)

If the gate were wired into report rendering today, it would show **every** small-variant result as `unavailable`,
because that layer is not yet validated. That is accurate, but it would change every existing report. The options are:

- (a) keep the existing small-variant report unchanged and apply the gate only to new layers;
- (b) render the small-variant layer under an explicit "pending validation, draft for review" state.

This is a product and clinical-owner decision. Step 1 deliberately wires nothing, so it changes no behaviour.

## 6. What this step does not do

- It does not run, detect, annotate or classify anything.
- It does not change `acmg_rules.py`, `findings_classification.py`, `negative_result.py`, `structural_vcf.py`, the clinical
  database or any report. `test_nothing_in_the_existing_pipeline_imports_these_modules_yet` proves no production module
  imports the new code.
- It does not add database storage for genomic-result documents. That needs a migration and tenant-isolation tests, and
  belongs with the first phase that produces them.

## 7. Verification

| Check | Result |
|---|---|
| `python -m pytest shared/tests/` | 177 passed (with `psutil` installed, as CI installs it) |
| New tests alone | 134 passed across the three new files |
| `ruff check shared/` | clean |
| `mypy --config-file=mypy-wide.ini` (both modules added) | clean, 189 files |
| `mypy --strict` on both modules | clean. They are not added to `mypy.ini`, whose 14-file strict scope is pinned by `test_static_analysis_config.py`. |
| Existing suites the new code reuses: `geper/tests/test_findings_classification.py`, `test_negative_result_reports.py`, `test_mtdna_*` (3 files); `clinical/tests/test_genome_structural.py`, `test_genome_analysis.py`, `test_genome_map_endpoints.py` | unchanged: 116 passed; 183 passed, 33 skipped (PostgreSQL-backed, run in CI) |
