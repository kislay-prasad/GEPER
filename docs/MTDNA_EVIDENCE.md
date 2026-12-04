# Mitochondrial (mtDNA) evidence and interpretation

Scope: what GEPER does for a chrM variant, what it deliberately does not do, and why. Nothing here is a clinical validation.

## What is implemented

* `geper/pipeline/mtdna/population.py` reads **gnomAD v3.1's mitochondrial callset** (GRCh38 chrM, 18,164 records) from a local, integrity-checked
  snapshot. It is separate from the nuclear gnomAD lookup, which never queried chrM (so "absent" used to mean "wrong resource asked").
* `ACMGRuleEngine` now evaluates **PM2_Supporting, BA1 and BS1 for chrM variants** from that snapshot using the McCormick et al. 2020 mtDNA
  specification (Hum Mutat 41:2028-2057, doi:10.1002/humu.24107). The other criteria keep their existing mtDNA gating (PVS1, PP3, BP4, BP7
  inapplicable to the compartment; PS1/PM1/PM4/PM5/BP1/BP3 gated for tRNA/rRNA genes; nine criteria with no integrated source stay `not_evaluated`).
* The sample's **heteroplasmy** (from the VCF's per-sample allele fraction, which the parser already measured) is reported as context:
  homoplasmic (>= 0.95), heteroplasmic (0.10-0.95), or low-level (< 0.10), with the specification's caution below 20%. It does not alter a class.
* Output: `variant["mtdna"] = {population, heteroplasmy, assembly}` in the results JSON; each criterion's `details` carries the counts and provenance.

### Thresholds (read from the primary text, section "PM2, BA1, BS1: Variant frequency")

| Criterion | Rule | Source sentence |
|---|---|---|
| PM2_Supporting | frequency < 0.00002 (1/50,000) | "Variant frequency below 0.00002 ... is considered supporting evidence for pathogenicity" |
| BA1 | frequency > 0.01, stand-alone benign, absent conflicting evidence | "variant frequency exceeding 0.01 (1%) is considered stand-alone evidence for benign classification" |
| BS1 | 0.005 - 0.0099 | "an allele frequency of 0.005 - 0.0099 ... is strong evidence for benign classification" |

Frequency basis (a stated implementation choice, not in the specification): BA1/BS1 use the homoplasmic allele frequency (gnomAD `AF_hom`, heteroplasmy
>= 0.95); PM2 uses total carrier frequency `(AC_hom + AC_het) / AN`, so any observation withholds PM2. Sites carrying the callset's own
`artifact_prone_site` / `indel_stack` filters are reported `not_evaluated`. A missing or unusable snapshot is `not_evaluated` with the reason, never "absent".

## Source availability (verified 2026-12-03 from this environment)

| Source | Status | Evidence |
|---|---|---|
| gnomAD v3.1 chrM sites VCF | **Integrated** | Public GCS object, 5,150,029 bytes, sha256 `507e4a1f...f181f99`, 18,164 records. Fields used: AN, AC_hom, AC_het, max_hl, FILTER, hap_defining_variant. Licence: gnomAD primary data CC0 1.0 (`geper/DATA_SOURCE_LICENSE_AUDIT.md`). |
| MITOMAP | **BLOCKED for automated retrieval** | `mitomap.org` answers automated clients with a Cloudflare challenge (`cf-mitigated: challenge`, HTTP 403), including the documented API path. Bypassing a bot challenge is not done. Its export format and terms therefore could not be verified here, and no parser was written against an unverified format. Needs a human to obtain an export under MITOMAP's terms, or MITOMAP's agreement to automated access. |
| HelixMTdb | **BLOCKED (unverified)** | The data-release page that previously hosted it returns 404 (`helix.com/pages/mitochondrial-data-release` redirects to a 404). Availability, format and licence could not be verified. Not integrated. |
| ClinVar (mt records) | already integrated | Used as a cross-reference only; never forces a class. |
| In-silico mt predictors (MitoTIP, APOGEE, HmtVar, ...) | not integrated | PP3/BP4 need all predictors to agree; none available, so those stay inapplicable. |
| Haplogroup assignment | not implemented | See limitations. |

## Building the snapshot

```bash
python geper/scripts/build_mtdna_snapshot.py OUT_DIR          # downloads, verifies the pinned sha256, writes gnomad_v3.1_chrM_snapshot.tsv.gz
export GEPER_MTDNA_GNOMAD_SNAPSHOT=OUT_DIR/gnomad_v3.1_chrM_snapshot.tsv.gz
```

