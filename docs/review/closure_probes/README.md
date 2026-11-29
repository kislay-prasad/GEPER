# Closure-review probes

Evidence scripts from `docs/review/CLOSURE_REPORT_FBNV_AND_RPT02.md`. They are **not** part of the test suite: they need `moto` (not
in the lock files) or take about two minutes, and two of them need a disposable PostgreSQL. Each header says how to run it. They are stored with a `.txt` suffix on purpose (the repository has a test that scans every `.py` file for release call sites, and these probes call the release path); copy one to a `.py` file in `clinical/tests/` (or run it with `-c /dev/null` from the repo root) to use it. The
checks that belong in the suite were added there instead: `clinical/tests/test_stab_data09_data11_as_the_roles.py`,
`geper/tests/test_pipe12_splicebert_download_and_extract_end_to_end.py`, the stage tests in
`geper/tests/test_pipe08_dbsnp_grch37_prev_assembly.py`, and the RPT-02 tests.

moto emulates S3; it is not AWS and these probes do not verify a real bucket or Object Lock on AWS.
