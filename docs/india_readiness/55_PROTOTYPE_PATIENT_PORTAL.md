# 55. Clickable prototype: the patient's view (synthetic data only)

**A prototype for judging the design. Not a deployment, not a medical report, not validated, and not approved by any clinician.** Every screen carries
a banner saying so. Validation and clinical review come after the design is accepted.

## Run it
Needs a SCRATCH PostgreSQL (its `public` schema is dropped), `moto` and the project's Python dependencies.
```bash
export CLINICAL_TEST_DSN='postgresql://postgres:<pw>@127.0.0.1:<port>/postgres' CLINICAL_TEST_DB_DISPOSABLE=1
PYTHONPATH=. python -m clinical.tests.w6_prototype_server --port 8780
# then open http://127.0.0.1:8780/prototype/   (stop with Ctrl+C)
```
It listens on the loopback address only and refuses any other host.

## What you can click
* **Patient one**: signs in, sees the order journey finished, a released report, and "Show summary" (the plain-language summary, doc 51).
* **Patient two**: signs in, sees an order that has only been placed ("We are waiting for your sample...") and no report.
Credentials are printed when the server starts (made-up, in the page's own demo hint).

![patient one](img/55_prototype_patient_one.png)

## What is real and what is not
* Real: the clinical service and its portal routes, the release gate, the sealed summary, the real report renderer, the real database schema.
* Emulated: the final-report store is an in-process S3 emulator (nothing about real Amazon S3, KMS or Object Lock behaviour is shown).
* Synthetic: all people, the sequencing result documents and the one variant. Nothing is an analysis result.
* Seeding switches staff MFA off for the synthetic staff account (as the tests do) and puts it back before serving; the prototype offers no staff login.
* The patient-summary switch is on **inside this process only**; no default changes.

## Not shown
Staff screens (ordering, review, approval, sealing the summary, the cancel-request inbox) are API only here; there is no staff front end yet.