The snapshot is a generated artefact: **never commit it**. It carries `#source_sha256`, `#release`, `#licence` and a body hash that the loader re-checks
(a tampered or truncated file is refused). Without the variable the mtDNA frequency criteria are `not_evaluated` ("snapshot not configured").

## What the tests show, and do not show

`geper/tests/test_mtdna_population_evidence.py` uses 7 records copied verbatim from the real gnomAD file (`tests/fixtures/gnomad_v3_1_chrM_excerpt.vcf`).
With the real numbers:

| Variant | Real gnomAD-mt numbers | Result here |
|---|---|---|
| m.263A>G, m.15326A>G, m.8701A>G | AF_hom 0.99 / 0.99 / 0.30 | BA1 -> **Benign** |
| m.3243A>G (MELAS) | AF_het 0.011% (6/56,383), AF_hom 0 | PM2 not met, no BA1/BS1 -> **VUS** |
| m.11778G>A (LHON) | AF_hom 0.019%, AF_het 0.023%; haplogroup-defining flag | PM2 not met -> **VUS** |
| m.14484T>C (LHON) | AF_hom 0.053%; haplogroup-defining flag | BA1 not met -> not benign, **VUS** |
| m.8993T>G (NARP) | filtered `npg`, zero passing observations | PM2_Supporting only -> **VUS** |
| unlisted position | absent | PM2_Supporting only -> **VUS** |

The tests prove the engine applies the published thresholds to real frequencies, never forces a class from insufficient evidence, surfaces conflicts, and
refuses unavailable/tampered sources. They do **not** prove clinical validity. In particular, the three well-known pathogenic variants remain VUS
because the evidence GEPER can actually obtain is population frequency alone: reaching Likely Pathogenic/Pathogenic needs segregation, functional
(cybrid / single-fibre), de novo, phenotype (PP4) and case-count (PS4) evidence that is not integrated and, for several, requires clinician-supplied data.
That is the correct fail-safe, not a defect, but it means GEPER cannot yet classify an mtDNA pathogenic variant on its own.

## Owner decisions (recorded 2026-12-04)

1. **gnomAD-mt is population evidence only.** It supplies PM2_Supporting, BA1 and BS1 inputs and nothing else. It is **not** sufficient evidence for a definitive pathogenic
   classification, and the code cannot produce one from it: `TestPopulationEvidenceAloneNeverReachesPathogenic` sweeps absent / rare / observed-at-every-band / filtered /
   unavailable population states and asserts the class is only Uncertain Significance, Likely Benign or Benign, with at most one pathogenic point (PM2_Supporting).
2. **Insufficient evidence stays VUS.** There is no code path that raises a class for want of other evidence.
3. **MITOMAP and HelixMTdb remain integration blockers** (table above): MITOMAP is behind a Cloudflare bot challenge (needs a human-obtained export under MITOMAP's terms, or MITOMAP's
   agreement to automated access); HelixMTdb's data-release page returns 404 (availability, format and licence unverified). No parser was written against an unverified format.
4. **Provenance is preserved**: every mtDNA criterion's `details` carries source, release, snapshot body hash, counts and filters; `variant["mtdna"]` carries the population block, the
   heteroplasmy context and the assembly (`GRCh38 chrM (rCRS)`). A missing/tampered snapshot is `not_evaluated` with its reason, never "absent".
5. **mtDNA-specific interpretation** stays separate from nuclear assumptions (compartment gate; the nuclear gnomAD lookup never queries chrM).

## Known limitations and decisions needed

1. **Haplogroup**: the individual's haplogroup is not determined. The specification treats a haplogroup-defining variant as benign in that haplogroup and
   as an ordinary variant in another; GEPER therefore records the callset's `hap_defining_variant` flag as context and decides BA1 on frequency only.
2. **MITOMAP and HelixMTdb** are not read (blocked above); the specification's frequency evidence is GenBank/MITOMAP- and HelixMTdb-based. gnomAD-mt
   (about 56,000 genomes) is a different, differently-biased cohort (it under-represents several lineages). The owner has accepted it as population evidence only (above);
   whether it is adequate as the sole frequency source for production reporting remains a clinical-owner question.
3. **No pathogenic-direction criteria beyond PM2_Supporting** are computable (no PS3/PS4/PP1/PP4/PM6 data path for mtDNA exists).
4. **Heteroplasmy** is context, not a criterion; BP2/BP5 (alternate cause) are not evaluated.
5. **Validation**: unit tests on real frequency data are not a clinical validation. Validation against curated mtDNA variant sets (for example the
   specification's own pilot variants) with expert review is still required before clinical use.
