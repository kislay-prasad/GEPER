# PIPE-08: GRCh37 dbSNP position correction, technical implementation proposal

Status: **IMPLEMENTED BEHIND A DEFAULT-OFF FEATURE FLAG, NOT ENABLED, NOT CLINICALLY APPROVED.** The flag is
`GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` (default **off**); with it off every report is unchanged. **Clinical review is required before
the flag is enabled in any clinical environment**, because enabling it changes GRCh37 report content, including the confidence and priority scores
(sections 10.4 and 10.5; the confidence and priority effects were NOT identified in the original sections 3 and 4 below and are corrected in
section 10). Sections 1 to 9 are the approved proposal as written; section 10 records what was built and measured. (One related defect found
while preparing the proposal, PIPE-17, was fixed separately; see section 7.) No protected C3 file was modified; the eight hashes were re-checked identical after the implementation (section 10.7).

## 1. The defect, verified

`DbSNPClient.lookup_variant` searches Entrez for candidate rsIDs with a build-aware field (`POSITION_GRCH37` on GRCh37), but
`DbSNPClient._variant_match` then compares each candidate's `spdi` position with the query position **whatever the assembly**. dbSNP's `spdi`
is on the current assembly (GRCh38). A GRCh37 query therefore never matches, the stage reports `position_only`, and `rsid` is `None`.

Verified against live public data (captured read-only, 2026-11-28, with SHA-256 per response: `docs/review/pipe08_fixtures/captured_records.json`):

* dbSNP's esummary carries the GRCh37 position separately, in `chrpos_prev_assm`, which the code never reads.
* For **ten well-known rsIDs** (seven SNVs, three indels; BRCA1, BRCA2, TP53 twice, CFTR, HBB, APOE, MTHFR, KRAS, BRAF) three independent
  representations of the GRCh37 position agree: dbSNP `chrpos_prev_assm`, the GRCh37 HGVS in dbSNP's own docsum, and Ensembl's GRCh37 mapping
  start. All ten cross-checks agree.
* Authentic GRCh37 and GRCh38 VCF-style queries for each rsID were taken from Ensembl's variant recoder (22 queries per build).

`docs/review/pipe08_fixtures/verify_fixtures.py` (read-only, exit 0 only if every check holds) prints:

| Measurement | Queries attributed |
|---|---|
| A. CURRENT rule, GRCh38 queries | 21 of 22 |
| B. CURRENT rule, GRCh37 queries (the defect) | **0 of 22** |
| C. PROPOSED rule, GRCh37 queries | 21 of 22 (parity with A) |
| Negative controls (wrong alt allele, position off by one, GRCh38 query against the GRCh37 rule) | refused in every case, all 10 records |

The one query neither rule attributes (rs80357906, BRCA1 c.5266dup, a duplication inside a G-run, written right-aligned by the capture source) is a
**pre-existing** comparator limit that the current rule shows on GRCh38 as well; the proposal neither introduces nor claims to fix it.

## 2. Proposed change (not applied)

In `geper/database/dbsnp_client.py` only:

1. `_esummary` and `_esummary_batch` take the run's `assembly` and keep `chrpos_prev_assm` in each candidate record.
2. `_variant_match(entry, variant, assembly=None)`:
   * GRCh38, unspecified or unrecognised assembly: **today's code path, unchanged byte for byte**.
   * GRCh37 (the same spellings `canonical_assembly` and `_position_field` already treat as GRCh37): take the integer after the colon in
     `chrpos_prev_assm` as the 1-based start of the reference allele on GRCh37, keep each SPDI ref/alt string, and compare
     `bare_spdi(prev_pos, ref, alt)` with the query's `bare_spdi`, exactly the comparison used today with the position swapped.
   * GRCh37 and the entry has no usable `chrpos_prev_assm`: return `None` ("could not check"), never a guess.
3. The VCF-ID shortcut (an `rs…` already in the ID column) is unchanged.

The rule is deliberately conservative: it needs the allele strings **and** the position to agree, so when the GRCh37 reference base differs
from the GRCh38 one the strings differ and the result is "no match", never a wrong attribution.

