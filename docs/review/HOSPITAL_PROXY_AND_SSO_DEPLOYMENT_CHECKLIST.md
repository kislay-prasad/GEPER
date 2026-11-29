# Hospital reverse proxy and SSO: deployment checklist

**Status.** Prepared by GEPER Engineering. **No hospital reverse proxy, identity provider or network has been seen, configured or tested.** Part 1 was
exercised against an engineering stand-in (a real nginx 1.27 container and the real clinical image on a scratch database in a sandbox); that is **not**
the hospital's proxy and is **not** hospital verification. Every box below is for the hospital's network/security team to tick on their own
infrastructure. This document is not an approval, and nothing in it has been signed.

| Part | Owner | Written by | State |
|---|---|---|---|
| 1. Reverse proxy and trusted-proxy configuration (VF-07, I-04) | hospital network / security | worker W3 | prepared; engineering stand-in verified; **hospital verification PENDING** |
| 2. SSO / identity provider | hospital identity team | worker W6 | **section reserved below, written by W6** |

---

# PART 1. Reverse proxy, trusted proxies and response headers

Specification: `docs/DEPLOYMENT_SECURITY_HEADERS.md` (headers, the two trust lists, how `X-Forwarded-For` is read). Configuration reference:
`.env.clinical.example`, `docker-compose.clinical.yml`. Founder decisions: AUTH-02 (trust only explicitly configured proxies), AUTH-11 (headers at the
proxy, no application middleware).

## 1.1 What the application does and does not do

* It trusts `X-Forwarded-For` **only** when the socket peer is inside `CLINICAL_TRUSTED_PROXIES` (explicit addresses/CIDRs), reading the rightmost hop that is
  not itself a trusted proxy. Unset = nothing trusted. The result is the login-throttle key, `audit_log.ip_address` and `sessions`/`patient_sessions.ip_address`.
* uvicorn has its own list (`CLINICAL_FORWARDED_ALLOW_IPS` -> `FORWARDED_ALLOW_IPS`, default `127.0.0.1`). Set both to the proxy and only the proxy.
* **An invalid value refuses to start the service** (`TrustedProxiesConfigError: Refusing to start: ...`) and **fails `/readyz`** (`trusted_proxies_invalid`).
  Refused: a malformed address/CIDR, `*`, any `/0` network (`0.0.0.0/0`, `::/0`), `0.0.0.0`, `::`. **No override exists.**
* It sets **no** security header and no CORS policy; it does not check the `Host` header; it does not terminate TLS.
* The processing API (`docker-compose.processing.yml`) uses neither setting: it authenticates with an organisation-bound API key and records no client address.

## 1.2 Checklist for the hospital (tick on the real proxy)

| # | Item | Evidence to attach | Done / by / date |
|---|---|---|---|
| P1 | TLS terminates at the proxy; plain HTTP redirects to HTTPS; protocol and cipher policy per hospital standard | scan/config excerpt | |
| P2 | The four headers are added with `always` to **every** response, error responses and proxy-generated errors included: `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Strict-Transport-Security: max-age=31536000; includeSubDomains`, `X-Frame-Options: DENY` (optionally `Content-Security-Policy: frame-ancestors 'none'`) | the `curl -D -` outputs of section 1.4 | |
| P3 | HSTS `includeSubDomains` is acceptable for the **whole domain** the service sits under (it applies to every sub-domain); preload is not requested | domain owner's decision | |
| P4 | The proxy **appends** (`$proxy_add_x_forwarded_for`) or **overwrites** (`$remote_addr`) `X-Forwarded-For`; it never forwards a client-supplied value unchanged; it sends a single header line | proxy config | |
| P5 | `CLINICAL_TRUSTED_PROXIES` is the proxy's **explicit address or subnet** (e.g. `172.30.0.5` or `172.30.0.0/29`), never `*`, never a /0; `CLINICAL_FORWARDED_ALLOW_IPS` names the same | `.env.clinical` (redacted), `/readyz` answering `ready` | |
| P6 | The clinical API is **reachable only through the proxy**: the published port is bound to loopback or the proxy's network, and host/network firewall rules block every other path. Trust is by address: anything that can connect from the proxy's address can name any client | firewall rule set; a connection test from another host that fails | |
| P7 | The proxy restricts the accepted `Host` header | proxy config | |
| P8 | Request size/time limits are set (nginx default `client_max_body_size 1m` answers 413 for larger bodies; raise only where a route needs it) | proxy config | |
| P9 | Access logs at the proxy **do not record request bodies**, cookies or `Authorization`; log retention follows the hospital's PHI logging policy (URLs can contain identifiers) | log format | |
| P10 | The proxy health check uses `GET /readyz` (readiness, touches the database) or `GET /healthz` (liveness); both answer **GET only** (HEAD returns 405) | monitor config | |
| P11 | The login throttle is per process and resets on restart (see the `_InProcessLoginThrottle` docstring); the hospital applies its own rate limiting at the proxy if it needs more | decision recorded | |
| P12 | The processing API (`GEPER_API_PORT`, default `127.0.0.1:8100`) is not published to clients except through a proxy that applies the same headers and TLS | proxy config | |

