# Platform HTTP API: organisation management and operator administration

**Hand-off contract for the founder's separate UI work.** Engineering was told to build no UI (`docs/review/ONBOARDING_DESIGN.md`, section 6); this document is the
backend surface that UI would call. It describes the **platform app** (`clinical.platform_app:app`, Compose service `clinical-platform`, container port 8001): the 25
routes of `clinical/platform_endpoints.py` plus `GET /healthz` and `GET /readyz`. The tenant (hospital) app has its own routes, documented in `docs/review/ONBOARDING_DESIGN.md`,
"WP4 tenant HTTP contract"; they are not repeated here.

**Status.** Built and tested against scratch PostgreSQL 15 and 16 with the real application object and real database roles (`clinical/tests/test_onb_platform_*.py`, 164 tests, results in the engineering record
`scratchpad/verify2/WP2.md`). **Run under Docker on ONE host (final tree: 394 PASS, 0 FAIL including the platform HTTP scenarios; PostgreSQL 16.15 bundled), not independently assessed, not approved by any hospital or DBA.** Where this document and the code disagree, the code
wins and the difference is a defect in this document.

The route list below was cross-checked against the live router (`clinical.platform_endpoints.router.routes`: 25 routes) and `app.openapi()` (23 paths) when this was written. A developer can regenerate the machine-readable contract without a database:

```sh
python -c "import json; from clinical.platform_app import app; print(json.dumps(app.openapi(), indent=2))" > platform-openapi.json
```

(`/docs`, `/redoc` and `/openapi.json` are served only when `CLINICAL_ENABLE_DOCS` is `1`/`true`/`yes`; the shipped Compose file does not pass that variable to the platform service.)

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Base URL | `https://platform.example.test` below is a **placeholder**. The service speaks plain HTTP on 8001 and must sit behind a TLS proxy on its own host name. |
| Format | JSON request and response bodies, `Content-Type: application/json`. Every request body **forbids unknown fields** (`extra="forbid"`): a field not named here, including any `operator_id`, `actor`, `created_by`, `org_id`, `status`, is `422`. A NUL byte in any string is `422`. A body nested thousands of levels deep is `422 {"detail":"invalid_request"}`. |
| Authentication | One cookie, **`__Host-platform_session`** (`Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`, no `Domain`, no `Max-Age`). Set by login and by `activate/complete`; cleared by logout. **Only the cookie is read**: no `Authorization` header, no query parameter. A tenant token or cookie is not accepted. |
| Session limits | Absolute 8 hours, idle 15 minutes, both enforced by the database; every authenticated request refreshes the idle clock. |
| Auth classes | `none` (unauthenticated, throttled), `Op` (any active operator session), `Op-admin` (`role = operator_admin`; checked in the application for reads and by the database for every write). |
| Step-up (`S`) | The body carries `totp_code`: a **current** authenticator code (6 digits) not used before (single use per 30-second step, one code of window each side). A backup code is **not** accepted at a step-up. A wrong code is `403 step_up_failed` and counts toward the lock-out (5 failures, 30 minutes); a matching but already used code is `403 step_up_failed` without counting; a locked account is `403 step_up_failed`. |
| Origin / CSRF | For every request that is not GET/HEAD/OPTIONS: a `Sec-Fetch-Site` header other than `same-origin` or `none` is `403 forbidden_origin`; an `Origin` header must name the same host as the request's `Host` header (scheme `http` or `https`), or equal an entry of `CLINICAL_PLATFORM_ALLOWED_ORIGINS` (a comma-separated list of exact origins; it can only **add** an origin). A client that sends neither header (curl, a server) passes. A proxy that rewrites `Host` breaks the same-host test: add the browser's origin to the allow-list. The app adds **no CORS headers** (it has no middleware): the cookie is host-only and `SameSite=Strict`, so a console must be served from, or proxied onto, the API's own host name. |
| Caching | **Every response of every `/platform/*` route carries `Cache-Control: no-store`**, errors included (a router dependency for the success path, and exception handlers in `clinical/platform_app.py` for the 4xx answers FastAPI builds itself); `/healthz` and `/readyz` carry no cache header. Observed over HTTP in the Docker run (check `Z.6`). The proxy should still add the full header set of `docs/DEPLOYMENT_SECURITY_HEADERS.md`. (An earlier revision of this document said the platform app set none: that was true of the code before `_no_store` was added.) |
| Logging | Never log a request or response body of the routes marked **ONCE** below. Never put a token or code in a URL. |
| Rate limits | Per source address, **per process**: 10 requests per 60 seconds across `auth/login`, `auth/activate/begin` and `auth/activate/complete` together (`CLINICAL_PLATFORM_LOGIN_MAX_ATTEMPTS_PER_WINDOW`, `..._WINDOW_SECONDS`); over the limit is `429` with `Retry-After`. The database also limits session minting (20 live sessions per operator, 120 mints per minute overall: `429 too_many_requests`, `Retry-After: 60`). |
| Connections | At most `CLINICAL_PLATFORM_MAX_CONNECTIONS` (default 16) concurrent database connections per process; a request that cannot get one within 2 seconds is `503 {"detail":"The service is busy. Try again shortly."}` with `Retry-After: 1`. |
| Dates | ISO-8601 with offset. `expected_updated_at` must be sent back exactly as read. |
| Identifiers | UUIDs. A malformed UUID in a path is FastAPI's `422`. |

