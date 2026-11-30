# Authentication and organisation resolution: the flows, step by step

How a person proves who they are to the **tenant service**, how the service works out **which hospital** they belong to without being told, what it answers in each case (and why those answers are what they are), and how invitation, activation and password reset create and change credentials. It describes the code (`clinical/auth_endpoints.py`, `clinical/data_access.py`: `login`, `login_resolving`, `_verify_second_factor`; `clinical/password_policy.py`; the `auth_*` functions of migration 0024) and the behaviour observed over HTTP in the Docker run of 2026-11-29 (check ids such as `L.4` are those of `scripts/compose_validation/validate_onboarding_stack.py`; counts are in `TENANT_ISOLATION_EVIDENCE.md`).

**What this is not.** It is not an independent security assessment, a DBA review or a hospital approval; none exists. The platform operators' login (a separate identity namespace, cookie and role) is in `PLATFORM_OPERATOR_GUIDE.md`.

---

## 1. The two kinds of credential in play

| Kind | Where it lives | Lifetime | What it opens |
|---|---|---|---|
| **Session** (cookie `clinical_session`, or `Authorization: Bearer`) | a 256-bit random token; only its SHA-256 is stored (`sessions.token_hash`); bound in the database to one organisation and one user | idle 30 minutes, absolute 24 hours; ended at once by deactivation, suspension, password reset, logout | the staff routes |
| **One-time token** (`activation_token`, the MFA enrolment `code`) | a 256-bit token (invitations) or a bcrypt-hashed code (enrolment); the invitation row stores only the SHA-256 | invitation 1 to 336 hours (default 72); enrolment code 24 hours; single use | exactly one act: activation, password reset, authenticator enrolment |

There are three **session kinds**, each with its own cookie, table and role: the staff session above, the patient portal session (`clinical_patient_session`, `Path=/portal`, not part of staff onboarding) and the **platform operator session** (`__Host-platform_session`, served by a different process with a different database role). A token of one kind presented as another is the same generic 401 (checks `A.27`, `A.28`).

---

## 2. Login: `POST /auth/login`

Request: `email*`, `password*`, `totp_code`, optional `org_id`. The person normally supplies **no organisation**.

### 2.1 With `org_id` (the legacy contract, unchanged)

The account is looked up by `(org_id, email)`. The work is the same whatever is wrong (a dummy bcrypt comparison stands in for a missing or locked account), so latency does not say which part failed.

### 2.2 Without `org_id` (`DataAccess.login_resolving`)

```
client                         tenant API (clinical_auth connection)                        database
  | POST /auth/login {email, password, totp_code}                                              |
  |------------------------------------------------------------------------------------------>|
  |   per-source throttle: 10 per 60 s (429 beyond)                                             |
  |   candidates = non-system accounts with lower(email) = lower(address),                      |
  |                ORDER BY org_id, at most 3 (+1 to detect "more than 3")                      |
  |   > 3 candidates ........ spend 3 dummy bcrypt checks, audit organisation_required, 401      |
  |   else EXACTLY 3 bcrypt verifications, whatever the candidates are:                         |
  |        real hash compared only for an account that is not locked and whose organisation     |
  |        is `active`; every other slot is spent on the dummy hash                              |
  |   matched = candidates whose password verified                                              |
  |   none matched ........ count ONE failed attempt on each candidate whose real hash was      |
  |                         compared, audit each (invalid_password / locked_out /                |
  |                         organisation_disabled / unknown_user), answer 401                    |
  |   matched but `disabled` ............................ audit user_disabled, 401 (after the    |
  |                         password, so "is it disabled?" needs the password)                   |
  |   >= 2 eligible ....... 409 organisation_choice_required + [{org_id, name}], no cookie,     |
  |                         NO authenticator check, nothing counted                              |
  |   1 eligible:                                                                               |
  |      no authenticator enrolled ............... 403 second_factor_enrolment_required         |
  |      authenticator code wrong / missing / replayed ... count one failure, 401               |
  |      else reset the counter, open the session, audit login_succeeded                         |
  |<------------------------------------------------------------------------------------------|
  | 204 + Set-Cookie: clinical_session=...; HttpOnly; Secure; SameSite=Strict; Path=/           |
```