## 1.3 Recommended nginx stanza (unchanged from `docs/DEPLOYMENT_SECURITY_HEADERS.md`)

```nginx
server {
    listen 443 ssl;
    # ... certificates ...
    add_header Cache-Control            "no-store"                                  always;
    add_header X-Content-Type-Options   "nosniff"                                   always;
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains"      always;
    add_header X-Frame-Options          "DENY"                                      always;
    location / {
        proxy_pass         http://clinical-service:8000;
        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;   # or: $remote_addr (overwrite)
    }
}
```
Caveat of nginx itself: `add_header` directives in a `location` block **replace** the ones inherited from `server`; if a `location` adds any header of its
own, repeat the four there. This is a property of nginx, not of GEPER.

## 1.4 How to verify on the hospital proxy

```bash
H='^(cache-control|x-content-type-options|strict-transport-security|x-frame-options):'
curl -s -D - -o /dev/null https://<service>/healthz                    | grep -iE "$H"   # 200
curl -s -D - -o /dev/null https://<service>/no/such/route              | grep -iE "$H"   # 404
curl -s -D - -o /dev/null -X POST -H 'Content-Type: application/json' -d '{}' https://<service>/auth/login | grep -iE "$H"   # 422
curl -s -D - -o /dev/null -X POST -H 'Content-Type: application/json' -d '{"email":"x@example.invalid","org_id":"00000000-0000-0000-0000-000000000000","password":"x"}' https://<service>/auth/login | grep -iE "$H"   # 401
```
Each must print **four** lines. Then, with a real test account: `POST /auth/enrol-second-factor/begin` and `/complete` (the response carries the TOTP secret and backup
codes), `GET /auth/me`, `GET /clinic/patients`, `GET /clinic/orders`, and with a patient session the `/portal/*` routes. Then the address check: make two failed
logins from one client with `-H 'X-Forwarded-For: 6.6.6.6'` and confirm the `audit_log.ip_address` of those rows is the client's real address, **not** 6.6.6.6
(read-only query by the DBA), and that a second client has its own throttle bucket.

## 1.5 What GEPER Engineering verified (stand-in, 2026-11-29) and what it did not

Real `nginx:1.27-alpine` (the recipe above, TLS with a self-signed certificate, loopback) in front of the real `clinical/Dockerfile.slim` image started through
`docker-compose.clinical.yml` against a scratch PostgreSQL 16 database, `CLINICAL_TRUSTED_PROXIES=127.0.0.1`. The raw outputs are in the engineering results file (`verify2/W3.md`); the tests that pin the behaviour are `clinical/tests/test_vf07_trusted_proxies.py`.