### 1.1 Errors

| Status | Body | When |
|---|---|---|
| `401` | `{"detail":"Authentication failed."}` | **the one refusal**: missing, malformed, unknown, expired, idle, ended, other-plane or disabled-operator credential; a transaction that could not be bound; for an unauthenticated caller also a missing platform DSN or an unreachable database (no status oracle: `/readyz` reports it). Login, activation and `me` use the same body. |
| `403` | `{"detail": "<code>"}` | `forbidden` (not an operator_admin, or acting on oneself), `step_up_failed`, `two_person_rule`, `reactivation_needs_request`, `invalid_current_password`, `second_factor_enrolment_required`, `forbidden_origin` |
| `404` | `{"detail":"not_found"}` | no such organisation, operator or invitation (an invitation that belongs to another organisation is also `404`) |
| `409` | `{"detail": "<code>"}` | duplicate or wrong state (table in 1.2) |
| `422` | `{"detail": "<code>"}` or FastAPI's validation list | invalid input; a database-validated refusal carries a code, a malformed request carries `{"detail":[{"loc","msg","type"}]}` |
| `429` | `{"detail":"Too many attempts. Try again shortly."}` (throttle) or `{"detail":"too_many_requests"}` | rate limit; `Retry-After` header |
| `503` | `{"detail":"service_unavailable"}` or the busy body above | the TOTP key is unusable, an unexpected database failure, or no free connection |
| `500` | `{"detail":"Internal Server Error"}` | an unexpected exception; nothing of it reaches the client |

**No database message is ever returned.** The code reads the SQLSTATE and a fixed reason token from the database and then drops the message.

### 1.2 SQLSTATE to HTTP mapping (what the code does)

`clinical/platform_access.py` `translate_database_error`. This differs in two places from the suggestion in design 7.7 (23514 is a generic 422 `invalid_request`; a `42501` is a 401 only when the binding failed):

| SQLSTATE | HTTP | `detail` |
|---|---|---|
| `28000` | 401 | generic |
| `42501`, message starts `this transaction is not bound`, `the bound platform operator is not active` or `this transaction is already bound` | 401 | generic |
| `42501`, anything else (not an operator_admin, two-person rule, reactivation needs a request, bootstrap closed) | 403 | the reason token if it is one of the vocabulary below, else `forbidden` |
| `22023` | 422 | reason token (`invalid_email`, `invalid_name`, `invalid_role`, `invalid_reason`, `invalid_expiry`, `invalid_identity_verification`, `field_not_editable`, `field_patch_invalid`, ...), else `invalid_request` |
| `23514` | 422 | `invalid_request` (a CHECK failed: `org_code` format, length, country) |
| `23505` | 409 | by constraint: `organisation_name_in_use`, `organisation_code_in_use`, `operator_email_in_use`, `invitation_already_pending`, `user_email_in_use`; else the reason token or `conflict` |
| `P0002` | 404 | `not_found` |
| `55000` | 409 | reason token (`organisation_suspended`, `organisation_not_active`, `organisation_not_suspended`, `organisation_has_administrator`, `organisation_status_unchanged`, `invitation_not_open`, `operator_not_awaiting_approval`, `operator_not_awaiting_activation`, `operator_not_active`, `operator_already_disabled`, `operator_not_disabled`, `no_open_recovery_request`, `user_not_resettable`), else `conflict` |
| `40001` | 409 | `stale_organisation` |
| `54000` | 429 | `too_many_requests` (`Retry-After: 60`) |
| anything else | 503 | `service_unavailable` |

