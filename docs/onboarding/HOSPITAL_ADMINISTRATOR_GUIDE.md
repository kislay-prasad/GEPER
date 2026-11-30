# Hospital administrator guide (API level)

For the person who holds the **Administrator** role at a hospital that uses a GEPER clinical service. There is **no screen yet** (the founder is building the front end separately), so this guide shows what the service does through its HTTP API, step by step, with `curl`. Everything here also applies to whatever screen is built later: a screen only makes these calls.

The route details, error codes and request fields are in `STAFF_ADMINISTRATION_API.md`; who may do what is in `ROLE_AND_PERMISSION_MATRIX.md`; the login rules are in `AUTHENTICATION_AND_ORGANISATION_RESOLUTION_FLOW.md`. **Nothing in this guide has been reviewed by a hospital, a DBA or an independent assessor**, and the behaviour described was observed on a synthetic test stack, not at a hospital.

Examples use `T=http://127.0.0.1:8000` (the tenant service; in a real deployment an https address behind your proxy) and a cookie file `jar.txt`. Never paste a password, a token or an authenticator code into a ticket, a chat or a shared document.

---

## 1. What you are responsible for

| You can | You cannot |
|---|---|
| invite people, assign and remove roles, deactivate and reactivate staff, issue password-reset and authenticator-enrolment links, read your hospital's profile and edit a few fields of it, read an activity view of administration events | read patients, orders, consents, samples or reports (the Administrator role is deliberately outside the clinical read lists); approve anything; grant yourself `Approver`; rename the hospital, change its code or status, or change its authorised contact (the platform operator does that); see another hospital's data; know anyone's password |

Some of your acts are **sensitive** and need your own current authenticator code each time (a "fresh code": the six digits your app shows now, not one you already used for logging in): granting `Approver`, **granting `Administrator` (by role assignment or by an invitation that includes it)**, revoking `Administrator`, sending a password-reset link, **sending that link again (resending it)**, and changing the hospital's phone or general e-mail address. These rules are **CONFIRMED by the founder (2026-11-29)**. Each confirmation works for that one act on that one person only, once, and for two minutes at most; the service records in your hospital's activity view (`GET /admin/activity`) that you confirmed it, or that a confirmation was refused and why (never the code). A code can be used only once; if the service says `step_up_failed`, wait for the next 30-second code.

## 2. Activate your own account (first administrator)

The platform operator registers your hospital and gives you **one activation token** (43 characters) by a route you agreed. It is valid for the period they chose (default 72 hours) and works once. Its owner is whoever holds it: do not forward it.

```bash
# 1. look at what the token is for
curl -s -X POST $T/auth/activate/inspect -H 'content-type: application/json' -d "{\"token\":\"$TOKEN\"}"
#    {"org_name":"<your hospital>","email":"<your address>","purpose":"initial_administrator","roles":["Administrator"],"expires_at":"..."}
```

If the hospital name or address is not yours, **stop** and tell the operator: do not activate.

```bash
# 2. choose your own password and get an authenticator secret
curl -s -X POST $T/auth/activate/begin -H 'content-type: application/json' \
     -d "{\"token\":\"$TOKEN\",\"password\":\"$PASSWORD\",\"full_name\":\"Your Name\"}" > begin.json
```

The password must be at least 12 characters, not a common or breached password, and not your address or your hospital's name; there are no other composition rules and no expiry. If it is refused you get `422 password_policy_refused` and a message; **nothing was stored**. The answer contains `secret` (add it to your authenticator app, as a time-based 6-digit code) and **eight backup codes** (print them, keep them apart from the password: each works once, at login only). They are shown **once**.

```bash
# 3. prove the authenticator works by sending its FIRST code; this creates your account and logs you in
curl -s -i -c jar.txt -X POST $T/auth/activate/complete -H 'content-type: application/json' \
     -d "{\"token\":\"$TOKEN\",\"password\":\"$PASSWORD\",\"full_name\":\"Your Name\",\"ticket\":\"$(jq -r .ticket begin.json)\",\"totp_code\":\"123456\"}"
#    HTTP/1.1 204 ... and a session cookie in jar.txt
```

A wrong first code leaves everything unchanged (you may start again with the same token while it is valid). When it succeeds your hospital changes from `pending` to `active`. Check yourself: `curl -s -b jar.txt $T/auth/me` shows your user and organisation ids.

**From now on, logging in** needs your address, your password **and** a current authenticator code (or one backup code). You are not asked for a hospital identifier: the service finds it. If your address also exists at another hospital **with the same password** the service answers `409 organisation_choice_required` with the hospitals' names: send the request again with the chosen `org_id`, and that account's code. Five wrong attempts lock the account for 30 minutes (another Administrator can unlock it).

