# VF-06: independent review of `.gitleaksignore` (evidence package for the reviewer)

**Founder decision (2026-12-03): Option B. An INDEPENDENT reviewer is required.** The founder is NOT recorded as the independent reviewer. No reviewer has been named or has signed. The `Reviewed by:` line of `.gitleaksignore` stays BLANK. Status: FIXED BUT NOT VERIFIED until a named independent reviewer signs (BLOCKED BY EXTERNAL APPROVAL for the sign-off).

## What the reviewer is asked to do
1. Confirm, for each of the 11 entries below, that the matched text is not a credential (inspect the line in the file at the stated path and, where noted, in history).
2. Confirm that pinning by `path:rule:line` is an acceptable trade-off (a real secret pasted on the same line would be suppressed; the guard test `geper/tests/test_b2_secret_scan_allowlist.py` pins that no entry is a wildcard, duplicate or stale).
3. If satisfied, write their own name and the date on the `# Reviewed by:` line of `.gitleaksignore` in a commit of their own. Engineering must not fill it in.

## Entries (11; line numbers are those of the file at HEAD)
| # | Fingerprint | Engineering classification (not an approval) |
|---|---|---|
| 1 | geper/tests/fixtures/c2_content_hash_legacy_documents.json:generic-api-key:169 | 64-hex SHA-256 of a synthetic ClinVar record under key `clinvar_key_absent` |
| 2 | geper/tests/fixtures/c2_clinvar_record_types.json:generic-api-key:1 | public variant labels (GENE_c..., GENE_star...) in one JSON line (4 matches, 1 fingerprint) |
| 3-4 | clinical/tests/test_stab_auth09_route_census_hostile_inputs.py:generic-api-key:225, :226 | synthetic test passwords for in-process hostile-input tests against a throw-away DB |
| 5 | geper/api/tests/test_ops_n01_engine_environment.py:generic-api-key:107 | the NAME `GEPER_NCBI_API_KEY`, not a value |
| 6-9 | geper/tests/test_pipe12_w4_esm2_evo2_pins.py:generic-api-key:35, :36, :42, :43 | public HuggingFace git blob SHA-1 pins (35-36) and base64 of public tokenizer/config JSON (42-43) |
| 10 | clinical/tests/test_onb_platform_no_store.py:generic-api-key:61 | made-up passphrase literal of a no-echo test (ONB-79); variable renamed at HEAD |
| 11 | docs/review/evidence/onb59/publisher_metadata/facebook_esm2.json:generic-api-key:1 | public HuggingFace Space names (owner/name) in a raw API response (CI run 681 false positive); list removed at HEAD, stays in history |

## Evidence already produced (engineering, not independent)
- GitHub run 681 (id 47072439977, cf36e31) FAILED the gitleaks job on entry 11's file (2 findings, false positives, history commit cf36e31) and is fixed by this entry plus removal of the list; runs 678-680 passed gitleaks. GitHub run 678 (id 47001934361, 8ea7c27): job `secret scan (gitleaks)` success, 843 commits scanned, no leaks found; run 679 (id 47046401487, ce2b206): all 9 jobs success including gitleaks. The gitleaks image is digest-pinned (v8.30.1).
- Local: gitleaks 8.30.1 over full clone history, no leaks found (register VF-06, 2026-11-30).
- Allow-list guard tests pass (`geper/tests/test_b2_secret_scan_allowlist.py`).
- Longer record: `docs/review/CI_READINESS_PACKAGE.md` section "Secret scan"; register row VF-06.

## Suggested independent checks
```bash
gitleaks detect --source . --redact -v            # with the repo's .gitleaksignore: expect no leaks
gitleaks detect --source . --redact --gitleaks-ignore-path /dev/null -v   # without it: lists the raw findings to compare with the table
sed -n '<line>p' <path> | cut -c1-80              # inspect each pinned line
git log --oneline -S'<snippet>' -- <path>         # when it entered history
```
Reviewer identity, independence statement and date: ________ (to be completed by the reviewer, not by engineering).
