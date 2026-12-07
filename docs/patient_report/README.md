# Patient report wording and layout

**`DRAFT_TEMPLATES_en.json` is a draft written during development. No clinician has reviewed or approved it. It must not be
used for patients as it stands.** The application never loads it by itself.

## How a patient report is made

1. An Approver drafts each section (`POST /review/patient-report-templates`).
2. A second Approver reads it and approves exactly that wording (`.../{id}/approve` with its `body_sha256`).
3. After a clinical report is approved and its final files are generated, the Approver who signed it prepares the patient
   report (`POST /review/reports/{id}/patient-report`), reads the draft PDF (`.../patient-report/document`) and approves
   exactly that content (`.../patient-report/approve` with its `content_sha256`).
4. The patient can download it once the clinical report is released. `.../patient-report/withdraw` stops that.

Nothing is made if a section's template is not approved, a classification is not recognised, or a character cannot be
printed (the PDF font covers Western European text only).

## Sections and placeholders

| Section | Used for | Placeholders |
|---|---|---|
| `frame` | the laboratory's letterhead name and address, introduction, test limitations, next steps, general guidance, full-report note, condition label, signature statement | `{test_name}` |
| `pathogenic`, `likely_pathogenic`, `vus`, `benign`, `likely_benign` | explained once per class, above and below its findings | `{test_name}`, `{genes}`, `{count}` (not in `heading`) |
| `negative` | signed results that list no variants | `{test_name}` |

A condition name is printed only when the Approver picks, for that variant, one that the signed results record for it (a
ClinVar record that matched that variant). Gene-level disease lists are never used.

| Finding | No condition chosen |
|---|---|
| Pathogenic, likely pathogenic | always blocks approval |
| Uncertain, signed results show no completed ClinVar check | blocks: information is missing |
| Uncertain, ClinVar records a condition | blocks until the Approver chooses one, or states none is established (an empty list for that variant) |
| Uncertain, completed check records none | not blocked; prints the `vus` template's `no_condition_statement` |

A `vus` template approved before `no_condition_statement` existed cannot release such a finding: approve a new version.

## Synthetic marking

Content prepared where synthetic data is allowed, or from a record marked synthetic, is stored as `synthetic`. Every page is
watermarked "SYNTHETIC — NOT FOR CLINICAL USE" and its status reads "Synthetic test record". It names no condition and no
clinician: it prints "Condition association not supplied in this synthetic test record." and "Synthetic test record — no
clinical approval." A synthetic draft can never
be approved for real use. The footer is the reference, version, status and page number.

## What blocks approval

**1. Verified records (the rule that protects real patients).** In production, approval needs a current verification of each of:
the organisation, the laboratory (the letterhead name and address), the signing clinician and the patient. The clinical report
must also be approved or released, its seal intact and its final signed files stored. Nothing is verified by default.

- A verification is recorded by an operator with the administrative DSN. No application role, staff screen or API can write one:

      python -m clinical.data_provenance verify --org-id <uuid> --subject patient --id <uuid>           --method "how it was checked" --reference "where the evidence is" --by "who checked"

  `--subject` is `organisation`, `laboratory`, `clinician` or `patient` (for the first two the `--id` is the organisation id).
  `status`, `revoke` and `mark-synthetic` take the same arguments.
- It covers the facts as they were. A changed name, date of birth, registration number, hospital or letterhead needs a new one.
- `mark-synthetic` is permanent. A synthetic subject, or anything in a synthetic organisation, can never be verified.
- A patient download is refused if the approval was not made on verified records, or a record has since been revoked or marked
  synthetic. Reports approved before migration 0027 have no stamp and are not served in production.

**2. The draft's own `review_flags`.** Missing condition information as in the table above; stand-in
letterhead text; and, as a second net only, text that says it is sample data.

## Environments and synthetic data

`CLINICAL_DEPLOYMENT_ENVIRONMENT` is `production` (the default when unset), `staging`, `development` or `test`.

Synthetic data is eligible only when **all three** hold:

1. the environment is `development` or `test`;
2. `CLINICAL_PATIENT_REPORT_ALLOW_SYNTHETIC_DATA=1`;
3. the database is marked, by its owner or a superuser: `ALTER DATABASE <name> SET clinical.data_environment = 'non_production';`

With the switch set in production or staging the service **refuses to start**. A marked database behind production or staging, or
the switch against an unmarked database, makes `/readyz` fail and the report operations refuse. An approval made this way is
stamped synthetic and is never served by a production service, even from a copy of the database.

**Limits.** A verification is a person's statement; the software cannot tell whether it is true. Nothing stops a person with the
administrative DSN from verifying invented data that looks real. These rules cover the **patient report** only: they do not gate
the clinical report's own release.

## Letterhead

The logo is `clinical/assets/geper_logo.jpg`, the file as supplied. The name and address are the `lab_name` and
`lab_address` fields of the `frame` template, so each hospital's are approved by two people and versioned.

## For the clinical reviewer to decide

- The wording itself, including the reading level and translations (only English is supported).
- Whether benign and likely benign changes should be shown to patients at all.
- The sentence for an uncertain finding with no established condition, and the rule for when it may be used.
- Whether every pathogenic finding of the signed report is relevant to the test's indication; the report lists them all.
- Whether "negative" should also cover results that list only benign changes (today those use the `benign` section).
- Whether zygosity, inheritance pattern or carrier status must be shown (the report does not have them today).
- Retiring a template does not withdraw reports already approved with it.