## 3. Expected evidence-routing changes (GRCh37 runs only)

**Correction (see section 10.4): this original table is incomplete.** It omitted the confidence engine and everything downstream of it
(confidence score and label, priority score and category, case ranking), the `evidence_sources` list, the explainability "not contributed"
list, the LIMS `evidence_sources` / confidence / priority columns, and the Population Evidence summary lines. Its statement that no ACMG
criterion reads dbSNP remains true. Section 10.4 is the complete, code-read list.

Read from the code (`pipeline/orchestrator.py`, `pipeline/interpretation.py`, `pipeline/acmg_rules.py`, `annotation/thousand_genomes_sas.py`):

| Consumer | Today on GRCh37 | After |
|---|---|---|
| `dbsnp` block in the run document, report and LIMS export | `rsid: null`, `match_status: position_only` | `rsid` set, `matched`, plus the rsID's variation detail (`dbsnp_build` provenance) |
| Interpretation text | "Not catalogued in dbSNP under this exact allele (n record(s)…)" | "Catalogued in dbSNP as rsN" |
| ClinVar rsID union (`query_variant(..., rsid=...)`) | never runs (no rsID) | adds `{rsid}[rs]` candidates to the positional ones, deduplicated; ClinVar's own allele/position match still gates `primary_record` |
| 1000 Genomes SAS stage (`rsid_hint`) | falls back to `_resolve_rsid` (see PIPE-17) | uses the hint |
| ACMG criteria | **no criterion reads dbSNP**; `dbsnp_result` is read once, only for the `evidence_queries_completed` gate, which looks at `error`, not `found` | unchanged |

## 4. Clinical impact analysis

* **Direction:** more rsIDs are attributed on GRCh37 (0 to 21 of 22 on the fixtures), never fewer, and none attributed by position alone.
* **What can change in a report:** the dbSNP line and block; the Indian-population-frequency section (now fed by the correct rsID; PIPE-17 already
  corrects the fallback); and, where the ClinVar positional search missed a record that the rsID search finds, `clinvar_result.primary_record`
  and everything built from it (the ClinVar evidence line, **BP6**, the interpretation summary). That last effect is real but its size was
  **unmeasured** when this proposal was written. It is now measured on the ten fixture rsIDs (section 10.3): no ClinVar `primary_record`,
  `match_status` or BP6 outcome changed in 22 of 22 queries; n and limits are stated there. The confidence and priority scores DO change (10.4).
* **What cannot change:** every PVS1/PS1/PM5/PM1/PM4/BA1/BS1/PM2/PP3/BP4 outcome (none reads dbSNP or the ClinVar union); the classification policy;
  thresholds; transcript selection.
* **Reports are not byte-comparable across the change:** a GRCh37 re-analysis after deployment will differ from the original in the dbSNP and
  frequency sections, so reviewers comparing a re-analysis with an original will see differences that are not clinical.

## 5. What the protected C3 validation does and does not show

The C3 GRCh37 full-engine harness stubs `DbSNPClient.lookup_variant` as "not found" and switches the 1000 Genomes stage off, so:

* it is **unaffected** by this proposal and by PIPE-17 (nothing in it can change; the eight files stay byte-identical);
* it is **no evidence** for the behaviour the proposal introduces: the rsID-union path was never exercised by it (its own header says so). A
  validation of the proposed behaviour needs its own, non-protected GRCh37 capture set.

## 6. Regression tests (to be written with the implementation)

1. Parametrised unit test over `captured_records.json` copied into a new, non-protected `geper/tests/fixtures/dbsnp_grch37/`: GRCh37
   queries attributed (all 21 attributable), GRCh38 queries unchanged, the negative controls refused.
2. GRCh38, unspecified and unrecognised assembly produce exactly today's result (pin with the existing dbSNP tests, untouched).
3. Missing `chrpos_prev_assm` on GRCh37 gives "could not check", not a guess; a malformed value likewise.
4. Orchestrator stage test: the run's assembly reaches `_variant_match`; the rsID reaches the ClinVar union and the 1000 Genomes hint; the VCF-ID
   shortcut is unchanged.
