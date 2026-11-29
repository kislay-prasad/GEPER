# Focused security and integrity review of the 2026-11-28 changes

Scope: DATA-11 (migration 0021), PIPE-12 (checkpoint manifest), and a short pass over RPT-20 and D-02. Scratch databases only; no
production or hospital access; nothing staged, committed or pushed; the eight C3 files byte-identical. Detail: `DATA11_ISOLATION_REVIEW.md`,
`PIPE12_AUTHENTICITY_ASSESSMENT.md`. No clinical policy changed; no test weakened.

## Findings by severity

| # | Severity | Area | Finding | Status after review |
|---|---|---|---|---|
| 1 | **High** | DATA-11 | The application role chooses its own organisation context (`set_config`, clearing it, or inside one statement), so migration 0021's row-level security does not stop it reading or writing another tenant's rows on the four tables it covers. | Demonstrated by tests. Claim reworded: 0021 is least privilege plus defence in depth against bugs, not tenant isolation. A stronger binding was prototyped (proposed file, not a migration); it does not fully close the gap. |
| 2 | **High** | DATA-11 | Only 4 of 40 organisation-scoped tables have row-level security. 36 (patients, orders, reports, sessions, ...) are cross-tenant readable and writable by the application role. | Demonstrated and pinned (count 36). Isolation of those tables is application-enforced. |
| 3 | **High** | PIPE-12 | No pinned model artifact is authenticated by its publisher (0 of 49). The digests are GEPER's own plus host-side or second-channel values; an attacker who controlled an author's account could change file and checksum together. Enformer and Borzoi are third-party ports whose fidelity to the originals cannot be checked. | Assessed live; documented. |
| 4 | Medium | DATA-11 | Binding coverage is incomplete: 80% of statements on the four tables ran unbound in a 347-test sample, including 70% of audit writes, failure audit rows after a rollback, and patient sessions. The policies are permissive when unbound. | Measured. |
| 5 | Medium | DATA-11 | Even the prototype cannot stop a compromised application from minting or reading a live session (it may INSERT and SELECT `sessions`). Real isolation needs the database to authenticate the tenant (definer-only session creation, hashed session ids, RLS on all tables, split web and worker roles). | Pinned by tests that show the attack still works. |
| 6 | Medium | PIPE-12 | Movable references remain: the SpliceFormer production path follows the tag `v1.0.0` (`config.py:2370`), RNA-FM follows HuggingFace `main`, SPiP follows GitHub `master`, MMSplice is installed by version without a wheel hash and its runtime fallback installs it with no version. Digests refuse changed bytes (fail closed), so the effect is availability, not silent substitution. | Documented; options 1 and 2 in the assessment fix it in hours. |
| 7 | Medium | RPT-20 | An unlinked run's manifest is not signed. Someone with write access to the run directory can rewrite the metadata, document, hash, PDFs and manifest consistently and no local check notices. For a linked run the clinical service's recorded hash is authoritative and the export gate compares against it. | Pinned by a test; the binding stops accidental or unauthorised edits of the file, not that adversary. |
| 8 | Medium | PIPE-12 | ESM-2 and Evo 2 are not pinned and are refused (fail closed). Operationally they are unavailable until pinned, including the ESM-2 cache the Docker image seeds. | Known; assessment option 8. |
| 9 | Low | DATA-11 | Unbound, the application role reads every tenant's audit rows (the documented operator query). `clinical_retention` is cross-tenant by design. | Pinned. |
| 10 | Low | D-02 | Equal UUIDs in other textual forms (braces, `urn:uuid:`, no hyphens, upper case) are accepted, so the printed VCF "Sample ID" may differ textually from the platform UUID while being equal. A header with a trailing tab (an empty extra column) and a second `#CHROM` line fail closed or use the first line. The data rows' column count is not cross-checked against the header. | Tests added for each. |
| 11 | Low | PIPE-12 | A cache can still be altered between the check and the load (time of check to time of use). | Documented by the implementer. |
| 12 | Info | PIPE-12 | The only cryptographic verification found is a PEP 740 attestation for the **code** package `borzoi-pytorch` 0.5.1 (verified). HuggingFace exposes no commit signatures. "Signed" GitHub commits only show GitHub performed the merge. Zenodo's immutability rule was not independently confirmed. | Not a weight authenticity result. |

## Questions asked

* **Can DATA-11 genuinely be considered tenant-isolated?** No. It is least-privilege plus a bug-catching defence in depth. Tenant separation of
  the clinical records is enforced by the application. The register status is changed accordingly (see below).
* **Which artifacts have independently verified authenticity?** None (category A is empty for weights). 16 have an independent second channel
  that matches (10 SpliceFormer checkpoints; 5 MMSplice `.h5` files and `layers.py`), with the caveat that the same authors or maintainers
  stand behind both copies. 33 have only a same-origin checksum (SpliceBERT 19, SPiP 6, Enformer 2, Borzoi 2, HyenaDNA 2, RNA-FM and mRNA-FM
  2). 2 are not pinned (ESM-2, Evo 2).

## Required remediation and external dependencies

| Item | Next action | Needs |
|---|---|---|
| DATA-11 isolation | Decide whether the database must resist a compromised application. If yes: DB-authenticated sessions, hashed session ids, RLS on 36 tables, deny-by-default with pre-authentication definer functions, split web and worker roles (prototype shows the binding step). If no: keep the wording as least privilege plus defence in depth. | Founder decision; DBA; independent security assessment (none has occurred) |
| DATA-11 binding coverage | Only worth doing together with deny-by-default | Code change |
| PIPE-12 references | Pin the SpliceFormer production ref, RNA-FM revision, SPiP commit, MMSplice wheel hash and runtime version | Self, hours |
| PIPE-12 evidence | Record the second-channel cross-checks in the manifest; two-person two-network re-derivation | Self, days; a second person |
| PIPE-12 authenticity | GEPER-controlled signed mirror, or authors' signed digests | Key custody and licence review; model authors (not in GEPER's control) |
| PIPE-12 ports | Functional-equivalence tests of the Enformer and Borzoi ports against the originals | GPU and TF environments |
| PIPE-12 ESM-2, Evo 2 | Download in full and pin (C-grade evidence) | Bandwidth, an environment that allows 13 GB |
| RPT-20 | If unlinked local runs are to resist a local adversary, sign the manifest with a key the run directory's writer does not hold | Key custody decision |
