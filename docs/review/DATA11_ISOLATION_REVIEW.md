# DATA-11 security review: is the application role tenant-isolated?

> **Status note (2026-11-29).** This is the 2026-11-28 review of the state after migration 0021 and is kept as written (its counts, e.g. "4 of 40 organisation-scoped tables", are historical). The later architecture (0022, 0023) and the later platform plane (0024, 41 tables, six roles, 69 definer functions; not independently assessed) are described in `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`.

Date: 2026-11-28. Scratch PostgreSQL 16 only; nothing here was run on a hospital or production database, and no production schema was
changed (the stronger design is a PROPOSED file outside the migration set). Evidence: `clinical/tests/test_stab_data11_isolation_review.py`
(20 tests), `clinical/tests/test_stab_data11_tenant_isolation.py` (58 tests), and a measurement of how often the binding is actually set.

## 1. Verdict

**No. After migration 0021 the application role is least-privileged, but it is NOT tenant-isolated in the sense of "a compromised or
injected application cannot read or write another tenant's records".** What 0021 delivers is defence in depth against *bugs*: a code
path that labels a row with the wrong organisation, or reaches across tenants, is refused by the database when the transaction is bound.
It does not defend against anything that can run SQL as the application role, because that role decides which organisation it is.

Tenant separation of the clinical records remains enforced **by the application** (an `org_id` predicate on every query, composite
foreign keys that carry `org_id`), as it was before 0021.

## 2. Findings (all demonstrated by tests on a scratch database)

| # | Severity | Finding | Evidence |
|---|---|---|---|
| 1 | **High** | The binding is a transaction setting the role can change. A transaction bound to B reads and updates A's `users`, `samples`, `exceptions` and `audit_log` rows after `SELECT set_config('clinical.org_id', A, true)`, or after clearing it. | `TestTheShippedPolicyCanBeForgedByTheApplicationRole` |
| 2 | **High** | The same change can be made inside a single statement (`... WHERE (SELECT set_config(...)) IS NOT NULL`), which is the shape a one-statement SQL injection takes. | same class |
| 3 | **High** | Only 4 of 40 organisation-scoped tables have row-level security. The other **36** (patients, orders, consents, reports, interpretations, vcfs, sessions, role assignments, ...) are readable and writable across tenants by the application role whatever the binding. | `TestWhatTheMigrationDoesNotCover` |
| 4 | Medium | When nothing is bound the policies are permissive. That is deliberate (login and system actors have no organisation yet) but it means a path that fails to bind has no isolation at all. | `bindcov` measurement below |
| 5 | Medium | Binding coverage is incomplete. In a sample of 347 existing tests, **13,733 of 17,190** statements on those four tables ran unbound (80%). Much of that is legitimate (login, user creation in fixtures, 221 system-session statements), but it also includes authenticated paths: 70% of audit-row writes, the denied or failed audit row written after a rollback, and look-ups inside `release_report`. Patient sessions are never bound (they are not `Session` objects). | measurement script, see section 4 |
| 6 | Low | Unbound, the application role reads every tenant's audit rows, including the organisation-less probe rows. This is the documented operator query, so it is by design, but it is also a cross-tenant read. | `test_unbound_the_application_role_sees_every_tenants_audit_rows` |
| 7 | Low | `clinical_retention` is cross-tenant by design (it purges across organisations). | `test_the_retention_role_is_cross_tenant_by_design` |

## 3. A stronger design, prototyped and tested

`docs/review/tenant_isolation_prototype/0022_bound_org_context.PROPOSED.sql` (NOT a migration; never applied outside the review tests):

* The binding is a **row** keyed by (backend pid, transaction id) that only a `SECURITY DEFINER` function can write; the application role
  has no privilege on the table. The policies read the binding, never the setting.
* The organisation comes from a **live session row** in the database (not terminated, not past its absolute or idle expiry), not from an
  argument. One transaction binds one organisation. The binding ends with the transaction and does not reach another connection.
* **Unbound means deny**: no rows, no writes (audit inserts may still carry a NULL organisation, so unknown-organisation login attempts
  are still recorded).

What it fixes, each with a test: forging or clearing the setting (findings 1 and 2) has no effect; an unbound path gets nothing
(finding 4); an expired, terminated or unknown session cannot bind; a transaction cannot be rebound to a second organisation; the
binding table cannot be read or written by the application role; the audit log is bound the same way. Six negative controls (policy
reads the setting again, binding table exposed, terminated sessions accepted, rebinding allowed, binding not keyed to the backend,
unbound permissive again) each fail the intended tests, and the file was restored byte for byte after each.

**What it cannot fix, also pinned by tests that show the attack still works:**

* the application role may `INSERT` into `sessions` and `SELECT` from it, so a compromised application can mint a live session for any
  user whose id it can learn from the unprotected tables, or read another tenant's live session id, and bind that organisation;