5. A golden before/after comparison on a GRCh37 run set (the new capture set in section 4) with every difference listed and reviewed.
6. Negative control for each guard (revert the GRCh37 branch; revert the assembly pass-through).

## 7. Related defect found and fixed (PIPE-17)

The 1000 Genomes stage resolves an rsID from coordinates with `_resolve_rsid`, which always called the **GRCh38** Ensembl host. Because dbSNP
never matched on GRCh37, that fallback ran on every GRCh37 run without an `rs` in the VCF ID column. Measured live on the same 22 GRCh37 queries:
**0 resolved to the right rsID, 21 to none, 1 to a wrong rsID** (TP53 17-7577121-G-A, rs121913343, resolved to rs1246790916, so another variant's
population frequencies would have been shown as this variant's). Fixed as PIPE-17, in the pattern PIPE-06 used for the gene-overlap lookup (route a
coordinate query to the host of the sample's build): after the fix, 20 right, 2 none, **0 wrong**. This needed no decision (a measured wrong-data
defect with an in-repository precedent), touches no protected file, and does not depend on this proposal.

## 8. Rollout and approvals needed before implementation

* **Clinical owner** (GRCh37 report content changes, section 4) and, because it changes what a validated GRCh37 report contains, the same review
  gate the C3 work went through.
* **Founder:** authorization to implement, and whether to ship behind a default-off flag first (`GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH`) so the code can
  deploy without changing any report until the golden comparison in section 6.5 is reviewed. I recommend the flag.
* The capture set for 6.5 is new work (public data only, no patient data).

## 9. Limits of this verification

Ten rsIDs, one record per class of a kind; no multi-nucleotide variants, no sites where the GRCh37 and GRCh38 reference bases differ, no minus-strand
or non-standard contig cases beyond what the ten include; `chrpos_prev_assm` is an NCBI response field, not a documented contract, so its continued
presence is not guaranteed (the rule fails safe to "could not check" if it disappears); results are as of the capture date. The fixtures prove the
rule on those records, not that no GRCh37 variant is mis-attributed.

## 10. Implementation and measured downstream effects

**Status: implemented behind a default-OFF flag. Not enabled anywhere. Not Clinical-approved. Clinical review (including of the confidence and
priority effects in 10.4 and 10.5) is required before this flag is enabled in any clinical environment.** Nothing in this section was run
against a production or hospital database; all inputs are public records captured read-only (rsIDs and coordinates only).

### 10.1 What was built

| Item | Where |
|---|---|
| Flag `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH`, **default False**, parsed by the existing `_env_flag` (1/true/yes/on, 0/false/no/off, anything else raises at import; unset or empty is the default) | `geper/config.py`: new frozen dataclass `DbSNPConfig` (field `GRCH37_PREV_ASSEMBLY_MATCH`), added to `GeperConfig` as `CONFIG.dbsnp` |
| Rule | `geper/database/dbsnp_client.py`: `_variant_match(entry, variant, assembly=None)` delegates to `_variant_match_grch37_prev_assembly` only when `_prev_assembly_rule_active(assembly)` (flag ON **and** `_position_field(assembly) == "POSITION_GRCH37"`, i.e. exactly the spellings that already send the Entrez search to the `POSITION_GRCH37` field, so the match rule always follows the field the candidates were searched with). Otherwise the previous code runs unchanged |
| Pass-through | `lookup_variant` passes `assembly` to `_esummary(uids, variant, assembly=None)` and `_esummary_batch(uids, variant, assembly=None)`; the extra parameter is optional, so every earlier call shape still works |
| Candidate record | `chrpos_prev_assm` is added to each candidate record **only when the rule is active** (flag ON and GRCh37). With the flag off, or on GRCh38, the records are byte-for-byte the previous ones (pinned by a test) |
| "Could not check" | missing, non-string or malformed `chrpos_prev_assm` (must be `chrom:positive-integer`), or a missing/unparseable `spdi`, returns `None` (never a guess). The first such skip in a process is logged once at INFO; further skips are not logged |
| Unchanged | the VCF-ID shortcut; the three `DbSNPMatchStatus` values (no new status); `lookup_variant`'s result shape; every GRCh38, unspecified or unrecognised assembly path |

