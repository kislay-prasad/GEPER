# Founder / DBA / assessor decision briefs (final engineering closure)

Date 2026-11-30. Branch `c3-ps1-assembly-identity`. **Nothing in this file changes behaviour.** Each brief states the decision that engineering cannot take, the options, the effect, the risk and the engineering recommendation. Statuses in `GEPER_BACKEND_MASTER_REGISTER.md` are the coordinator's to change. No migration (0001 to 0024, rollbacks, `schema.sql`) is edited by any option below unless it says so, and every option that would change migration 0024 is flagged, because 0024 is in the assessor package and its hash is pinned.

Reading key: **Decides** = who. **Options** = the real alternatives. **Effect** = what changes in the system. **Risk** = what could go wrong. **Recommendation** = engineering's view, not a decision.

---

## ONB-41: the operator credential tables are readable without a binding

* **Decides:** the founder, with the hospital DBA (a database design choice that the assessor will read).
* **Options:** (A) accept the residual as documented (the platform service verifies operator credentials itself, so `platform_operators`, `platform_operator_backup_codes` and `schema_migrations` stay readable by `clinical_platform` before any session exists); (B) move the credential check into the database (a `SECURITY DEFINER` verifier using `pgcrypto` `crypt()` or SCRAM, so the platform process never reads a hash) and bind the two tables like the others; (C) keep the design but shrink it: column-level SELECT limited to what login needs, hashes read only inside one definer function that returns a boolean.
* **Effect:** A: none. B and C: a new migration (0025, new assessor package hash), a rewrite of operator login, activation and recovery paths, a re-run of the whole platform suite and of the Docker campaign; under B the bcrypt hashes of 0024 would need a verifier that understands them (pgcrypto `crypt()` verifies bcrypt) or a forced credential reset.
* **Risk:** A: an attacker who owns the platform process can read every operator's password hash, encrypted authenticator secret and backup-code hashes and can lock any operator with five wrong passwords (availability), but still reaches no tenant clinical table. B and C: a credential path rewritten late, a new migration that the assessor has not seen; a defect there locks every operator out (the break-glass CLI covers only never-activated bootstrap operators).
* **Recommendation:** A for the first deployment, stated to the assessor and the hospital DBA as an accepted residual; schedule B as the first item after the assessment if the assessor asks for it. Do not rewrite the credential path inside the freeze.

## ONB-64: the tenant app has no Origin or CSRF-token check

* **Decides:** the founder (a security-control addition to the tenant plane, a behaviour change for every API client).
* **Options:** (A) keep `SameSite=Strict` on the session cookie as the only control (today; documented limitation 5 of `TENANT_PLANE_KNOWN_LIMITATIONS.md`); (B) add the platform app's rule to the tenant app: every state-changing request that carries an `Origin` must carry the request's own host (plus an additive `CLINICAL_ALLOWED_ORIGINS`), and `Sec-Fetch-Site: cross-site|same-site` is refused; requests with neither header (non-browser clients) pass; (C) a per-session CSRF token in a header (a UI contract change).
* **Effect:** A none. B is a small middleware in `clinical/app.py` plus tests, no migration; it can break a legitimate browser client served from another host name or behind a proxy that rewrites `Host` unless the allow-list is set. C needs the UI to send the token.
* **Risk:** A: a cross-site request can ride the cookie only where a browser sends a Strict cookie cross-site (it does not), so the residual is defence in depth, not an open hole; same-site sibling subdomains are the realistic gap. B: a wrong proxy `Host` handling turns every write into a 403 on day one.
* **Recommendation:** B, with the allow-list documented in the hospital deployment runbook and a staging check through the hospital's real proxy before go-live; it is cheap and mirrors the platform plane. Not C for the first release.

## ONB-72: tracking of the explicit-id exclusion of the 18 protected C3 tests in CI

* **Decides:** the founder (the eight C3 files are protected; resolution needs a hash-baseline change or a retirement).
* **Options:** (1) keep the explicit-id deselection indefinitely (today: 18 `--deselect` ids, guard test, document); (2) retire the 18 in favour of the 35-test replacement harness (`geper/api/tests/test_c3_*_platform_identity.py`), which needs a founder-approved edit of the protected files or their removal from the protected list; (3) change the harness itself under a new hash baseline so the 18 can run (a harness change alone does not turn `test_sign_off_content_hash_and_determinism` green: VF-26); (4) obtain Clinical's approval of an unlinked-run policy (tracker C-15) and relax the RPT-10 sample-identity gate.
* **Effect:** 1 none (a standing, tracked deviation; CI green by exclusion). 2 and 3: new baseline in `c3_hashes`, update of the guard test and of the replacement harness pin; 4: a clinical-policy decision plus a code change in the gate (the software answer under Option 1a is "never").
* **Risk:** 1: reviewers may read a green CI as covering the 18 ids; the guard and the document say otherwise. 2 and 3: touching protected files by a worker is exactly what the founder rule forbids. 4: relaxing an identity gate for clinical reports.
* **Recommendation:** keep (1) through the first deployment and the assessment; take (2) when the founder is ready to sign a retirement (the replacement already covers every id, one same-named test per protected id, enforced by a pairing test). Do not take (4) without Clinical.