### 2.3 The answers, and why each one is what it is

| Situation | Answer | Observed (Docker run) |
|---|---|---|
| unknown address; wrong password; locked account; deactivated user; suspended or pending organisation; a system account; an `org_id` that is not the person's; **more than three accounts behind the address and no `org_id`**; wrong or missing authenticator code | `401 {"detail":"Authentication failed."}`, **byte-identical** | `C.12`-`C.14`, `D.24`, `G.5`, `G.6`, `L.3`, `L.8`-`L.10`, `L.16`, `L.21` |
| right password, the account has **no** authenticator | `403 second_factor_enrolment_required`, only after the password verified | `L.28` |
| the **same** password opened accounts in two or more active organisations | `409 organisation_choice_required` + `organisations: [{org_id, name}]` (only those organisations), `Cache-Control: no-store`, no cookie. The client resends the request with the chosen `org_id` and **that account's** code | `L.4`-`L.7` |
| same address, **different** passwords in two organisations | no 409: the password selects the account, and the session is for that account | `L.11`, `L.12` |
| more than 10 attempts in a minute from one source | `429` + `Retry-After` | `T.tenant`, `T.platform`: the first ten wrong logins from one source answered 401, the eleventh and later 429 with `Retry-After` |

The only differentiated answers (`403` and `409`) are produced **after the password is proved**, so they disclose nothing to anyone who does not hold it. The choice list names only organisations in which that same password was proven.

### 2.4 Timing and the bcrypt budget

Without `org_id` the service **always performs exactly three** bcrypt verifications (cost 12 by default, `BcryptHasher(rounds=12)`), spending a dummy hash on every slot that has no real, eligible account. That bounds how much work an unauthenticated caller can cause and hides how many accounts an address has. The cost of a three-account budget is that an address with **more than three accounts must send `org_id`** (it answers the generic 401 otherwise). Observed in the Docker run (`L.19`, median of three failed attempts, server time only, on a small shared sandbox host): **246 ms** with `org_id` (one bcrypt verification), **718 ms** without it for an address with two accounts and **710 ms** for an unknown address (three verifications either way), so the number of accounts behind an address is not visible in latency. The latency figures belong to that host and bcrypt cost; size the throttle and the proxy timeout for your hardware.

### 2.5 Failure counting and lock-out

| Rule | Value |
|---|---|
| failed attempts that lock an account | **5** (wrong password, or right password with a wrong, missing or replayed authenticator code) |
| lock duration | **30 minutes**, or until an Administrator calls `POST /admin/users/{id}/unlock` |
| what a locked account answers | the same generic 401, **even with the right password and a valid code** (`L.21`) |
| cross-organisation effect | none: logging into one organisation never locks the person's account in another, because a failed attempt is counted only when **no** candidate matched and only against candidates whose real hash was compared |
| source throttle | 10 attempts per 60 seconds per source address per process (login class); the token class has its own window |

### 2.6 Mandatory MFA

An account without a verified authenticator **has no session**: login is refused (`403`), a session of an account that lost its factor stops working on its next request, and every gated data-layer act re-checks it. There is no switch that turns this off. A first-factor-only login does not exist (`C.13`: right password and no code is the uniform 401). Backup codes (8, shown once, hashed) are accepted at login; they are **not** accepted for step-up.

---

## 3. Invitation and activation

