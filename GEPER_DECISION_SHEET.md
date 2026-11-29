# GEPER decision sheet — 26 pending decisions, grouped

Nothing here has been implemented. Each group needs **one answer** that settles several register items. "Recommend" is my suggestion; the consequences say what changes if you pick it. Item ids refer to `GEPER_BACKEND_MASTER_REGISTER.md`.

(You counted 22; the register now holds 26 because RPT-01, RPT-04, AUTH-11 and AUTH-13 became decisions after that count: each contradicts a recorded ruling or guard.)

| Group | Items | Needs |
|---|---|---|
| A. Consent and cancellation | DATA-03, DATA-04, TST-N01, RPT-03 | clinical |
| B. What a signed report is | RPT-01, RPT-02, RPT-04 | clinical |
| C. Report revision lifecycle | RPT-05, RPT-06, RPT-11, RPT-12, RPT-16, RPT-21 | clinical (+ migration for RPT-11) |
| D. Who may do what | AUTH-04, DATA-02 | clinical / security |
| E. Perimeter and logging | AUTH-02, AUTH-07, AUTH-11, AUTH-13 | deployment / privacy |
| F. Database permissions | DATA-09, DATA-11 | migration (approval and execution are separate) |
| G. Kim pipeline | JOB-01, PIPE-10 | product scope |
| H. One convention | DATA-01 | clinical / legal |
| I. Protected-file / test-environment | PIPE-07, TST-N12 | protected C3 files |

---

## A. Consent and cancellation — one decision settles four items
**Question:** when consent is withdrawn (or the order cancelled) *after* a job is queued, what may still happen?
Today: nothing re-checks consent after queue time; approval and release ignore it; two tests pin "withdrawn while the engine runs still records a completed result".

| Option | What it means |
|---|---|
| **1. Recommend: block *approval and release*; still allow the engine result to be recorded as a draft** | No patient-facing or signed output after withdrawal/cancellation; the lab keeps the draft record. Needs: re-check in `_approve_report` / `_release_report` (small), update TST-N01's pinned tests, align `check_consent` with Policy C (DATA-04). |
| 2. Also block *recording* | Strictest; a long run is discarded when consent is withdrawn mid-run. Larger change in the worker. |
| 3. Keep as is | Documents the risk; no code. |

**Small related choice (DATA-12):** a consent whose `supersedes_id` names nothing of this patient/organisation is currently recorded and the pointer silently ignored (an existing test, `test_w162`, pins this as 201). **Recommend: answer 404 and record nothing** (a consent that claims to replace something that is not there is a data error); it flips one existing test.

**Depends on:** DATA-04 (Policy C alignment) and TST-N01 (tests change with the answer); RPT-03 is the approval/release half. **If you pick 1, I can implement and test it next.**

## B. What a signed report is — three linked questions
- **RPT-01 (which byte string is the signed object?)** Today the server seals `run_document + claims`; the PDFs/JSON are rendered from a local file the server never compares (register DBP-04, decisions D-06/D-07). **Recommend:** the server-sealed document is the object of record; at `approve()` the tool refuses unless the local file's canonical document equals the server's, and the manifest carries the server hash. Old runs: refuse with a clear "unbound" message unless you want a grace mode. *Consequence:* changes the link-file contract and adds a read endpoint (large, XL effort); invalidates nothing already signed.
- **RPT-02 (patient and sample identity on the signed report):** the signed PDF/JSON carries no patient or platform sample id. **Recommend:** print the platform sample id and a patient identifier you approve (not the full name, per your privacy stance). Needs your identifier/de-identification contract; depends on RPT-01 (a new hash version, never retroactive).
- **RPT-04 (approve/release/retract without a printed identity):** an earlier ruling says legacy accounts approve as before and the gate is at the point of use (pinned by `test_r10_clinician_identity`). **Recommend:** keep approval as is, but refuse *approve* (not retract) for accounts without identity **after a backfill date**; leave retraction ungated so a safety retraction is never blocked. *Consequence if you instead gate everything now:* every Approver without a recorded identity is locked out until an Administrator sets it (I measured ~240 test fixtures also need identities).