```bash
curl -s -i -c jar.txt -X POST $T/auth/login -H 'content-type: application/json' \
     -d '{"email":"you@hospital.example","password":"...","totp_code":"123456"}'    # 204 + cookie
```

## 3. Add staff

```bash
# an Interpreter, a Lab technician, an Orderer or an Auditor: no code needed
curl -s -b jar.txt -X POST $T/admin/invitations -H 'content-type: application/json' \
     -d '{"email":"colleague@hospital.example","roles":["Interpreter"],"expires_in_hours":72}'
#   201 {"invitation_id":"...","purpose":"staff_member","roles":["Interpreter"],"expires_at":"...","activation_token":"<shown ONCE>"}
```

Give the `activation_token` to that person yourself, by a route you trust (in person, a call, your hospital's secure messenger). The service sends nothing. **Anyone holding the token can activate the account**, so treat it like a credential, and shorten `expires_in_hours` if you will hand it over today. The colleague then follows section 2, steps 1 to 3 with their token and chooses **their own** password: you never see it.

An **Approver** needs a written basis (who they are and why they may approve) and your fresh code; an **Administrator** invitation needs your fresh code too (`"roles":["Administrator"],"totp_code":"654321"`; one code covers an Administrator and an Approver in the same invitation). Resending a pending invitation that proposes Administrator needs a fresh code as well:

```bash
curl -s -b jar.txt -X POST $T/admin/invitations -H 'content-type: application/json' \
     -d '{"email":"reviewer@hospital.example","roles":["Approver"],"approver_basis":"Board-certified clinical geneticist, licence 123","totp_code":"654321"}'
```

The same address cannot have two pending invitations (`409 invitation_already_pending`) and cannot be invited if it already is a user (`409 user_email_in_use`). `System` can never be invited. **The roles are fixed by your invitation**: the invitee cannot add any.

### Follow up

```bash
curl -s -b jar.txt "$T/admin/invitations?status=pending"     # who has not activated yet (never shows a token)
curl -s -b jar.txt "$T/admin/staff?state=active"              # one directory: invited, active, mfa_pending, locked, deactivated
curl -s -b jar.txt -X POST $T/admin/invitations/$ID/resend -H 'content-type: application/json' -d '{"expires_in_hours":48}'   # a NEW token; the old one stops working at once
curl -s -b jar.txt -X POST $T/admin/invitations/$ID/revocation -H 'content-type: application/json' -d '{}'                     # 204; the token is dead
```

A token that is used, revoked, replaced or expired answers the same `400 invalid_or_expired_invitation` as one that never existed.

## 4. Roles

| Role | In plain words |
|---|---|
| Orderer | registers patients, records consent, places orders |
| Lab technician | receives samples, records quality control and the run |
| Interpreter | interprets results and prepares reports |
| Approver | reviews and signs off reports **prepared by someone else** |
| Auditor | reads the audit trail |
| Administrator | runs staff accounts (you) |
| Legal and Privacy | places and releases legal holds |

```bash
# add or remove a role later
curl -s -b jar.txt -X POST $T/admin/users/$USER/roles -H 'content-type: application/json' -d '{"role":"Lab technician"}'
curl -s -b jar.txt -X DELETE "$T/admin/users/$USER/roles/Lab%20technician"
# Approver: basis AND your fresh code
curl -s -b jar.txt -X POST $T/admin/users/$USER/roles -H 'content-type: application/json' -d '{"role":"Approver","basis":"...","totp_code":"123456"}'
# Administrator: your fresh code (without it: 403 step_up_failed and nothing changes)
curl -s -b jar.txt -X POST $T/admin/users/$USER/roles -H 'content-type: application/json' -d '{"role":"Administrator","totp_code":"123456"}'
```

Rules you will meet: you **cannot grant yourself Approver** (403, even with a valid code); a person who prepared a report **cannot approve it** even if they also hold Approver; you cannot touch a user of another hospital (404); and the **last active Administrator** can neither be deactivated nor lose the role (`409 last_administrator`), so appoint a second Administrator before changing your own. To appoint one: invite a person with `["Administrator"]`, or assign the role to an existing user (granting it and revoking it later both need your fresh code).

## 5. Deactivate and reactivate

```bash
curl -s -b jar.txt -X POST $T/admin/users/$USER/disabled -H 'content-type: application/json' -d '{"disabled":true}'    # 204
```

The person's open sessions end **at once**: their next request, and any login with the right password and code, gets the generic `401 Authentication failed.`. Reactivating (`{"disabled":false}`) lets them log in again; their old sessions stay dead. Staff who leave should be deactivated the same day.

## 6. Password problems, locked accounts and lost authenticators

| Situation | What you do |
|---|---|
| forgotten password | `POST /admin/users/$USER/password-reset-invitation` with `{"totp_code":"<your fresh code>"}`: you get a one-time token to hand over. If the token is lost or has expired, resend it with `POST /admin/invitations/$INVITATION/resend` and `{"totp_code":"<a new fresh code>"}` (the resend needs a fresh code too, and the old token dies). The person calls `POST /auth/password-reset/complete` with the token and a new password: all their sessions end, their authenticator is unchanged, and they log in again. You never learn the password. |
| account locked (5 wrong attempts) | `POST /admin/users/$USER/unlock` (204) |
| lost authenticator | **two different Administrators**: one calls `POST /admin/users/$USER/mfa-recovery/request`, the other `.../approve`, each sending `{"method":"in_person_id_check","reference":"<your ticket>","verified_by":"<who checked the person's identity>","totp_code":"<own fresh code>"}`; the approver receives a one-time code for the person, who then enrols a new authenticator. An Administrator cannot recover themselves, and a hospital whose **only** Administrator lost the authenticator has **no software path back** (operator-assisted recovery is not built, `TENANT_PLANE_KNOWN_LIMITATIONS.md` D6): keep a second Administrator and the backup codes. |
| an older account created by the deprecated `POST /admin/users` | it has no authenticator; `POST /admin/users/$USER/mfa-enrolment-code` gives a code the person uses with `/auth/enrol-second-factor/begin` and `/complete` (the person no longer needs to name your hospital's `org_id`: it is resolved from the verified account; it remains accepted). Prefer invitations. |

## 7. Your hospital's profile

```bash
curl -s -b jar.txt $T/admin/organisation
curl -s -b jar.txt -X PATCH $T/admin/organisation -H 'content-type: application/json' -d '{"address_line1":"1 Example Road","city":"Example City","external_reference":"your own reference"}'
curl -s -b jar.txt -X PATCH $T/admin/organisation -H 'content-type: application/json' -d '{"phone":"+00 000 0000","totp_code":"123456"}'   # phone and general e-mail need a fresh code
```

You may edit: address lines, city, region, postal code, country (two letters), phone, general e-mail, your own `external_reference`. The answer lists each change with the old and new value. The hospital's **name, code, status, authorised contact and deployment details** can only be changed by the platform operator (ask them); a request that names those fields is refused with 422. The profile holds only what your hospital supplies and **GEPER does not verify it**; it contains no accreditation or regulatory number.

## 8. What you can see about administration

`GET /admin/activity` lists invitations sent, accepted, revoked or resent, accounts created, activated, deactivated or reactivated, roles assigned or revoked, unlocks, password resets, authenticator recoveries, profile changes and any operator suspension or reactivation of your hospital: who did it (a staff id, or `platform`), when, and which object. It never shows an address, a name, a token or a secret. The **full audit trail** (everything, including clinical events) is read only by the **Auditor** role (`GET /admin/audit`): appoint an Auditor if your hospital needs one.

```bash
curl -s -b jar.txt "$T/admin/activity?limit=50"
curl -s -b jar.txt "$T/admin/activity?action=role_assigned&action=user_disabled"
```

## 9. If something looks wrong

| You see | It means |
|---|---|
| `401 Authentication failed.` on a call that worked a minute ago | your session ended (30 minutes idle, 24 hours total, you or the operator deactivated or suspended, a password reset): log in again. If login also gives 401 with the right password, the account is locked or deactivated, or your hospital is suspended: ask another Administrator or the operator. The service gives the same answer for every cause, on purpose. |
| `403 step_up_failed` | the code was wrong, already used, or not yours: wait for the next code |
| `403 password_change_required` | your account must set a new password first: `POST /auth/password` |
| `409 last_administrator` | appoint another Administrator first |
| `404 Not found.` for an id you copied | the id is not in your hospital (a typo, or another hospital's id: the answer is the same) |
| `429` | too many attempts from your network address in a minute: wait for `Retry-After` seconds |
| an Administrator you do not recognise in `GET /admin/staff` | report it to the platform operator at once; see `PLATFORM_OPERATOR_GUIDE.md` and the first-administrator residual in `TENANT_PLANE_KNOWN_LIMITATIONS.md` |