Spelling note: `canonical_assembly` also accepts `GRCh37.p13`-style strings, but `_position_field` (and ClinVar's, which are the fields the searches
use) does not, so such a string searches `POSITION` and therefore keeps today's match rule. In practice `validate_assembly` always returns a
canonical `GRCh37` or `GRCh38`, so this does not arise from the CLI; the tests pin it as "same as today".

### 10.2 Tests

`geper/tests/test_pipe08_dbsnp_grch37_prev_assembly.py`, using `geper/tests/fixtures/dbsnp_grch37/captured_records.json` (a byte-identical copy of
`docs/review/pipe08_fixtures/captured_records.json`, sha256 `d289bd49aeb58fc1355a33b3842314d91dc3e16aa9d5ebed5132c57edf934011`). It covers: the flag
default and its environment parsing in a fresh interpreter; positive controls (21 of 22 GRCh37 queries attributed, the known homopolymer limit
`rs80357906` stays unattributed, every GRCh37 spelling, multi-allelic rsIDs); negative controls (wrong alt, wrong ref, position off by one in both
directions, GRCh38 query against the GRCh37 rule, missing and 14 kinds of malformed `chrpos_prev_assm`, missing or unparseable `spdi`, log once); GRCh38
identical with the flag on and off (21 of 22 on both); GRCh37 with the flag off identical to today (0 of 22); unspecified and unrecognised builds
identical to today; and an end-to-end `lookup_variant` test with `_esearch`, `_request_json` (esummary payloads built from the fixtures) and
`_fetch_variation_detail` mocked, showing `rsid`, `found` and `match_status` flip **only** with flag ON and GRCh37, that the GRCh37 search field and the
assembly reach the rule, and that the VCF-ID shortcut is untouched. The pre-existing `test_dbsnp_client.py` is unchanged and passes.
Each guard was broken in turn and the new tests were confirmed to fail; the file was then restored and compared byte for byte (`cmp`):
flag check removed, assembly check removed, `chrpos_prev_assm` position replaced by the SPDI (GRCh38) position, `assembly` not passed from
`_esummary_batch` to `_variant_match`, `assembly` not passed from `lookup_variant` to `_esummary`, and the missing/malformed-position guard removed.
All six made tests fail (counts in the implementer's report).

### 10.3 Measured downstream effect on ClinVar and the interpretation engine

**Method.** For the same ten rsIDs (22 authentic GRCh37 VCF-style queries) the responses the real clients receive on a GRCh37 run were captured
read-only from `eutils.ncbi.nlm.nih.gov` and stored with SHA-256 (`docs/review/pipe08_fixtures/pipe08_downstream_recorded_responses.json.gz`,
sha256 `bd98bdc0be33d705427aa5a6cf64dfe12ba284b3d4b7cc31920dccfcac34e67d`; per-response URL, parameters, size and SHA-256 in
`pipe08_downstream_manifest.json`; 66 responses, captured 2026-11-28): the dbSNP `POSITION_GRCH37` esearch and esummary, the ClinVar `chrpos37`
positional esearch (`ClinVarClient._positional_search_term`, including the +-1 window for indels), the `{rsid}[rs]` esearch, the esummary of the
candidate union and the efetch VCV XML used for submitters. `measure_downstream_effects.py` replays them offline (a request that is not in the
recording is a hard failure; here: 66 served, 0 missing, 0 unused) through the **real, unmodified** `DbSNPClient`, `ClinVarClient.query_variant` and
`InterpretationEngine.interpret`, twice per query: **today** (flag off: dbSNP gives no rsID, so `rsid=None`) and **flagged** (flag on: `rsid=` the
rsID the flagged dbSNP match gives, taken from the real dbSNP lookup on the recorded dbSNP responses, not from the fixture). Only the dbSNP and
ClinVar results are supplied to the interpretation engine; every other stage is absent in both arms. Re-run:
`PYTHONPATH=<repo> python docs/review/pipe08_fixtures/measure_downstream_effects.py` (capture, which needs the network, is
`capture_downstream_responses.py`). The dbSNP Variation Services detail call (`api.ncbi.nlm.nih.gov`) is stubbed, so `dbsnp_build` is not measured.

**Result (per query; ClinVar match status and primary record are identical in both arms in all 22):**

| GRCh37 query | fixture rsID | dbSNP today → flagged | ClinVar UIDs (today / flagged) | ClinVar match_status | ClinVar primary record (today vs flagged) | ClinVar result changed | BP6 (today / flagged) | Confidence score (today → flagged) | Priority score (today → flagged) |
|---|---|---|---|---|---|---|---|---|---|
| 17-41209082-G-GG | rs80357906 | none → none (the known homopolymer limit) | 9 / 9 | position_only | none (same) | no | not_evaluated / not_evaluated | 0 → 0 | 6.176 → 6.176 |
| 17-7578406-C-A | rs28934578 | none → rs28934578 | 2 / 2 | matched | VCV000182963: Likely pathogenic (same) | no | not_triggered / not_triggered | 10.625 → 15.938 | 18.314 → 18.736 |
| 17-7578406-C-G | rs28934578 | none → rs28934578 | 2 / 2 | position_only | none (same) | no | not_evaluated / not_evaluated | 0 → 6.25 | 6.176 → 6.728 |
| 17-7578406-C-T | rs28934578 | none → rs28934578 | 2 / 2 | matched | VCV000012374: Pathogenic (same) | no | not_triggered / not_triggered | 10.625 → 15.938 | 22.285 → 22.707 |
| 7-117199645-TCTT-T | rs113993960 | none → rs113993960 | 5 / 5 | matched | VCV000007105: Pathogenic (same) | no | not_triggered / not_triggered | 10.625 → 15.938 | 22.285 → 22.707 |
| 7-117199645-TCTT-TCTTCTT | rs113993960 | none → rs113993960 | 5 / 5 | position_only | none (same) | no | not_evaluated / not_evaluated | 0 → 6.25 | 6.176 → 6.728 |
| 11-5248232-T-A | rs334 | none → rs334 | 15 / 15 | matched | VCV000015333: Pathogenic (same) | no | not_triggered / not_triggered | 9.031 → 14.344 | 22.158 → 22.580 |
| 11-5248232-T-C | rs334 | none → rs334 | 15 / 15 | position_only | none (same) | no | not_evaluated / not_evaluated | 0 → 6.25 | 6.176 → 6.728 |
| 11-5248232-T-G | rs334 | none → rs334 | 15 / 15 | matched | VCV000015175: Likely benign (same) | no | triggered / triggered | 6.375 → 11.688 | 6.859 → 7.281 |
| 19-45411941-T-C | rs429358 | none → rs429358 | 8 / 8 | matched | VCV000017864: Conflicting classifications of pathogenicity; other; risk factor (same) | no | not_triggered / not_triggered | 7.5 → 13.75 | 10.368 → 10.919 |
| 1-11856378-G-A | rs1801133 | none → rs1801133 | 2 / 5 | matched | VCV000003520: drug response (same) | **yes: 3 non-matching records added** | not_triggered / not_triggered | 12.5 → 18.75 | 10.809 → 11.360 |
| 1-11856378-G-C | rs1801133 | none → rs1801133 | 2 / 5 | position_only | none (same) | **yes: 3 non-matching records added** | not_evaluated / not_evaluated (**rationale text differs**) | 0 → 6.25 | 6.176 → 6.728 |
| 13-32914437-GT-G | rs80359550 | none → rs80359550 | 9 / 9 | matched | VCV000009325: Pathogenic (same) | no | not_triggered / not_triggered | 10.625 → 15.938 | 22.285 → 22.707 |
| 12-25398284-C-A | rs121913529 | none → rs121913529 | 4 / 4 | matched | VCV000012583: Pathogenic (same) | no | not_triggered / not_triggered | 9.031 → 14.344 | 22.158 → 22.580 |
| 12-25398284-C-G | rs121913529 | none → rs121913529 | 4 / 4 | matched | VCV000045122: Pathogenic/Likely pathogenic (same) | no | not_triggered / not_triggered | 9.031 → 14.344 | 9.452 → 9.874 |
| 12-25398284-C-T | rs121913529 | none → rs121913529 | 4 / 4 | matched | VCV000012582: Pathogenic/Likely pathogenic (same) | no | not_triggered / not_triggered | 9.031 → 14.344 | 9.452 → 9.874 |
| 7-140453136-A-C | rs113488022 | none → rs113488022 | 7 / 7 | matched | VCV000040389: Pathogenic (same) | no | not_triggered / not_triggered | 10.625 → 15.938 | 22.285 → 22.707 |
| 7-140453136-A-G | rs113488022 | none → rs113488022 | 7 / 7 | position_only | none (same) | no | not_evaluated / not_evaluated | 0 → 6.25 | 6.176 → 6.728 |
| 7-140453136-A-T | rs113488022 | none → rs113488022 | 7 / 7 | matched | VCV000013961: Conflicting classifications of pathogenicity (same) | no | not_triggered / not_triggered | 7.5 → 13.75 | 10.368 → 10.919 |
| 17-7577121-G-A | rs121913343 | none → rs121913343 | 7 / 7 | matched | VCV000043594: Pathogenic/Likely pathogenic (same) | no | not_triggered / not_triggered | 9.031 → 14.344 | 9.452 → 9.874 |
| 17-7577121-G-C | rs121913343 | none → rs121913343 | 7 / 7 | matched | VCV000634682: Pathogenic/Likely pathogenic (same) | no | not_triggered / not_triggered | 9.031 → 14.344 | 9.452 → 9.874 |
| 17-7577121-G-T | rs121913343 | none → rs121913343 | 7 / 7 | matched | VCV000376656: Pathogenic (same) | no | not_triggered / not_triggered | 9.031 → 14.344 | 22.158 → 22.580 |

**What the measurement shows, exactly (n = 22 queries on 10 rsIDs, one capture date):**

* ClinVar `match_status`, `primary_record` (accession, classification, review status), eligible/matched records and context records are **identical in
  all 22**. In **2 of 22** (MTHFR rs1801133 G>A and G>C) the `{rsid}[rs]` search added three records (VCV000128852 Benign, VCV000003522 Likely pathogenic,
  VCV000003521 Conflicting classifications), all `variant_match: false` and not eligible, i.e. other alleles of the same rsID: the candidate list and
  `record_count` change (2 to 5), nothing that is evidence for the queried allele does. The ClinVar `query` list gains the `rsN[rs]` term in all 21 attributed queries.
* Therefore **no BP6 outcome changed (0 of 22)** and **no ACMG classification changed (0 of 22)**. In 1 of 22 (rs1801133 G>C, `not_evaluated`) the BP6 rationale text,
  the interpretation sentence "N other, non-matching ClinVar-catalogued variant(s)" and `clinvar_crossreference` change (2 to 5 other records): text only, same status.
* The interpretation evidence line changes in **21 of 22** (the 21 attributed): "Not catalogued in dbSNP under this exact allele (N other rsID(s) exist at this genomic position, but do
  not match this allele)." becomes "Catalogued in dbSNP as rsN." (`pipeline/interpretation.py`).