Invitations are created by the **platform operator** (a hospital's first Administrator) or by a **hospital Administrator** (staff, and password resets). The service has **no mail channel**: the one-time token is returned once to the inviter, who gives it to the invitee by another route (decision D2, `TENANT_PLANE_KNOWN_LIMITATIONS.md`).

```
inviter (operator or Administrator)            tenant service / database                 invitee
  | POST invitation (email, roles[, basis, code]) |                                          |
  |---------------------------------------------->| tenant_invitation_create / platform_invite_initial_administrator
  |                                               |   one pending invitation per (org, email, purpose); email must not be a user;
  |                                               |   roles stored ON THE INVITATION ROW; token hash stored, token not
  |<----------------------------------------------| 201 {activation_token}  (once, no-store)   |
  |           ... hands the token over out of band ...  ------------------------------------->|
  |                                               |<-- POST /auth/activate/inspect {token} ----|  200 {org_name, email, purpose, roles, expires_at}
  |                                               |<-- POST /auth/activate/begin {token, password, full_name}
  |                                               |      AUTH-14 policy on the password; returns {secret, backup_codes[8], ticket}; NOTHING STORED
  |                                               |<-- POST /auth/activate/complete {token, password, ticket, totp_code}
  |                                               |      the FIRST authenticator code is verified BEFORE any write;
  |                                               |      then ONE transaction (auth_invitation_activate): create the user (their own password,
  |                                               |      factor enrolled, password_reset_required = false), assign the roles of the invitation,
  |                                               |      consume the invitation (compare-and-set: single use), audit, and for an initial
  |                                               |      administrator flip the organisation pending -> active; mint a session
  |                                               |--> 204 + Set-Cookie                         |
```

Properties checked in the run: nobody but the invitee ever knows the password (`C.3`-`C.7`); roles cannot be chosen by the invitee (`E.10`: a `roles` field is a 422) and the organisation cannot be named (`E.11`); the token is single use (`C.9`) and every kind of bad token is one byte-identical `400` (`B.4`); a revoked, rotated, expired or suspended-organisation token is the same `400` (`X.2`, `X.7`, `X.10`, `X.23`, `X.27`, `X.28`, `G.7`); a refused activation stores nothing (`C.4`, `C.5`).

**The residual stated plainly.** In `handover` mode whoever creates an invitation holds a token that activates the account. For a hospital's **first** Administrator that is the platform operator, who could activate it before the hospital's contact does. Software does not prevent it; it is detectable (the hospital sees an Administrator it did not activate; the activation is audited with the source address and user agent) and mitigated by short expiry, single use and the authorised contact on the organisation profile. See `OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md`.

### 3.1 Password policy (AUTH-14)

Applied at activation, password reset, `/auth/password` and the deprecated hand-over routes: at least 12 code points (Unicode NFKC-normalised); not one character repeated; not equal, after normalisation and ignoring trailing digits and punctuation, to the e-mail address, its local part or the organisation's name; not in the local common-and-compromised list (shipped in the image, never sent anywhere). No composition rules and no scheduled expiry. A refusal is `422 {"detail":"password_policy_refused","message":"<the rule>"}` (`C.1`, `C.2`, `C.2b`, `D.35`). The rule is **equality**, not containment: a password that merely contains the local part is not refused by this rule (`C.2` documents the observed boundary).

---

## 4. Password reset by invitation

```
Administrator                              tenant service                                 the person
  | POST /admin/users/{id}/password-reset-invitation {totp_code}   (D5 step-up)               |
  |------------------------------------------>| 201 {activation_token, purpose:"password_reset"} (once)
  |           ... token handed over out of band ...  -------------------------------------->|
  |                                            |<-- POST /auth/password-reset/complete {token, new_password}
  |                                            |      policy check; set the person's own password;
  |                                            |      END EVERY SESSION of the person; authenticator untouched; NO session opened
  |                                            |--> 204 (no-store)
  |                                            |   the person logs in with the new password and the SAME authenticator   (D.36-D.40)
  |
  | (lost or expired token)  POST /admin/invitations/{id}/resend {totp_code}   (D5 step-up, WP9: a resend needs a fresh code too; the old token dies)
```

**The step-up (D5, CONFIRMED by the founder 2026-11-29; WP9 extended it).** A request that carries the Administrator's own fresh `totp_code` first has that code checked on the authenticator connection (replay-guarded and lock-out counted, as at login); that returns a sealed ticket bound to the caller, the organisation, the **act** and the **target** (`approver_grant`, `administrator_grant`, `administrator_revoke`, `password_reset_invite`, `privileged_invitation_resend`, `contact_change`), valid for 120 seconds and **single use**, which the act spends on the request connection in the same request. The ticket never leaves the server. The data layer, not the HTTP layer, decides which acts need one. Acts that need it since WP9: **every grant of `Administrator`** (the role route, and an invitation whose `roles` include it) and **the resend of a password-reset invitation** (and of a pending invitation that proposes `Administrator`). A missing, wrong, replayed, expired or mis-bound code or ticket is always `403 {"detail":"step_up_failed"}`. Audit: a successful act writes `admin_step_up_verified` (act, target kind and id, outcome, the ticket's random reference) in the act's own transaction; a refusal writes `admin_step_up_refused` (act, target, a fixed reason word); neither ever holds a code, a ticket or a token.

