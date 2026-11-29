# V3 verification probes (scratch scripts, stored as .txt on purpose)

Evidence scripts for `docs/review/STORAGE_BACKUP_COMPATIBILITY_VERIFICATION.md`. They are `.txt` so no test run collects them and `ruff check .` does not lint them.
They use scratch PostgreSQL clusters and an EMULATED S3 (moto), the dummy credential value `testing`, and the scratch password `stabpw16`; none of this is a real secret.

| File | Use |
|---|---|
| `v3_probe_rpt_chain.py.txt` | copy to `geper/api/tests/v3_probe_rpt_chain.py`; `pytest -s` it. Sections 2.1-2.4 and 3 (end to end with `V3_S3_ENDPOINT`). Delete the copy afterwards. |
| `v3_moto_contract_tests.py.txt` | scratch pytest module (`V3_S3_ENDPOINT=...`): the repository contract + Object Lock probes, both modes |
| `v3_restore_scenarios.sh.txt`, `v3_restore_chain.py.txt`, `v3_snap.py.txt`, `v3_snapdiff.py.txt` | logical dump/restore scenarios, failure injection, report chain after restore, catalogue and data snapshot/diff |
| `v3_pitr.sh.txt` | physical backup + WAL archive PITR on a separate cluster |
| `v3_compat_migration_chain.py.txt`, `v3_run_pg_tests.sh.txt`, `v3_run_verify_trio.sh.txt` | migration chain per PostgreSQL version and the test-file runs |
| `v3_render_payload.py.txt`, `v3_render_with.py.txt` | the renderer in the lock-file venv / trimmed image tree |

Paths inside the scripts name the sandbox (`/tmp/claude-0/...`, `/tmp/v3_*`); adjust them.

**Update by W6 (VF-11, 2026-11-29):** `v3_moto_contract_tests.py.txt` was edited in place: its production-configuration test used boto3's ambient `AWS_ENDPOINT_URL`, which `S3ObjectStore` now refuses; it now uses the explicit test-only
`CLINICAL_ARTIFACT_S3_TEST_ENDPOINT_URL` together with the module pin, and two negative tests were added (the ambient variable is refused; the override needs the pin). The file now holds 48 tests (46 + 2 parametrised negatives) and passes against a moto server
(`scripts/run_emulated_s3_checks.sh` runs it). The other probes are unchanged.