* `evidence_sources` gains "dbSNP" in 21 of 22; `confidence_score` rises in 21 of 22 (by 5.3125 or 6.25 points, section 10.4); `priority_score` rises in 21 of 22 (by 0.42 to 0.55);
  priority category and confidence label did not change in this measurement (see its limit below).
* The LIMS/report readers `export_lims._population_frequency` and `clinical_report_builder._population_evidence` return `dbsnp_rsid` / `found` / `rsid` as None / False / None
  today and as the rsID flagged, in 21 of 22; the 1000 Genomes `rsid_hint` expression goes from None to the rsID in the same 21.

**Limits of this measurement, stated plainly.** Ten well-known rsIDs and 22 queries, one capture date, all in genes with extensive ClinVar curation. "No ClinVar result
changed in a way that matters" is a statement about **these 22 queries only**; it does not show that no GRCh37 variant's ClinVar `primary_record` can change. The mechanism
by which it could (the rsID search finding an eligible record that the `chrpos37` positional search missed, because ClinVar indexes some indels at an offset) did not occur here
but is not excluded: the positional search already covers the +-1 window for indels. The confidence label and priority category could not change in this measurement
because every other stage is absent (all labels are Low); the analytic bound is in 10.4. dbSNP build provenance and the 1000 Genomes population frequencies were not measured.