## C. Report revision lifecycle — decide as a set
RPT-05 (validate the replacement report of a retraction: same patient), RPT-06 (reviewer disagreement is write-only: should an open disagreement block approval?), RPT-11 (retraction notifications are owed but never listed or acted on), RPT-12 (a retracted report is still exported to a LIMS), RPT-16 (a superseded original can still be released to the portal), RPT-21 (no reject/return path; amendments cannot change content).
**Recommend:** (1) RPT-05 and RPT-16 are safe-by-default fixes — I would implement "replacement must be a same-patient, same-organisation report" and "superseded reports cannot be released" as soon as you confirm; (2) RPT-12: block LIMS export of a retracted report (fail closed); (3) RPT-06: an *open* disagreement blocks approval until acknowledged; (4) RPT-11 and RPT-21 are features (notification worklist, reject/return) and need a short design from you. RPT-11's "done" record needs a migration.

## D. Who may do what
- **AUTH-04** — an Administrator can grant themselves Interpreter + Approver and sign off alone. **Recommend:** forbid self-assignment of Interpreter/Approver (a *different* Administrator must grant it); optionally require two people for sign-off (D-05). *Consequence:* a one-person lab cannot onboard its own approver without a second administrator.
- **DATA-02 (rest)** — who may call `create_interpretation / create_report / create_reanalysis`; an earlier ruling made this a separate decision. **Recommend:** Interpreter for interpretations and re-analyses, Interpreter or Approver for report drafts. Also whether a read receipt may name a user other than the caller (**recommend: no**, existing tests pin "yes", they change).

## E. Perimeter and logging
- **AUTH-11 (security headers)** — **Recommend: set `Cache-Control: no-store`, `nosniff`, HSTS, frame-deny at your reverse proxy** (zero code, and the clinical app has a guard that forbids middleware). Alternative: you approve app middleware and replace the guard.
- **AUTH-13 (system-principal session usable as a bearer)** — exposure is defence in depth (the id lives only in worker memory). **Recommend: leave as is and keep the id out of logs**; the real fix needs a `users` read on every request (a guard records you refused that) or a schema change.
- **AUTH-02 (login throttle is one global bucket behind the proxy)** — **needs your proxy topology** (trusted hop count / `X-Forwarded-For`). **Recommend:** key on the first untrusted hop; I will implement it once you give the topology.
- **AUTH-07 (patient name and date of birth in the append-only audit log)** — privacy/legal ruling; **recommend:** stop writing them for new rows (identifiers only). Existing rows need a migration decision (they cannot be edited under the append-only rule).

## F. Database permissions (migration)
- **DATA-09** — the retention principal can rewrite `retention_days` and un-tombstone. **DATA-11** — `clinical_app` keeps table-wide UPDATE on consents, orders, samples, exceptions, users. **Recommend:** one migration (0014) that narrows both with column-level grants and triggers, rehearsed with the existing harness before any real database; approval and execution stay separate decisions. *Consequence:* any code path that updates a now-forbidden column fails loudly, so the full clinical suite is the gate.

## G. Kim pipeline (FASTQ → VCF)
- **JOB-01 / PIPE-10** — resume keyed by sample id only. **Recommend: decide D-18 first.** If Kim is **retired**: remove or quarantine it (no fix needed). If **supported**: I bind the checkpoint to input hashes the same way as PIPE-01..03 (about a day, no clinical impact).

## H. One convention
- **DATA-01** — a 29-February birth date crashes retention arithmetic. **Recommend:** the 18th birthday of a 29-Feb DOB is **1 March** in non-leap years (the common legal reading in most jurisdictions); say if your jurisdiction uses 28 February. One-line fix plus tests once you answer.

## I. Protected-file / test environment
- **PIPE-07** — reference sequence / MMSplice exon queries select the build via the default coordinate system (suspected). Verifying it needs the C3 fixtures, which are protected. **Recommend:** I read-only verify against them (no edit) if you allow that read.
- **TST-N12** — the 74 known `geper/tests` failures are stub/missing-dependency artefacts. **Recommend:** mark the 54 torch tests `skipif(stubs active)` with a reason (visible, not red locally, still run in CI) and install `einops` in the test venv; the C3 driver itself stays untouched unless you allow it.

---

### Suggested order (largest unblock first)
1. **A** (consent) — blocks four items and the clinical go-live argument.
2. **B** (report identity and binding) — the remaining P0 integrity risk.
3. **C** subset RPT-05, RPT-16, RPT-12 (small, safe).
4. **D** AUTH-04.
5. **H** DATA-01 (one line).
6. **F** migration, **E** proxy items, **G** Kim, **I** protected-file reads.
