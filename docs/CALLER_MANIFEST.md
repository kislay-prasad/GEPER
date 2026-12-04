# Variant-caller completion manifest (`geper-caller-manifest/1`)

Implementation: `shared/caller_manifest.py`. Writer: `kim_pipeline/pipeline/variant_calling/stage.py`. Validators: `bridge/combined_pipeline.py::caller_manifest_for_geper`, `geper/main.py` (`--caller-manifest`), `geper/api/submission_worker.py::_clinical_preflight`.

## Why

A zero-record VCF is either "the caller ran and found nothing" or "the caller never ran / crashed / wrote a header". Only the first may ever become a negative-result draft. The previous boolean (`variant_caller_completed`, `--variant-caller-completed`, "the stage name is in Kim's checkpoint") was a claim that no file backed. **A self-declared completion flag is never proof.** The flag, the CLI switch and the bridge helper were removed; `--variant-caller-completed` is now a hard CLI error, and a boolean in the API field is refused.

## Content

| Block | Fields |
| --- | --- |
| identity | `schema_version`, `run_id` (Kim persists it in its checkpoint, so a resumed run keeps it), `sample_id` |
| caller | `name`, `version`, `binary_sha256` |
| reference | file name, size, SHA-256 of the FASTA, `.fai` checksum, optional assembly |
| input | alignment file name, size, SHA-256 of the BAM *header* |
| execution | command, `started_at`, `finished_at`, `exit_code`, host |
| completion | `status` = `completed`, `completed_at` |
| output | VCF name, `vcf_sha256`, `vcf_size_bytes`, `record_count` |
| integrity | `digest_sha256` over the canonical JSON body; optional `signature_hmac_sha256` |
| upstream (derived manifests only) | the unchanged parent manifest, bound by checksum |

Kim writes the manifest **after** every step that changes the VCF (normalisation, filtering, version stamp) and validates it before the stage returns; a manifest that does not validate fails the stage.

## Rejections (reason codes)

Missing manifest · wrong `sample_mismatch` · wrong run `run_mismatch` · wrong reference `reference_mismatch` / `reference_file_missing` · assembly `assembly_mismatch` · incomplete execution `execution_not_completed`, `execution_exit_code_nonzero`, timestamps invalid · missing or mismatched output checksum `output_checksum_missing_or_malformed`, `vcf_checksum_mismatch`, `vcf_size_mismatch`, `vcf_record_count_mismatch`, `vcf_sample_mismatch` · tampered or invalid manifest `integrity_digest_mismatch`, `field_missing…`, `integrity_signature_invalid`. Validation never raises for a bad manifest; it returns reasons, and the negative-result pathway then refuses (fail closed). `summary.unchecked` lists expectations the caller did not supply, so a partial check is visible, never silent.

## Derivation

The engine reads `filtered_variants.assembly.vcf`, a copy of the caller's VCF with `##assembly` declared. The bridge validates Kim's manifest against Kim's real files and run, then derives a manifest for the copy that embeds the verified upstream manifest unchanged. The engine and the worker validate again; nothing trusts the bridge's verdict.

## Signing (decision open)

`GEPER_CALLER_MANIFEST_HMAC_KEY` enables an HMAC signature; once a key is configured, signatures are mandatory (an unsigned manifest is refused). `GEPER_CALLER_MANIFEST_REQUIRE_SIGNATURE=1` requires one even if validation would otherwise be unkeyed. **Without a key the digest detects accident and casual edits, not a party who can rewrite both the VCF and the manifest.** Whether production must sign, and how the key is held, is a compliance/security decision (see `docs/FOUNDER_ENGINEERING_DECISIONS.md`); it is not decided by this implementation.

## Limits

* It proves that this caller, at this version, ran to completion on this alignment and wrote exactly this file. It does **not** prove the calls are correct, the reference is right for the patient, or the sample was not swapped before sequencing.
* The alignment is identified by its header checksum and size, not a full BAM hash.
* A manifest from a stand-in caller names the stand-in (`SIMULATED-STANDIN`); its structure and integrity are real, its content is not a variant-calling result.