## VF-26: the protected test pins content-hash version 2, the code writes version 3

* **Decides:** the founder (the file `geper/tests/test_c3_grch37_full_engine.py` is protected).
* **Options:** (a) leave the stale pin where it is (the replacement test asserts 3; the protected one is in the CI exclusion list); (b) amend the single assertion `content_hash_version_of(doc) == 2` to 3 in the protected file under a new baseline hash; (c) retire the protected test with the others (ONB-72 option 2).
* **Effect:** a: none. b: one assertion, new hash in `c3_hashes_start.txt`, the guard test and the replacement harness hash pin; the test still cannot run in CI until the RPT-10 gate question (ONB-72) is settled, so b alone changes no CI result. c: removes the id.
* **Risk:** the pin is a true statement about an old format (RPT-20 moved the writer to version 3, supported 1, 2, 3), not about a defect in the engine; amending a protected file is the risk, not the content.
* **Recommendation:** (a) now; fold (b) or (c) into whichever ONB-72 option the founder picks, so the protected files change once.

## ONB-74: the resend of a PENDING invitation that proposes Administrator is step-up gated (engineering addition)

* **Decides:** the founder (WP9 added the gate beyond the founder's D5 extension; the founder has not commented).
* **Options:** (A) confirm as implemented (a resend replaces the token, i.e. issues a new credential that would activate an Administrator grant, so it needs the Administrator's fresh authenticator code, ticket purpose `privileged_invitation_resend`, bound to the invitation, audited); (B) remove the gate (one condition in `resend_invitation`; resends of other invitations are unchanged either way); (C) extend it to every pending invitation.
* **Effect:** A none. B: a hijacked Administrator session could obtain a usable token for an invitation that was step-up confirmed when it was created. C: every resend needs a code (more friction for ordinary staff invitations, which grant no Administrator or Approver role).
* **Risk:** A: friction on a rare act (resending an Administrator invitation); B: reopens the exposure the grant gate closed; C: unnecessary friction.
* **Recommendation:** A. Record the confirmation in the register so the row stops reading "engineering addition, not confirmed".

---

## Additional decision items found by this closure (not requested, listed so none is lost)

### ONB-53: `GET` and `PUT /admin/organisation/retention-policy` (optional in design 2g)

* **Decides:** the founder, with Clinical (a retention period is a policy decision about clinical data).
* **Options:** (A) do not build the routes (today; `set_retention_policy` stays reachable by no route); (B) build them with the existing `set_retention_policy` (Administrator, audited, bounded); (C) build them with a step-up ticket (a new D5 purpose) and a clinical floor above the current default of 1 day.
* **Effect:** no migration is needed for any option (the table `retention_policies`, its grants and the DAO methods exist); B and C add two routes, which changes the route census pins (107 tenant routes) and the generated permission matrix.
* **Risk:** the lower bound `RETENTION_POLICY_MIN_DAYS` defaults to 1: with a route, a taken-over Administrator session could shorten a hospital's retention to one day and the purge job would then destroy clinical data; today that needs a database-level actor.
* **Recommendation:** A for the first deployment; if the hospital needs it, C with Clinical's range.

### ONB-51: the platform audit route cannot show the hospital-side `invitation_accepted` row

* **Decides:** the founder and the assessor (a row-policy change in a migration; 0024 is frozen).
* **Options:** (A) accept, and rely on the hospital Auditor's own audit read plus the invitation state (`accepted_at` visible in the platform's invitation list); (B) a new migration widening `platform_read` on `audit_log` to the one action `invitation_accepted` for `initial_administrator` invitations; (C) a definer function returning only the acceptance time, address and user agent of initial-administrator invitations.
* **Effect:** A none. B and C: migration 0025, new assessor hash. The break-glass row is NOT a blind spot: it is visible after the re-issued code is used (`test_onb51_platform_audit_visibility.py`).
* **Risk:** B and C widen the operator plane's reach into hospital audit rows, which the design kept at zero.
* **Recommendation:** A, with the operating control already in `OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` (R3: confirm the first Administrator out of band).

### ONB-55 (residual): the proposer rule is the application's only

* **Decides:** the founder / assessor, only if a database-level guarantee is wanted.
* **Options:** (A) keep the application rule added by this closure; (B) a migration adding `a.operator_id <> o.created_by` to `platform_operator_issue_activation` and a refusal audit reason.
* **Effect:** B changes migration 0024 (new hash in the assessor package) or adds 0025 redefining the function.
* **Risk:** A: a caller with the platform role's database credential bypasses the rule; that caller can already do most operator acts.
* **Recommendation:** A.