The Administrator never learns the password. The deprecated `POST /admin/users/{id}/password` (D11) lets the Administrator **choose** the password; it ends the person's sessions and sets `password_reset_required`.

---

## 5. Forced password change and the legacy hand-over path

An account with `password_reset_required` (created by the deprecated `POST /admin/users`, or reset through the deprecated password route) has no authenticator at first, so its login is refused with `403 second_factor_enrolment_required` (`L.28`). The Administrator issues an **MFA enrolment code** (`POST /admin/users/{id}/mfa-enrolment-code`, 24 hours, once, hashed); the person calls `POST /auth/enrol-second-factor/begin` and `/complete` with the password, the code, optionally the `org_id` (ONB-52: since the optional-organisation change the organisation is resolved from the verified account by the same rules as the login: at most three accounts behind the address, exactly three bcrypt verifications, no client-supplied organisation trusted without the password, every failure the one generic `401`, and no differentiated answer at all because the one-time enrolment code is a second proof; when the same password opens accounts in several organisations the enrolment code of exactly one of them selects it, otherwise the person names the organisation) and, because the account is flagged, a **new password**. `/complete` without the new password is refused (`L.31`); with it the account has a factor, the flag is cleared and a session opens (`L.32`-`L.34`); the code is single use (`L.35`). While a flagged account holds any session, every route except `/auth/password` and `/auth/logout` answers `403 password_change_required`.

---

## 6. Deactivation, suspension and what "immediately" means

| Event | Effect | Observed |
|---|---|---|
| an Administrator deactivates a user | the user's sessions end in the same transaction; their next request is the generic 401; login is the generic 401 (right password and code included); reactivation does **not** revive old sessions | `D.22`-`D.27` |
| a platform operator **suspends** a hospital | every live staff and patient session of the hospital ends in the same transaction (the response counts them); login by anyone of that hospital is the generic 401, byte-identical to an unknown user's; pending invitations of the hospital cannot be inspected or activated; background workers cannot bind to it | `G.1`-`G.10` |
| **reactivation** | needs a request by one operator and approval by a **different** operator (two-person rule, D4), each with a fresh code; the hospital returns to `active` (or `pending` if it has no active Administrator); old sessions stay dead, people log in again | `G.11`-`G.17` |

The enforcement points are the login functions (account, organisation status), `mint_session`, the session lookup that binds every request (`bind_tenant_by_hash` refuses a session that was ended), and the termination done by the suspension and deactivation functions themselves. A flag set by raw SQL on the owner connection does not end sessions; every application path does.

---

## 7. Where to look in the code

| Topic | File and symbol |
|---|---|
| login routes, 401/403/409 mapping, throttle | `clinical/auth_endpoints.py` (`staff_login`, `_refuse_uniformly`, `_LOGIN_THROTTLE`) |
| login resolution | `clinical/data_access.py` `login_resolving`, `login`, `LOGIN_RESOLUTION_BUDGET = 3`, `MAX_FAILED_LOGIN_ATTEMPTS = 5`, `LOCKOUT_MINUTES = 30` |
| token routes | `clinical/auth_endpoints.py` (`inspect_activation`, `begin_activation`, `complete_activation`, `complete_password_reset`) |
| invitation routes | `clinical/onboarding_endpoints.py` |
| password policy | `clinical/password_policy.py`, `clinical/blocked_credentials.txt` |
| step-up | `DataAccess._require_step_up`, `_require_step_up_ticket`, `issue_admin_step_up` |
| SQL | `clinical/migrations/0024_platform_operators_and_onboarding.sql` (`auth_invitation_activate`, `auth_password_reset_complete`, `tenant_invitation_*`) |