| Check | Result |
|---|---|
| All **93 operations** of the application, unauthenticated, through nginx | all 93 carry the four headers (87 x 401, 4 x 422, 2 x 200) |
| 404, 405, 422 (malformed JSON and wrong shape), 401 (wrong password), 200 `/healthz` and `/readyz`, `HEAD`, `OPTIONS` | four headers on every one |
| nginx-generated errors: 413 (2 MiB body) and 400 (70 kB header) | four headers on both (`always`) |
| **Secret-bearing:** `POST /auth/enrol-second-factor/begin` 200 (secret, provisioning URI, backup codes, ticket), `/complete` 204 with the session cookie | four headers |
| **PHI-bearing:** `GET /auth/me`, `/clinic/patients`, `/clinic/orders` with a real MFA-enrolled staff session (200); `/auth/logout` 204; `/portal/me` 401 | four headers |
| Forged `X-Forwarded-For: 6.6.6.6` through nginx from client 127.0.0.2 | recorded address **127.0.0.2** in `audit_log` (failed login, enrolment begun, enrolled, session minted) and `sessions` |
| Forged `6.6.6.6, 7.7.7.7` through nginx from client 127.0.0.4 | recorded **127.0.0.4** |
| Forged header sent **directly** to the API from an untrusted peer (127.0.0.3) | recorded **127.0.0.3** |
| Forged header sent directly from the **trusted proxy's own address** (127.0.0.1) | recorded **6.6.6.6**: believed, by design; this is why P6 (reachable only through the proxy) is a requirement |
| `CLINICAL_TRUSTED_PROXIES` = `0.0.0.0/0`, `10.0.0.0/33`, `*` in the real container | the process exits with `TrustedProxiesConfigError: Refusing to start ...`; the container restarts in a loop; the service never listens |

**Not verified (and not claimed):** the hospital's proxy product and configuration; a real chain of two proxies; the `/portal/*` routes with a patient
session (only their unauthenticated answers were checked); IPv6 end to end through a proxy (covered by unit tests only); HSTS behaviour in a browser; any
load balancer in front of the proxy. The processing API's proxy exposure was not exercised. **Hospital verification is PENDING hospital action.**

---

# PART 2. SSO / identity provider

> **Part 2 written by worker W6 (B12, 2026-11-29). REQUIREMENTS ONLY: GEPER has NO single sign-on, no OIDC and no SAML code, and this section implements nothing.** Nothing here
> has been seen, configured or tested with a hospital identity provider. It is not an approval and not a design that anyone has accepted: it is the list of what an integration would
> have to satisfy, and of the decisions the founder and the hospital must take first. Part 1 above is W3's and is unchanged.

## 2.1 What GEPER does today (verified in the code, not assumed)

* **Staff authenticate locally:** an account is (organisation id, email) with a bcrypt password hash, the AUTH-14 password policy (minimum 12 characters, passphrases, common/compromised passwords refused, no arbitrary expiry, a forced
  reset gate), **and a mandatory TOTP second factor** (AUTH-15; enrolment before first normal access). Login is `POST /auth/login` (`clinical/auth_endpoints.py`) and runs as the database role `clinical_auth`.
* **A session is a 256-bit random token** whose SHA-256 is the only thing stored (`mint_session`, migration 0022); the browser holds it in an HttpOnly, Secure, SameSite=Strict cookie. Each request binds the tenant
  **inside the database, per transaction**, from that token's hash; the organisation, the user and the roles come from **database rows**, never from anything the client or an upstream proxy says.
* **Roles are database rows** (`role_assignments`: Orderer, Lab technician, Interpreter, Approver, Administrator, Auditor, Legal and Privacy), each with a recorded basis and assigner; the two-person rule on approval and the
  D-09 two-custodian MFA recovery are enforced in the data layer.
* **Offboarding today** is `users.disabled`, `revoke_role` and session revocation by an Administrator (`clinical_web`-callable, bound functions); patients authenticate separately (`/portal/*`, `patient_logins`, `patient_sessions`).
* **Audit:** every login, refusal, enrolment, recovery and session mint writes an `audit_log` row with the client address from the trusted-proxy rules of Part 1.

## 2.2 What the code does NOT have (stated plainly)

