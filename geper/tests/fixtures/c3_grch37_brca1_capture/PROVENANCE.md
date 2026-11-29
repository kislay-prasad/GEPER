# c3_grch37_brca1_capture: minimised real responses for the C3 GRCh37 full-engine validation

Used only by `tests/test_c3_grch37_full_engine.py` (driver `tests/c3_grch37_full_engine_driver.py`, replay layer
`tests/c3_grch37_replay.py`). Test fixtures only; no production code reads them.

## What it is
`capture_minimized.jsonl.gz` holds 18 recorded HTTP GET responses (all HTTP 200), one JSON object per line with
`captured_at`, `method`, `url`, `params`, `status`, `content_type`, `body_sha256`, `body_bytes`, `body` (and, on the ClinVar
`efetch` record, a `minimization` note). `provenance.json` lists every request kept and every record left out.

| Endpoint | Host | Why |
|---|---|---|
| `/lookup/symbol/homo_sapiens/BRCA1?expand=1` | grch37.rest.ensembl.org | GRCh37 transcript structures (31 transcripts, kept whole) |
| `/sequence/id/{ENST00000471181,ENST00000357654}?type=cds` | grch37.rest.ensembl.org | CDS sequences |
| `/xrefs/id/{ENST...}` (RefSeq_mRNA, RefSeq_peptide) | grch37.rest.ensembl.org | RefSeq mapping |
| `/sequence/region/human/17:41275774-41276281` (4 variants of the request) | both Ensembl hosts | the GRCh37 window three ways (the pipeline's own route: GRCh38 host with `coord_system_version=GRCh37`; GRCh37 host with and without the parameter) and a bare GRCh38-host request for the same numbers (returns GRCh38 bases: a control) |
| `/sequence/region/human/17:43123757-43124264?coord_system_version=GRCh38` | rest.ensembl.org | the GRCh38 window of the same variants (GRCh38 control run) |
| ClinVar `esearch` x4 (`17[chr] AND {41276042..41276045}[chrpos37]`), `esummary` (26 UIDs), `efetch` (rettype=vcv, 26 UIDs) | eutils.ncbi.nlm.nih.gov | real GRCh37-term ClinVar responses |

Retrieved 2026-11-25 06:46-06:48 UTC with Python `requests`; NCBI requests carried `tool=GEPER_validation` and no email; no
credentials or personal data were sent. ClinVar build stamp (from the omitted einfo record): `Build261123-1425.2`, last
update 2026/11/24 09:36; Ensembl GRCh37 assembly stamp `GRCh37.p13`. The Ensembl release number was never requested and is
**not** recorded.

## Hashes and sizes
| Item | SHA-256 | Bytes |
|---|---|---|
| original capture, all 22 responses (kept read-only outside the repository, never modified) | `b3b21e37e28894d74242e54589d62bbac138e72ca5a57800ad6665dc6c38108b` | 6,094,706 |
| original ClinVar `efetch` body | `112967d6d46734d00cb0ca2dea7c273e73604ffd9c4a819742820766a88c56a6` | 5,565,184 |
| **`capture_minimized.jsonl.gz` (this fixture)** | `36228def7612fa19458f6262c66832708b0c4aa79a0b9a7280da44453a82e506` | 29,282 |
| `capture_minimized.jsonl.gz` decompressed | `31d866fd2a39041b5bf54e3760705b8128744a814ed663749c11bb76936eeefc` | 312,967 |
| minimised ClinVar `efetch` body | `d384c192c33afeefd7db076d2c98d257ccbb807475c8e60a777af66ec1e7459e` | 91,832 |
| `parse_vcv_submitters(...)` result for the original efetch AND for the minimised one (canonical JSON) | `7abbf1f88e3b2b5f5240fe3374348cbc93df6d1236c0a1d61466889bec2f2bff` | |
Per-request body hashes are in `provenance.json`; the test recomputes every one. The two fixture hashes identify the
shipped file; the compressed bytes depend on the zlib implementation used to write it (see step 4), so the test checks the
two SHA-256 pins and the gzip header, and does not re-compress.

## Extraction procedure
`minimize_capture.py` (this directory):

```bash
python3 minimize_capture.py --geper-root <repo>/geper --original <capture_log.jsonl> --out <dir>
```
It needs the original capture, which is not in the repository, so it cannot be re-run from the repository alone. It writes
`capture_minimized.jsonl.gz` and `minimization_summary.json` (hashes, sizes, kept and omitted records, efetch reduction).

**How `provenance.json` was produced.** Not by the script: it was assembled once from the script's
`minimization_summary.json` plus the retrieval metadata, external data stamps and privacy-check results recorded at capture
time, and then edited by hand twice (the wording of the e-mail note below; the original `Citation` element count, corrected
to 2,059). The test checks `provenance.json` against the shipped fixture (every record's URL, parameters, status and body
hash; the pinned hashes and sizes); it does not regenerate it.

Steps of the script:
1. Leave out the four records nothing reads: `/info/ping` (x2), `/info/assembly/homo_sapiens`, ClinVar `einfo` (their URL,
   size and hash stay listed in `provenance.json`; their stamps are recorded above).
2. Per record keep `captured_at, method, url, params, status, content_type, body_sha256, body_bytes, body`; drop `elapsed_s`
   and `final_url`.
3. Keep every body byte for byte **except** the ClinVar `efetch` XML (below).
4. Re-encode as gzip level 9, mtime 0, empty filename. The content is determined by steps 1-3; the compressed bytes also
   depend on the zlib implementation (e.g. zlib-ng differs), so a re-run elsewhere may give a different file SHA-256 with
   the same decompressed SHA-256. The test checks the header fields (gzip, deflate, no file name, mtime 0) and both hashes.

### What was verified in the code before minimising the efetch XML
The only code that reads the VCV XML is `utils/ncbi_eutils.py::parse_vcv_submitters`, called from
`ClinVarClient._fetch_submitters` and `ClinVarCodonLookup._fetch_submitters`. It reads `VariationArchive@VariationID` and,
for each `ClinicalAssertion`, the `ClinVarAccession` child's `SubmitterName`, `OrgID` and `Accession`. No production or test
code reads a `Comment`, `Classification`, citation, trait or allele element of that XML (searched: no other `efetch`/VCV
consumer exists; ClinVar classification, titles, placements and trait names reach the engine through `esummary`, which is kept
in full).

### Retained in the efetch XML (all attributes verbatim)
XML declaration; `ClinVarResult-Set`; all 26 `VariationArchive` elements; their `ClassifiedRecord/ClinicalAssertionList`;
all 190 `ClinicalAssertion` elements, each with only its `ClinVarAccession` child (`Accession`, `Version`, `Type`, `OrgID`,
`SubmitterName`, `OrganizationCategory`, dates).

### Excluded from the efetch XML, and why
Submitter free-text `Comment` elements (118), literature `Citation` elements (2,059) and their `CitationText` elements (231)
(counts of parsed XML elements in the original response), `Classification`/`Classifications`
blocks, `ClinVarSubmissionID`, `SubmissionNameList`, observation/trait/allele/HGVS/attribute elements, `RCVList`,
`TraitMappingList`, `DeletedSCVList`, `RecordStatus`, `Species`, `SubmitterDescription`. Reason: none is read by any code or
test (above); the comments are submitter-authored free text, one of which contains a submitting
organisation's contact e-mail address (twice; deliberately not reproduced here); the rest is bulk annotation unrelated to this validation.

### Equivalence
`parse_vcv_submitters` returns the identical result for the original and the minimised XML (26 variation ids, 190 assertions;
checked by the script, which stops otherwise, and re-checked by the test against the hash above). This is equivalence for the
only consumer of the XML. That the validation outcomes are unchanged is shown only by the full test run, not by this note.

## Privacy and licensing assessment (verified facts, then what remains uncertain)
Verified on the shipped fixture by the test: no e-mail-like string in any body; no `@` in the efetch XML; the efetch XML has
no `Comment`/`Citation` element, no child of `ClinVarAccession`, no text node at all. The other kept bodies (Ensembl, esearch,
esummary) contain structured data only. The 95 distinct submitter names retained are organisation or laboratory names that the
product itself prints as "submitted by ..." in its reports; some labs carry a principal investigator's surname in the lab name.
* ClinVar (NCBI): the repository's licence audit (`geper/DATA_SOURCE_LICENSE_AUDIT.md`, `THIRD_PARTY_NOTICES.md`) records
  NCBI's statement that information created by or for the US government on the site is in the public domain and may be freely
  distributed and copied; the repository already carries ClinVar esummary fixtures.
* Ensembl REST: the same audit records "no restrictions on access to, or use of, the data"; it notes that the Ensembl legal
  page could not be fetched directly and was quoted from an indexed copy.
* **Not established by this work:** whether any individual ClinVar submitter asserts rights over its submission text (not
  relevant to the retained identifiers and organisation names, and the free text is no longer shipped); the licence of the
  Ensembl responses beyond the audit's quotation. This is a summary of the repository's own audit, not legal advice, and no
  permission is claimed beyond what the audit states.