* finding 3 (36 tables with no row-level security) is untouched by it.

So even the prototype limits what a compromised application can reach to "tenants for which it can obtain or forge a session", it does
not make it zero. Genuine isolation against a compromised application needs the **database** to authenticate the tenant, which means:
session creation and credential checks behind `SECURITY DEFINER` functions (so the application cannot insert sessions), session
identifiers stored only as hashes (so reading `sessions` yields nothing usable), row-level security on all 36 remaining tables, a
deny-by-default policy with the pre-authentication statements (about a dozen shapes in `login`, `_create_system_session` and the audit
writers) moved into definer functions, and separate database roles for the web process and the background workers. That is an
application refactor with a migration, a DBA, and a test programme of its own; it is not a patch and was not attempted.

## 4. Measurement of the binding coverage

A scratch pytest plugin (not in the repository) wrapped the data-access layer's statement functions and recorded, for each statement
that mentions `users`, `samples`, `exceptions` or `audit_log`, whether `clinical.org_id` was set in that transaction, keyed by the public
method that issued it. Over eight DAO-heavy test files (347 tests): 3,457 statements bound, 13,733 unbound. Largest unbound owners:
`_write_audit_entry` 5,678 (bound 2,430), `login` 5,479, `create_user` 2,243, `_create_system_session` 221, `release_report` 61.

## 5. What this means for the register

DATA-11 keeps its **least-privilege** result (column-scoped UPDATE, immutable `org_id`, verified with real role logins) but is no longer
described as "organisation isolation". The status is changed to FIXED BUT NOT VERIFIED (partial) with this review as the reason.

## 6. Remediation and dependencies

| Option | Cost | Needs |
|---|---|---|
| Keep 0021 and describe it as least privilege plus bug-catching defence in depth (done) | none | nothing |
| Raise binding coverage (set the organisation from a context variable before every statement) | small code change, no schema change | only useful once unbound becomes deny |
| Adopt the prototype (unforgeable binding, deny by default) for the four tables | medium: pre-authentication statements into definer functions, tests | founder decision; DBA; application change |
| Real isolation: DB-authenticated sessions, hashed session ids, RLS on all 36 remaining tables, split web and worker roles | large | founder decision; DBA; security assessment (none has occurred) |
| Independent security assessment of the tenant boundary | external | an assessor |

## 7. Update: the stronger architecture was built (migration 0022)

Founder-approved after this review. `clinical/migrations/0022_database_authenticated_tenant_isolation.sql` (+ rollback, runbook section 7d,
`DATA11_SECURITY_ASSESSMENT_CHECKLIST.md`) implements, on the database side only:

1. database-authenticated sessions with hashed identifiers (`token_hash`, minted only by `clinical_auth`);
2. deny-by-default row-level security on every organisation-scoped table, derived from the catalogue, for the new roles;
3. separate roles for request handling (`clinical_web`), background work (`clinical_worker`) and authentication (`clinical_auth`);
4. a binding the application cannot control (written only by SECURITY DEFINER functions from a live session row; no policy reads a setting).

Tested with real logins (54 tests) on a scratch database, with 12 negative controls (11 fail the intended tests; the twelfth, removing the
backend id from the binding key, passes because transaction ids are cluster-unique, so the pid is belt and braces, not a control). Sections 1 to 6
above still describe the **legacy** `clinical_app` role, which is unchanged until the cutover.

**Not done, and it is what stands between this and "tenant-isolated in the product":** the application cutover (an authenticator process; the
token cookie; the data-access layer binding through `bind_tenant` instead of the setting; web and worker connecting as the new roles), a
migration that drops the legacy permissive policies, running the full suite as the new roles, and the independent assessment. Until then
nothing in the running application uses the new roles, so DATA-11 stays FIXED BUT NOT VERIFIED (partial).


## 8. Update: the application cutover (founder decision Option A, 2026-11-28)

The "Not done" list above is now done on scratch databases: the authenticator mints 256-bit tokens through `clinical_auth`; the data-access layer binds the
organisation from a live session through `bind_tenant` on every transaction; web, worker and authenticator connect as their own roles with no fallback to the
shared DSN; migration 0023 drops every legacy permissive policy, retires `clinical_app` to four INSERTs and binds `clinical_retention` per organisation. The
sections above still describe, as evidence, what the legacy role could do **before** 0023: their tests now run on the pre-cutover state
(`PRECUTOVER_STATE`, `clinical/tests/precutover.py`) and the same attacks against the final state are asserted to achieve nothing
(`clinical/tests/test_stab_data11_application_cutover.py`). Design, deployment and residual risks: `DATA11_APPLICATION_CUTOVER.md`. **What still separates
this from "tenant-isolated in the product": the independent security assessment and the hospital DBA's approval, neither of which has happened.**