| Missing | Consequence |
|---|---|
| any OIDC or SAML client, metadata, redirect/callback route, state/nonce/PKCE handling, ID-token or assertion validation, JWKS/certificate rotation | there is nothing to point an identity provider at |
| any mapping from an external subject to a GEPER user (`users` has no external-identity column or table) | an IdP identity cannot be linked to an account, let alone to an organisation |
| any group-to-role mapping, just-in-time provisioning, SCIM or deprovisioning feed | roles and joiners/leavers stay manual (Administrator) |
| any IdP-initiated logout, back-channel logout, session re-validation against the IdP, or a maximum session age tied to an IdP session | a person disabled at the hospital keeps a live GEPER session until it expires or an Administrator revokes it |
| a way to **accept an IdP's authentication as the second factor** | if the IdP did the MFA, GEPER would still demand TOTP; the code cannot express "MFA satisfied upstream" |
| a break-glass path that does not depend on the IdP being up | local login is the only path and it still works; there is no second one to design around |
| a tested reverse-proxy-authentication mode (oauth2-proxy and similar) | the application trusts no upstream identity header and must not start doing so (see 2.5 R1) |

## 2.3 The decision the founder must take first (none has been taken)

| # | Decision | Options | Consequences to weigh |
|---|---|---|---|
| S-1 | **Does the hospital require SSO at all for staff, and for which roles?** | (a) no: local password + TOTP stays for everyone; (b) SSO for all staff; (c) SSO for most, local for a few named administrators and for break-glass | (a) costs nothing and keeps D-09 as it is; (b) and (c) are an engineering project of its own (new tables, routes, audit, a security review), not a configuration |
| S-2 | **Where does the second factor live?** | (a) **local MFA remains**: the IdP proves identity, GEPER still requires its TOTP (the current AUTH-15 policy unchanged, two prompts for the user); (b) **IdP-delegated MFA**: GEPER accepts the IdP's assertion that a second factor was satisfied (AUTH-15 must be consciously amended: it says GEPER requires the factor) | (b) is only acceptable if requirement R3 below holds; the founder decision AUTH-15 "mandatory MFA" would need a written amendment, and D-09 (two-custodian MFA recovery) would move to the IdP's own recovery process |
| S-3 | **Account lifecycle and offboarding** | who disables the person in GEPER when the hospital disables them in the IdP: (a) manual Administrator action with a service-level target; (b) an automated feed (SCIM or a polled disablement list) | until (b) exists, a leaver's GEPER session can outlive their employment; the session lifetime and idle timeout then **are** the offboarding control and must be set accordingly |
| S-4 | **Role mapping** | roles stay assigned in GEPER by an Administrator (recommended: clinical authority and the two-person rule are GEPER concepts) or are derived from IdP groups | group-derived roles move authority to whoever administers the IdP; Approver and Legal-and-Privacy must stay GEPER-assigned with a recorded basis |
| S-5 | **Session binding and lifetime** | how long a GEPER session may outlive the IdP session; whether a step-up is required to approve a report | approvals and legal holds are the acts that most need a fresh, strong authentication |
| S-6 | **Which identity attribute is the key** | an immutable subject identifier (`iss` + `sub`), never the email | emails are reassigned; keying on them lets a new person inherit a leaver's roles |

## 2.4 What a hospital identity provider must offer (inputs for the hospital's identity team)

* **Protocol:** OpenID Connect authorization-code flow with PKCE (preferred) or SAML 2.0 web-browser SSO with signed assertions; a published metadata/discovery document; signing-key rotation via JWKS or metadata, with a documented overlap.
* **Claims/attributes:** a stable unique subject identifier; the authentication time and the authentication-context/method (`auth_time`, `acr`, `amr`) so a relying party can tell what factor was used; a verified email as a *contact* attribute only; **no authorisation claim is required**.
* **Assurance:** the IdP enforces phishing-resistant or at least TOTP/push MFA for these accounts, and can state **how** (for R3).
* **Lifecycle:** a documented joiner/mover/leaver process with a time bound for disabling a leaver; a way to be told (SCIM, event, or a list) when an account is disabled; an incident contact.
* **Availability and recovery:** its own SLA, the break-glass arrangement, and a statement of what happens to GEPER login when the IdP is down.
* **Logging:** authentication events retained and available to the hospital's security team; clock synchronisation.
* **Network:** the callback URL(s) GEPER would expose, TLS 1.2+, the egress rules for the discovery/JWKS fetches from the GEPER host.