### 10.4 Every evidence-routing change, read from the code (flag ON, GRCh37 run, rsID attributed)

| Consumer (code) | Today on GRCh37 | With the flag |
|---|---|---|
| `dbsnp` block in `geper_results.json` (`pipeline/orchestrator.py::_run_dbsnp_stage` returns `lookup_variant`; embedded by `report/json_builder.py`) | `rsid: null`, `found: false`, `match_status: position_only`, `detail: null`, `matched_records: []` | `rsid` set, `found: true`, `matched`, `detail` (one extra NCBI Variation Services request per attributed variant), `primary_record`, and a new `chrpos_prev_assm` key in each candidate record (flag ON and GRCh37 only) |
| Interpretation evidence line (`pipeline/interpretation.py` ~160-170) | "Not catalogued in dbSNP under this exact allele (N other rsID(s)...)" | "Catalogued in dbSNP as rsN." (measured, 21 of 22) |
| Markdown report `### dbSNP` (`report/report_generator.py::_render_dbsnp`) | the "Not catalogued ... under this exact allele" italic line | `rsID` line plus `Gene(s)` when the detail has them |
| Population Evidence summary lines (Markdown `report_generator.py` ~1123, PDF `report/summary.py` ~2520, via `clinical_report_builder._population_evidence`) | "dbSNP: not found" (a `position_only` result has `found` false) | "dbSNP: catalogued as rsN" |
| `report/models.py` `clinical_variant["dbsnp"]` (`found`, `rsid`) | false / null | true / rsN |
| LIMS export (`report/export_lims.py::_population_frequency`, column `dbsnp_rsid`) | empty | rsN (measured) |
| **Confidence score and label** (`pipeline/confidence_engine.py::_population_quality`; **omitted from the original section 3**) | dbSNP `position_only` adds nothing | a `matched` dbSNP adds source "dbSNP", presence 1.0 and quality 0.6 to the Population Evidence category. The category's contribution rises by exactly 0.3 x `POPULATION_WEIGHT` (2.5), whatever gnomAD says; divided by the sum of the seven category weights (12.0) that is **+6.25 points of 100 before the conflict-penalty multiplier** (measured +6.25, or +5.3125 where one detected conflict's 15% penalty applied, identically in both arms). Label thresholds are 40 / 65 / 85 (`ConfidenceConfig`): **any variant whose full-run confidence score lies within 6.25 points below a threshold changes label** (Low to Moderate, Moderate to High, High to Very High). Not observed in the 22 fixtures only because every other stage is absent there |
| **Priority score and category, and case ranking** (`pipeline/prioritization_engine.py::_confidence_factor`, weight 1.5 of 17.0; `pipeline/case_prioritization.py` uses `priority_score`; **omitted from the original section 3**) | based on today's confidence | up to +0.55 priority points (6.25 x 1.5 / 17; measured +0.42 to +0.55); thresholds 35 / 60 / 80 (`PrioritizationConfig`), so a category can change for a variant within 0.55 below one; a changed priority score can change `case_rank` in a case-level run |
| `evidence_sources` (`pipeline/interpretation_result.py` ~560) and everything reading it: LIMS column `evidence_sources`, the explainability "evidence not contributed" list (`pipeline/explainability_engine.py::_evidence_not_contributed`) | no "dbSNP"; explainability lists dbSNP as "Queried successfully; no record/result found" | "dbSNP" listed as contributing (measured, 21 of 22) |
| ClinVar rsID union (`_run_clinvar_stage` passes `rsid`; `ClinVarClient.query_variant`) | never runs (rsid None) | one extra `{rsid}[rs]` esearch; its UIDs are unioned with the positional ones; the `query` list gains the term; match and primary selection still use `ClinVarClient`'s own allele/position gate (measured: no primary change, 2 of 22 candidate-list changes, section 10.3) |
| 1000 Genomes SAS (`_run_thousand_genomes_sas_stage`: `rsid_hint = dbsnp_result["rsid"] if found`) | no hint, so `_resolve_rsid` on the GRCh37 Ensembl host (PIPE-17; allele-aware, SNV-scoped, per its docstring returns none for indels) | the hint is used, so the Indian-population-frequency section is fed the dbSNP rsID, **including for indels** that the fallback does not resolve (whether Ensembl then returns usable frequencies for an indel rsID was not examined). **Not measured** (no Ensembl population capture was made) |
| Provenance (`orchestrator.py` ~1985-1990) | no dbSNP record on GRCh37 (detail is None and there is no error) | `detail.dbsnp_build` present, so "dbSNP build N" is recorded as `VERSION_KNOWN`. **Not measured** (detail call stubbed) |
| `StageEvidence` / `RawEvidenceBundle` (`pipeline/stage_schemas.py`) | `NOT_FOUND` | `FOUND`; validation only, nothing rendered from it |
| ACMG criteria and `interpretation_outcome` (`pipeline/acmg_rules.py`) | none reads dbSNP; `dbsnp_result` is read once, for the `evidence_queries_completed` gate, which tests `error` only | **unchanged** (measured: 0 of 22 classifications changed, 0 of 22 BP6 statuses; the gate reads `error`, which the rule never sets) |

