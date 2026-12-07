# 09 · Database Testing

**Method:** `qa/clinical_api/test_qa_db.py` (7 tests + 1 pinned finding) against a private PostgreSQL 16 cluster; plus the migration / schema suites (22 migration-related test files; 25 SQL migrations `0001`–`0025`).
**Verdict:** PASS; 1 hardening finding (QA-FINDING-003).

| ID | Scenario | Expected | Result |
|---|---|---|---|
| DB-01 | Create / update / delete through the application | rows written; actors and orgs recorded | **PASS** |
| DB-02 | Constraints: FK (unknown org), CHECK (sex `Q`), NOT NULL (name) | SQLSTATE 23503 / 23514 / 23502 | **PASS** (3/3) |
| DB-03 | Duplicate user e-mail inside one org (case-insensitive) | refused | **PASS** |
| DB-04 | Same e-mail in two orgs | allowed (tenants independent) | **PASS** |
| DB-05 | Transaction rollback: two inserts, second violates CHECK | neither persisted | **PASS** |
| DB-06 | Application roles cannot UPDATE/DELETE/TRUNCATE `audit_log` | no privilege (5 roles) | **PASS** |
| DB-07 | Owner cannot rewrite audit rows | refused | **FINDING** QA-FINDING-003 |
| DB-08 | Duplicate patient rows | prevented | **FAIL** QA-BUG-002 (no constraint) |
| DB-09 | **Backup and recovery:** `pg_dump -Fc` → `pg_restore` into a fresh database; row counts and md5 content digests of `organisations`, `users`, `patients`, `audit_log`, `role_assignments` | identical | **PASS** (9 / 13 / 25 / 29 / 10 rows, digests equal) |
| DB-10 | Migrations 0001–0025 apply on an empty database; upgrade with data; rollback; checkpointed preflight; role-bound mode | clean | **PASS** via existing `test_bootstrap_empty_database`, `test_dbp11/32_*`, `test_onb41_onb51_upgrade_rollback_with_data`, `test_callset_migration`, `test_w147_migration_0003_retraction`, and the full clinical run (see execution report) |
| DB-11 | Tenant isolation in the database (RLS-style bound roles) | cross-tenant census = 0 | **PASS** via `test_b11_dao_cross_tenant_census`, `test_stab_data11_isolation_review` |

## Not covered
Point-in-time recovery / WAL archiving, `pg_upgrade`, replication failover, pgbouncer in production topology (the repo has a pooler harness `rem_pooler_harness.py` and `docs/review/PGBOUNCER_VERIFICATION.md`), backup *encryption* and off-site retention. The restore drill above is a logical dump on a scratch cluster, not the production runbook (`docs/review/DISASTER_RECOVERY_RUNBOOK.md`).