## 2.5 Security requirements for any future integration (binding on whoever implements it)

| ID | Requirement |
|---|---|
| R1 | **No tenant, organisation, role or user claim from the IdP is trusted by itself.** The tenant a session binds to, the user and the roles come only from GEPER's database through a **database-held mapping** `(iss, sub) -> (organisation id, user id)` created by an authorised Administrator with a recorded basis. An assertion naming an organisation, a group or a role changes nothing. An unmapped subject gets no session and a generic refusal, never auto-provisioning into any organisation. |
| R2 | The binding of the session to the tenant stays exactly as today: a 256-bit server-minted token, hash-only storage, per-transaction database binding. The IdP result only replaces the **credential check** in front of `mint_session`; it must not add a second way to create a session or any path that skips the verification mark `mint_session` requires (DATA-11 residual-risk closure). |
| R3 | **Second-factor equivalence is mandatory.** If MFA is delegated, GEPER accepts it only when the validated token/assertion states a strong method (`amr`/`AuthnContextClassRef` from a hospital-approved list) **and** a fresh `auth_time` within a short, configured window, per login and per step-up. A missing or weaker statement means GEPER's own TOTP is demanded. No configuration may disable the second factor for any user. |
| R4 | Full standards validation or nothing: issuer and audience exactly equal to configured values; signature against the IdP's pinned keys with an algorithm allow-list (no `none`, no HS* with a public key); `exp`/`nbf`/`iat` with bounded skew; `nonce`, `state` and PKCE verifier single-use and bound to the browser session; SAML: signed assertion, `InResponseTo`, `Recipient`, `NotOnOrAfter`, replay cache, no XML-signature-wrapping (a maintained library, never hand-rolled). Discovery and key fetches over TLS with certificate verification, never from a user-supplied URL. |
| R5 | **Break-glass:** at least two named local accounts per organisation, local password + TOTP, disabled by default, whose use is alarmed and audited, held under the D-09 two-custodian principle (neither alone); the procedure for enabling them when the IdP is down is written before go-live and rehearsed. The IdP being unreachable must never open a path with weaker authentication. |
| R6 | **Offboarding:** a disabled IdP account cannot start a new GEPER session; existing sessions end by a bounded lifetime and by revocation (SCIM/event feed if S-3(b)); the maximum residual window is stated to the hospital. `users.disabled` and role revocation remain the authority inside GEPER. |
| R7 | **Audit:** every SSO login, refusal (with the reason class, never the token), mapping creation/change/removal, break-glass use and logout writes an `audit_log` row naming `iss`, a hash of `sub`, the factor evidence accepted (`amr`, `auth_time`) and the client address; nothing secret (tokens, assertions, codes) is ever logged; the log-redaction tests extend to the new routes. |
| R8 | **Patients are out of scope** of any staff SSO; the portal's own authentication does not change. |
| R9 | **Logout:** local logout revokes the GEPER session; IdP-initiated back-channel logout (if offered) revokes the mapped sessions; no open redirect on any post-login or post-logout parameter. |
| R10 | The integration is tested as the rest of GEPER is: negative controls for every check in R4, the tenant-isolation matrix with SSO-minted sessions, the bound-role path, the proxy/pooler paths, and an independent security review before use. |

## 2.6 Checklist for the hospital and the founder

| Step | Owner | State |
|---|---|---|
| S-1 to S-6 decided in writing | founder, hospital CISO, clinical lead | **NEEDS DECISION; none taken** |
| IdP details (protocol, metadata, claims, assurance statement, lifecycle process, SLA, break-glass) supplied | hospital identity team | **NEEDS HOSPITAL** |
| GEPER implementation of OIDC/SAML satisfying R1 to R10 | GEPER engineering | **NOT STARTED; not authorised** (this section is requirements only) |
| Amendment of AUTH-15 / D-09 if MFA is delegated | founder | **NEEDS DECISION** |
| Independent security review of the integration | hospital / third party | **NEEDS HOSPITAL; none has occurred** |
| Until all of the above: local password + TOTP is the only authentication | | **CURRENT STATE, ENGINEERING-DONE (AUTH-14, AUTH-15, D-09)** |

