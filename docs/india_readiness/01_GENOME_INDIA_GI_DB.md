# 01. GenomeIndia (GI-DB) for Indian-specific allele frequencies

**Status (2026-12-08): BLOCKED on licensing. Engineering is ready but switched off.** No GenomeIndia data is used by GEPER today.
IndiGenomes stays retired (`CONFIG.indigenomes.ENABLED` defaults to `False`; a test pins it).

## 1. Why this matters

The only India-related frequency GEPER uses today is 1000 Genomes SAS: 494 samples, all diaspora or non-Indian
(`geper/annotation/thousand_genomes_sas.py`). The optional gnomAD `sas` population priority is also South Asian, not Indian. Neither
represents India-resident population structure, which matters for PM2, BA1 and BS1 (founder variants and endogamous groups).

## 2. What was established, and how firmly

Sources were read on 2026-12-08. `ibdc.dbtindia.gov.in`, `dbtindia.gov.in`, `gidb.igib.res.in` and `clingen.igib.res.in` **could
not be reached** from the development environment (DNS failure), so the terms below are marked as unverified.

| # | Fact | Source | Verified against primary text? |
|---|---|---|---|
| 1 | 10,074 individuals were sequenced (WGS); the current call-set covers 9,772 (4,696 male, 5,076 female) from 83 population groups. | Bhattacharyya et al., *Nature Genetics* 57:767–773 (2025), doi:10.1038/s41588-025-02153-x | **Yes**, full text read |
| 2 | Data is "housed at a dedicated server at the Indian Biological Data Centre (IBDC), Regional Centre for Biotechnology (RCB), Faridabad" and is "accessible for approved research". | same paper | **Yes** |
| 3 | The IBDC GenomeIndia page lists a "GenomeIndia Summary – Allele Frequencies" download; raw data is under managed access through the IBDC Data Access Portal under the FeED Protocols (Biotech-PRIDE Guidelines, 2021). | IBDC pages (search snippets) | **No** |
| 4 | GI-DB (gidb.igib.res.in, maintained by CSIR-IGIB) documents a query API (per-variant `freq` and `AN`; batch cap of 20 locations of up to 100 kb). Its documentation states GRCh38/hg38 with the DRAGEN pipeline. No SLA or uptime commitment was found. | GI-DB docs (snippets) | **No** |
| 5 | The GI-DB terms reportedly prohibit "commercial exploitation (including product development or services) without explicit written permission" from DBT authorities and data custodians, and restrict "clinical decision-making on the data alone". | gidb.igib.res.in/terms.php (snippet; one third-party report) | **No. This is the decisive question, and it must be read in full by counsel.** |
| 6 | IndiGenomes is "intended for purely research purposes"; commercial use "would require licensing" through CSIR-IGIB. | GEPER's own 2026-08-08 audit (`geper/DATA_SOURCE_LICENSE_AUDIT.md`) and snippets | Recorded earlier; unchanged |

**Conclusion:** commercial clinical use of GenomeIndia frequencies needs **written permission from DBT / the data custodians**. No
public statement permits it, and the reported terms point the other way. Whether derived per-variant frequencies may be stored
inside a commercial product, redistributed to hospitals, or accessed by foreign entities is **unknown**.

## 3. Assessment against the four questions asked

| Question | Answer | Status |
|---|---|---|
| Access | Summary AF reportedly open (no registration); raw data via the IBDC portal with committee review. | Unverified for AF; verified that raw data is restricted |
| Licensing | Reported to require explicit written permission for commercial use. | **Blocked: needs counsel and DBT** |
| API reliability | Public research API with batch caps and no SLA found. **Unsuitable as a production clinical dependency even if licensed.** A licensed local copy is the only acceptable design. | Engineering conclusion |
| Commercial-use permission | None held. | **Blocked: external** |

## 4. What engineering built (and did not build)

`geper/annotation/genome_india.py`: a **licence-gated, local-file-only** provider.

* **No network code at all.** A test parses the module and fails if it imports any HTTP or socket library. This is the
  IndiGenomes lesson: a live client of a research-only service was built and then had to be retired.
* **Fails closed** unless every one of these is configured: `GEPER_GENOME_INDIA_ENABLED=true`;
  `GEPER_GENOME_INDIA_LICENCE_REFERENCE` (the permission number); `GEPER_GENOME_INDIA_LICENCE_GRANTED_BY`;
  `GEPER_GENOME_INDIA_COMMERCIAL_CLINICAL_USE_PERMITTED=yes` (a recorded attestation that Legal must back);
  `GEPER_GENOME_INDIA_RELEASE`; `GEPER_GENOME_INDIA_SHA256`; and `GEPER_GENOME_INDIA_SITES_VCF` with a tabix index.
* **Integrity:** the file must hash to the attested SHA-256. A file replaced after a first successful check is refused.
* **GRCh38 only**; exact allele match, never position alone; multi-allelic records return the queried ALT's own values.
* **Provenance on every answer:** source, release, dataset SHA-256, licence reference and grantor.
* **Not wired into ACMG or the report.** Using it as PM2/BA1/BS1 evidence changes classifications, so it goes through the clinical
  validation programme (03) first, with the F-1 rule (a population may narrow PM2 and add benign evidence, never the reverse).

Tests: `geper/tests/test_genome_india_licence_gate.py` (19 tests; `tabix` is replaced by a recorded runner).

## 5. Steps to unblock, with owners

| # | Step | Owner |
|---|---|---|
| 1 | Read the GI-DB terms of use, the FeED Protocols and the IBDC access SOP in full; give a written opinion on commercial clinical use, storage of derived frequencies, redistribution to hospital deployments, and foreign-entity access. | **Legal counsel** |
| 2 | Apply to DBT / IBDC / CSIR-IGIB for written permission covering commercial clinical use of summary allele frequencies (and per-population frequencies, if released). | **Founder + Legal (external approval)** |
| 3 | On permission: obtain the licensed release, record its SHA-256, convert it to a bgzip+tabix sites VCF with AC/AN/AF (a recorded, reviewed script), and set the environment variables above. | Engineering |
| 4 | Validate the frequency's effect on PM2/BA1/BS1 against a truth set before any clinical use (programme 03, study V-4). | **Laboratory partner + clinical lead** |
| 5 | Wire it into the orchestrator and report as a disclosed source, behind the same gate. | Engineering, after step 4 |

Until step 2 completes, this item stays **blocked**, and no GenomeIndia number may appear in any GEPER output.