### 1.3 One-time secrets (shown ONCE)

| Field | Route | Form | Stored as |
|---|---|---|---|
| `activation_token` | `POST .../initial-administrator-invitations`, `.../resend` | 43 URL-safe characters (256 bits): `session_tokens.encode_token` of 32 random bytes | SHA-256 of those 32 bytes (`staff_invitations.token_hash`); the platform role has no privilege on that column |
| `activation_code` | `POST /platform/operators/{id}/activation-code`, `.../mfa-recovery/approval` | `secrets.token_urlsafe(24)` (32 characters), valid 24 hours | bcrypt hash |
| `secret`, `provisioning_uri`, `backup_codes` (8, 10 hex characters each), `ticket` | `POST /platform/auth/activate/begin` | TOTP secret (base32), `otpauth://` URI, backup codes, a sealed ticket (15 minutes) | nothing is stored at `begin`; `complete` stores the password hash, the encrypted secret and the hashed backup codes |

None of them is in any log line, audit row, later response or readable database column. **Responses with these fields must not be cached or logged by the console or the proxy.**

---

## 2. Routes

`*` = required. `S` = step-up (`totp_code*`). "Op" = any operator. Status codes list the success first, then the refusals specific to the route; every authenticated route can also return the generic `401`, and
every non-GET route can return `403 forbidden_origin` and `422`.

### 2.1 Health

| Method path | Auth | Success | Failures |
|---|---|---|---|
| `GET /healthz` | none | `200 {"status":"alive"}` (liveness; touches nothing) | |
| `GET /readyz` | none | `200 {"status":"ready","database":"ok","schema":"ok"}` | `503 {"status":"not_ready","reason":"<check>","detail":"<text>"}`; checks in order: `trusted_proxies_invalid`, `totp_key_custody_misconfigured`, `dsn_not_configured`, then `database_unreachable`, `schema_state_unreadable` or the schema reason. With `CLINICAL_READYZ_MINIMAL=1` the 503 body is `{"status":"not_ready"}` only. The answer is cached 5 seconds per process (`CLINICAL_READYZ_CACHE_SECONDS`). Needs only the platform DSN. |

### 2.2 Authentication

| Method path | Auth | Request | Success | Failures |
|---|---|---|---|---|
| `POST /platform/auth/login` | none, throttled | `email*` (3-320), `password*` (1-1024), `totp_code*` (1-32: an authenticator code **or an unused backup code**) | `204`, empty body, `Set-Cookie: __Host-platform_session=...` | `401` (every failure); `403 second_factor_enrolment_required` (password right, factor cleared by a recovery); `429` |
| `POST /platform/auth/activate/begin` | none, throttled | `email*`, `activation_code*` (1-256), `password*` | `200 {secret, provisioning_uri, backup_codes[8], ticket}` **ONCE**; nothing stored | `401`; `422 password_policy_refused`; `429` |
| `POST /platform/auth/activate/complete` | none, throttled | `email*`, `activation_code*`, `password*`, `ticket*` (1-4096), `totp_code*` (the FIRST code of the new authenticator) | `204` + cookie; password hash, encrypted secret and hashed backup codes stored, the code consumed | `401` (any reason: wrong code, bad or expired ticket, wrong first code); `422 password_policy_refused`; `429` |
| `POST /platform/auth/logout` | Op | none | `204`, cookie cleared | `401` |
| `GET /platform/auth/me` | Op | | `200 {operator_id, email, display_name, role}` | `401` |
| `POST /platform/auth/password` | Op | `current_password*`, `new_password*` | `200 {"sessions_terminated": n}` (the OTHER sessions end) | `403 invalid_current_password` (counted toward the lock-out); `422 password_policy_refused` / `password_unchanged` |