### 10.5 Consequence for the clinical review

Enabling the flag does not change any ACMG criterion, threshold, classification policy or transcript selection. It **does** change, on GRCh37 runs, the dbSNP
and population lines, the confidence score (always upward, by up to 6.25 points, with possible label changes near 40 / 65 / 85), the priority score (up to 0.55 points,
possible category and case-rank changes), the evidence-source lists, the LIMS `dbsnp_rsid`, `evidence_sources`, confidence and priority columns, and, for indels and for
variants without an `rs` in the VCF ID, the 1000 Genomes frequencies. A GRCh37 re-analysis after enabling is therefore not byte-comparable with the original. The flag is off by
default so none of this happens until the Clinical owner has reviewed it; the golden before/after comparison of section 6.5 is, for this fixture set, section 10.3, and a
full-run comparison on a representative GRCh37 case set (with every stage present, so confidence labels are real) has not been done.

### 10.6 Rollout

1. Leave the flag off. 2. Clinical owner reviews 10.3 to 10.5, in particular the confidence/priority shift, which the original proposal did not list. 3. If approved, enable
per environment with `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH=1`; a GRCh37 run then needs the NCBI Variation Services host reachable for the `detail` call (it already did for
GRCh38). 4. Roll back by unsetting the variable; no data migration is involved. Reports generated while the flag was on are not regenerated by turning it off.

### 10.7 Protected files

The eight protected C3 files (`geper/tests/test_c3_grch37_full_engine.py`, `geper/tests/c3_grch37_replay.py`, `geper/tests/c3_grch37_full_engine_driver.py`,
`geper/PS1_PM5_ASSEMBLY_IDENTITY.md`, and the four files under `geper/tests/fixtures/c3_grch37_brca1_capture/`) were not touched; `sha256sum -c` of the recorded start hashes reports OK for all eight
after the implementation. The C3 harness stubs `DbSNPClient.lookup_variant`, so it neither exercises nor is affected by the rule (section 5 still holds).