Password policy (AUTH-14): at least 12 characters, not a common or compromised password, not based on the e-mail address; a `password_policy_refused` response in this app carries only the code.
Activation (`begin`/`complete`) works for an operator who is `pending_activation` and approved (or a bootstrap operator), or who is `active` with no authenticator (after a recovery).

```sh
# login (the cookie is stored in $JAR; curl sends the Secure cookie only over https)
curl -sS -i -c "$JAR" -X POST https://platform.example.test/platform/auth/login \
  -H 'Content-Type: application/json' -d @- <<'JSON'
{"email": "operator@example.org", "password": "<password>", "totp_code": "<totp>"}
JSON
# HTTP/1.1 204 ... set-cookie: __Host-platform_session=<token>; Path=/; Secure; HttpOnly; SameSite=strict
```

### 2.3 Operators (Op-admin)

| Method path | Auth | Request | Success | Failures |
|---|---|---|---|---|
| `GET /platform/operators` | Op-admin | | `200 [{operator_id, email, display_name, role, status, created_at, bootstrap_origin, created_by, approved_by, approved_at, disabled_at, disabled_reason, second_factor_enrolled, locked_until, activation_code_open}]`; never a credential field | `403 forbidden` |
| `POST /platform/operators` | Op-admin, S | `email*` (3-320), `display_name*` (1-200), `role*` (`operator`/`operator_admin`), `totp_code*` | `201 {"operator_id", "status":"pending_activation"}`; **no code is issued** | `403 forbidden` / `step_up_failed`; `409 operator_email_in_use`; `422 invalid_email` |
| `POST /platform/operators/{operator_id}/approval` | Op-admin, S, a **different** operator_admin than the proposer | `totp_code*` | `204` | `403 two_person_rule`; `404`; `409 operator_not_awaiting_approval` |
| `POST /platform/operators/{operator_id}/activation-code` | Op-admin, S | `totp_code*` | `201 {operator_id, expires_at, activation_code}` **ONCE**, valid 24 hours | `404`; `403 two_person_rule` (the caller PROPOSED this operator, ONB-55: the approver or another operator_admin issues it); `409 operator_not_awaiting_activation` (not approved, already active) |
| `POST /platform/operators/{operator_id}/disabled` | Op-admin, S | `disabled*` (bool), `reason*` (1-500), `totp_code*` | `200 {"sessions_terminated": n}` (disabling ends the operator's sessions) | `403` (oneself); `404`; `409 operator_already_disabled` / `operator_not_disabled` |
| `POST /platform/operators/{operator_id}/mfa-recovery/request` | Op-admin, S | `method*` (`in_person_id_check`, `video_id_check`, `hospital_hr_confirmation`), `reference*` (1-200), `verified_by*` (1-120), `totp_code*` | `204` (custodian 1; open for 24 hours) | `403` (own factor); `404`; `409 operator_not_active`; `422` |
| `POST /platform/operators/{operator_id}/mfa-recovery/approval` | Op-admin, S, a **different** operator_admin than the requester and the operator | same four fields | `201 {operator_id, expires_at, activation_code}` **ONCE**; the operator's factor, backup codes and sessions are gone | `403 two_person_rule`; `404`; `409 no_open_recovery_request`; `422` |

### 2.4 Organisations (Op)

`OrganisationOut` = `{org_id, name, org_code, status ("pending"|"active"|"suspended"), created_at, updated_at, registration_channel, address_line1, address_line2, city, region, postal_code, country, phone, general_email, external_reference,
authorised_contact{name,email,phone}, deployment{label,notes}, status_changed_at, status_reason, reactivation_requested_at, reactivation_reason, created_by_operator_email, initial_administrator_invitation{status, expires_at}|null}`.
`registration_channel` is `platform_operator` for a hospital registered here and `legacy` for any other (including one created by the break-glass CLI). `initial_administrator_invitation.status` is the latest invitation's status, with `expired` shown for a pending one past its expiry. `updated_at` is what `PATCH` echoes back as `expected_updated_at`.

Profile field limits: `address_line1`/`address_line2`/`external_reference` 200, `city`/`region` 100, `postal_code` 20, `country` exactly two upper-case letters (`^[A-Z]{2}$`), `phone` 40, `general_email` 320, `authorised_contact.name` 200 / `.email` 320 / `.phone` 40, `deployment.label` 100 / `.notes` 2000.

| Method path | Auth | Request | Success | Failures |
|---|---|---|---|---|
| `POST /platform/organisations` | Op | `name*` (2-200), `org_code` (optional, `^[a-z0-9]+(-[a-z0-9]+)*$`, 3-64, **immutable**; generated when absent), profile fields above, `authorised_contact{}`, `deployment{}` | `201 OrganisationOut`, `status:"pending"` | `409 organisation_name_in_use` / `organisation_code_in_use`; `422` |
| `GET /platform/organisations` | Op | query `q` (name or code substring, at most 100; wildcards are literal), `status` (`pending`/`active`/`suspended`), `limit` (1-200, default 50), `offset` (0-1,000,000) | `200 {items:[OrganisationOut], limit, offset}`, newest first; **no staff, no patients** | `422` |
| `GET /platform/organisations/{org_id}` | Op | | `200 OrganisationOut` | `404` |
| `PATCH /platform/organisations/{org_id}` | Op | any of `name`, the profile fields, `authorised_contact{}` and `deployment{}` (only the keys present change; an explicit `null` clears one), **`expected_updated_at*`** | `200 OrganisationOut`; a patch that changes nothing writes nothing (and `updated_at` does not move) | `404`; `409 stale_organisation` / `organisation_name_in_use`; `422` (`org_code`, `status`, `org_id`, ... are not accepted) |
| `POST /platform/organisations/{org_id}/suspension` | Op, S | `reason*` (1-500), `totp_code*` | `200 {"sessions_terminated": n}`: every live staff and patient session of the hospital ends in the same transaction | `403 step_up_failed`; `404`; `409 organisation_status_unchanged` |
| `POST /platform/organisations/{org_id}/reactivation-requests` | Op, S | `reason*`, `totp_code*` | `204` (D4 step 1) | `404`; `409 organisation_not_suspended` |
| `POST /platform/organisations/{org_id}/reactivation` | Op, S, a **different** operator than the requester, within 72 hours of the request | `reason*`, `totp_code*` | `200 OrganisationOut`: `active` if the hospital has an active Administrator, else `pending` | `403 reactivation_needs_request` / `two_person_rule` / `step_up_failed`; `404`; `409 organisation_not_suspended` |

```sh
# register a hospital
curl -sS -b "$JAR" -X POST https://platform.example.test/platform/organisations \
  -H 'Content-Type: application/json' -d @- <<'JSON'
{"name": "St Example Hospital", "org_code": "st-example", "country": "GB",
 "authorised_contact": {"name": "A. Contact", "email": "contact@example.org"}}
JSON
```

```json
{"org_id": "00000000-0000-0000-0000-000000000001", "name": "St Example Hospital", "org_code": "st-example", "status": "pending",
 "created_at": "2026-01-01T09:00:00Z", "updated_at": "2026-01-01T09:00:00Z", "registration_channel": "platform_operator",
 "country": "GB", "authorised_contact": {"name": "A. Contact", "email": "contact@example.org", "phone": null},
 "deployment": {"label": null, "notes": null}, "initial_administrator_invitation": null}
```

(abbreviated: absent fields are `null`; the values are illustrative.)

```sh
# edit with optimistic concurrency, then suspend (a fresh code is needed for the suspension)
curl -sS -b "$JAR" -X PATCH https://platform.example.test/platform/organisations/$ORG_ID \
  -H 'Content-Type: application/json' -d '{"city": "Exampleton", "expected_updated_at": "2026-01-01T09:00:00Z"}'
curl -sS -b "$JAR" -X POST https://platform.example.test/platform/organisations/$ORG_ID/suspension \
  -H 'Content-Type: application/json' -d '{"reason": "ticket 123: contract suspended", "totp_code": "<totp>"}'
# {"sessions_terminated": 4}
```

### 2.5 Initial-administrator invitations (Op)

Only invitations with purpose `initial_administrator` are reachable here. Hospital-side invitations (staff members, password resets) are managed by that hospital's Administrator through the tenant app.

`InvitationOut` = `{invitation_id, org_id, email, purpose, proposed_roles[], status, state, created_at, expires_at, last_sent_at, resend_count, accepted_at, revoked_at, created_by_operator_email}`; `state` is `status`, or `expired` for a pending one past `expires_at`. **Never a token or hash.**

| Method path | Auth | Request | Success | Failures |
|---|---|---|---|---|
| `POST /platform/organisations/{org_id}/initial-administrator-invitations` | Op, S | `email*` (3-320), `expires_in_hours` (1-336, default 72), `totp_code*` | `201 {invitation_id, expires_at, activation_token}` **ONCE** | `403 step_up_failed`; `404`; `409 invitation_already_pending` / `user_email_in_use` / `organisation_has_administrator` / `organisation_suspended`; `422 invalid_email` / `invalid_expiry` |
| `GET /platform/organisations/{org_id}/initial-administrator-invitations` | Op | | `200 [InvitationOut]` (newest first) | `404` |
| `POST .../initial-administrator-invitations/{invitation_id}/revocation` | Op | none | `204` | `404`; `409 invitation_not_open` (accepted, revoked or expired) |
| `POST .../initial-administrator-invitations/{invitation_id}/resend` | Op, S | `expires_in_hours`, `totp_code*` | `200 {invitation_id, expires_at, activation_token}` **ONCE**; the old token dies at once | `403 step_up_failed`; `404`; `409 invitation_not_open` / `organisation_suspended`; `422 invalid_expiry` |

```sh
curl -sS -b "$JAR" -X POST https://platform.example.test/platform/organisations/$ORG_ID/initial-administrator-invitations \
  -H 'Content-Type: application/json' -d '{"email": "first.admin@example.org", "expires_in_hours": 72, "totp_code": "<totp>"}'
```

```json
{"invitation_id": "00000000-0000-0000-0000-000000000002", "expires_at": "2026-01-04T09:00:00Z", "activation_token": "<43 URL-safe characters, shown once>"}
```

The invitee presents `activation_token` to the **tenant** app (`POST /auth/activate/inspect`, `/begin`, `/complete`, field `token`). In any link a console builds, keep the token in the URL **fragment**.
The database hashes **the 32 raw bytes** the text encodes, not the text, so a client must not re-encode or truncate it.

### 2.6 Audit (Op)

| Method path | Auth | Request | Success |
|---|---|---|---|
| `GET /platform/audit` | Op | query `action` (`^[a-z_]{1,100}$`), `org_id`, `before_log_id` (>= 1), `limit` (1-500, default 100) | `200 {items:[{log_id, org_id, user_id, timestamp, actor_role, action, resource_type, resource_id, outcome, details, ip_address, operator_email}], next_before_log_id}`, newest first; `next_before_log_id` is set only when the page is full: pass it back as `before_log_id` |

Only operator-origin rows (`actor_role` `PlatformOperator` or `PlatformBootstrap`) are returned, by a database row policy that also requires an operator-bound transaction. A bad `action` is `422 invalid_request`.

---

## 3. Notes for the console builder

* **Step-up UX.** A fresh code per sensitive act; the login consumes one, so the console must ask for a **new** code after login and again for each act (do not resubmit a rejected code: a wrong code counts toward a 30-minute lock-out).
* **`401` is one thing.** Treat any 401 as "log in again"; there is no way to tell expired from forbidden-plane from disabled (by design). `403 second_factor_enrolment_required` is the one exception, and only at login.
* **Optimistic concurrency.** Keep the `updated_at` of the record you edit; a `409 stale_organisation` means re-read.
* **Show tokens once.** Display `activation_token` / `activation_code` with a copy button and the instruction to hand it over out of band; never persist it client-side, never include it in a URL path or query, never send it to analytics or error reporting.
* **Do not assume a delivery channel.** There is no e-mail, SMS or push in the backend; handover is manual (decision D2, CONFIRMED by the founder 2026-11-29).
* **Hospital data is not here.** The console cannot list staff or patients of a hospital through this API and must not ask for such a route; staff administration is the hospital Administrator's, on the tenant app.
* **Same host.** The cookie is host-only with `Path=/`; call the API at the host name that issued it. Behind a proxy, forward `Host` unchanged or list the console's origin in `CLINICAL_PLATFORM_ALLOWED_ORIGINS`.
