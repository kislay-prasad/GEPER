# Hospital onboarding runbook: from an empty host to a working hospital

The end-to-end procedure, with commands, that takes a host with Docker from nothing to a hospital that is registered by the platform operators, has an active first Administrator and a first set of staff. Every step names who performs it, the command, what you should see, and what to do if you do not. The executable form of this procedure is `scripts/compose_validation/validate_onboarding_compose.sh` and `validate_onboarding_stack.py`; the record of the run that exercised it on 2026-11-29 is in `TENANT_ISOLATION_EVIDENCE.md` ("The Docker run").

**Read first.** This is an engineering runbook for a **scratch or pilot stack**. A stack that is up is **not** a production deployment: there is no TLS, no scheduled backup, no vulnerability scan and no retention job in the files (`docs/CLINICAL_DEPLOYMENT.md`, "Not production-ready"). **No independent assessment, no DBA review of migration 0024 and no hospital approval exists.** Use synthetic data only until those are obtained. Decisions D1 to D12 are CONFIRMED by the founder (2026-11-29; D9's confirmation does not replace the hospital's own privacy position): `TENANT_PLANE_KNOWN_LIMITATIONS.md`.

Who does what:

| Actor | Does |
|---|---|
| **Deployer** (infrastructure) | stages 0 to 3: image, secrets, stack, key custody |
| **Two custodians** (two different people, each on their own) | stage 4: the operator bootstrap and each custodian's own activation |
| **Platform operator** | stages 5 to 7: register the hospital, invite its first Administrator |
| **Hospital Administrator** | stages 8 to 10: activate, invite staff, set the profile |
| **Anyone, to check** | stage 11 |

Variables used below: `C="docker compose -f docker-compose.clinical.yml --env-file .env.clinical"`, `T=http://127.0.0.1:8000` (tenant), `P=http://127.0.0.1:8001` (platform).

---

## Stage 0. Prerequisites

* Docker with Compose v2.20 or later, run from the repository root. The runs behind this runbook used Docker 29.10.0 and Compose v5.7.1.
* **Behind a proxy that re-signs TLS** (as this build environment does) `pip` inside the image build cannot verify PyPI. Do **not** edit `clinical/Dockerfile.slim` and do **not** disable verification: build with a scratch copy of the Dockerfile that mounts the proxy's CA for the pip step only (nothing is copied into the image), as in `COMPOSE_DEPLOYMENT_INSTRUCTIONS.md`, section 8.
* Decide whether this deployment has the **platform plane**. A hospital on premises that is onboarded by the vendor from elsewhere may omit it entirely (stage 2, "without the platform").

## Stage 1. Build the image (Deployer)

```bash
docker build -f clinical/Dockerfile.slim --target runtime -t geper-clinical:slim .
docker run --rm --network none --entrypoint python geper-clinical:slim -c \
  "import clinical.platform_app, clinical.platform_bootstrap, clinical.onboarding_endpoints, clinical.route_classes; print('modules present')"
docker run --rm --network none --entrypoint sh geper-clinical:slim -c 'ls /app/clinical/migrations | tail -1'   # 0024_platform_operators_and_onboarding.sql
```

Expect the image to contain 36 `clinical/*.py` modules and 24 migrations. The rollback SQL (`clinical/migrations_rollback/`) is **not** in the image: keep it with the DBA's copy of the repository (`MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md`).

## Stage 2. Secrets and key custody (Deployer, then the two custodians)

```bash
scripts/clinical-secrets.sh                      # creates ./secrets/* : 14 files (12 with --no-platform); never overwrites, never prints a value
cp .env.clinical.example .env.clinical           # set CLINICAL_UID / CLINICAL_GID to the owner of ./secrets on a native Linux host
```

The **TOTP key** is made by the two custodians, not by the script (decision D-09): each keeps one share.

```bash
python -m clinical.key_custody split --generate --share-a secrets/clinical_totp_key_share_a --share-b secrets/clinical_totp_key_share_b
scripts/clinical-secrets.sh --check              # "result: no problems found"
```

**Without the platform plane**: run `scripts/clinical-secrets.sh --no-platform` (and `--check --no-platform`); the two platform files are not created, the role `clinical_platform` stays `NOLOGIN` and nothing in the stack ever reads a platform password. This was run and verified (`N1`-`N12` of the Docker run).

## Stage 3. Bring the stack up (Deployer)

```bash
$C --profile with-db --profile platform up -d      # database -> clinical-init -> clinical-platform-init -> clinical-api, clinical-platform
$C --profile with-db --profile platform ps
curl -s http://127.0.0.1:8000/readyz               # {"status":"ready","database":"ok","schema":"ok"}
curl -s http://127.0.0.1:8001/readyz               # the same, from the platform service
```

Expected: `clinical-init` exits 0 after printing `applied : 1, ... 24` and `verdict : OK`; `clinical-platform-init` exits 0 and prints `clinical_platform: updated (LOGIN, password set)`; both services become healthy. Without the platform plane, omit `--profile platform`: three containers (`clinical-db`, `clinical-init`, `clinical-api`).

If `clinical-init` fails it prints the reason (a migration that refused, a database that cannot be reached) and the services do not start; fix the cause and `up -d` again (it is idempotent). A database that has the schema but no migration history needs a deliberate `python -m clinical.migrate --adopt-existing`, never automatically.

## Stage 4. The two operator custodians (platform plane only)

Each custodian, **separately**, runs the real CLI once (decision D3). It creates one `operator_admin` in the state `pending_activation` and prints that operator's activation code **once, to standard error**.

```bash
$C --profile platform --profile ops run --rm clinical-platform-bootstrap \
   --email custodian.one@example.org --display-name "Custodian One" --operating-context "who, why, from where" --yes
# without --yes: exit 2, nothing changed.  A third run: exit 3 "the bootstrap is closed (two bootstrap operators already exist)".
```

Each custodian then activates through the platform service, choosing their **own** password and authenticator (the code is valid 24 hours and works once):

```bash
curl -s -X POST $P/platform/auth/activate/begin -H 'content-type: application/json' \
     -d "{\"email\":\"custodian.one@example.org\",\"activation_code\":\"$CODE\",\"password\":\"$PW\"}" > begin.json
#   add begin.json's "secret" to the authenticator app, keep the 8 backup codes
curl -s -i -c op.jar -X POST $P/platform/auth/activate/complete -H 'content-type: application/json' \
     -d "{\"email\":\"custodian.one@example.org\",\"activation_code\":\"$CODE\",\"password\":\"$PW\",\"ticket\":\"$(jq -r .ticket begin.json)\",\"totp_code\":\"123456\"}"   # 204 + __Host-platform_session
```

Details, recovery, and the finding that both codes can lapse if neither custodian activates in 24 hours are in `PLATFORM_OPERATOR_GUIDE.md`, section 4 (a lapsed code is recovered by the audited break-glass of section 4.4, in Compose the job `clinical-platform-recovery`: hospital authorisation, independent GEPER Security verification, audited recovery). The rest of the procedure needs one active operator for registration and a **second, different** operator for reactivation.

## Stage 5. Register the hospital (operator)

```bash
curl -s -b op.jar -X POST $P/platform/organisations -H 'content-type: application/json' -d '{
  "name":"Example Hospital","org_code":"example-hospital","country":"GB","city":"Exampleton",
  "general_email":"office@example.org","external_reference":"hospital supplied reference",
  "authorised_contact":{"name":"A. Contact","email":"contact@example.org","phone":"+00 000 0000"},
  "deployment":{"label":"pilot","notes":"free text, operator-only"}}'
#   201 {"org_id":"...","status":"pending", ...}   409 organisation_name_in_use / organisation_code_in_use on a duplicate
```

The profile fields are **as supplied by the hospital; GEPER does not verify them** and no accreditation or regulatory number exists in the model. `org_code` is immutable.

## Stage 6. Invite the hospital's first Administrator (operator, fresh code)

```bash
curl -s -b op.jar -X POST $P/platform/organisations/$ORG/initial-administrator-invitations -H 'content-type: application/json' \
     -d '{"email":"first.admin@example.org","expires_in_hours":72,"totp_code":"123456"}'
#   201 {"invitation_id":"...","expires_at":"...","activation_token":"<43 characters, shown ONCE>"}
```

Hand the token to the hospital's authorised contact **out of band**. Whoever holds it can activate the account (the first-administrator residual, `AUTHENTICATION_AND_ORGANISATION_RESOLUTION_FLOW.md`, section 3). Revoke with `POST .../initial-administrator-invitations/{id}/revocation` (no code); resend with `.../resend` (fresh code; the old token dies).

## Stage 7. The hospital activates (Hospital Administrator)

Follow `HOSPITAL_ADMINISTRATOR_GUIDE.md`, section 2: `inspect` (check the hospital name and your address), `begin` (a weak password is refused first, nothing stored), `complete` with the first authenticator code. The hospital becomes `active`; verify as the operator: `GET $P/platform/organisations/$ORG` shows `"status":"active"`.

## Stage 8. Invite the staff (Hospital Administrator)

`HOSPITAL_ADMINISTRATOR_GUIDE.md`, section 3, for each person: Orderer, Lab technician, Interpreter, Auditor (no code), Approver (basis and fresh code). Each person activates with their own token. Check with `GET $T/admin/staff`.

## Stage 9. Profile and a second Administrator (Hospital Administrator)

`PATCH $T/admin/organisation` for the address and contact fields (phone and general e-mail need a fresh code). **Appoint a second Administrator** now (`409 last_administrator` protects the only one, and there is no software recovery for a hospital that loses its only Administrator's authenticator).

## Stage 10. Suspension and reactivation (operators; for the record)

```bash
curl -s -b op.jar -X POST $P/platform/organisations/$ORG/suspension -H 'content-type: application/json' -d '{"reason":"...","totp_code":"123456"}'
#   200 {"sessions_terminated": n}: every session of the hospital ended in the same transaction; logins answer the uniform 401
curl -s -b op1.jar -X POST $P/platform/organisations/$ORG/reactivation-requests -H 'content-type: application/json' -d '{"reason":"...","totp_code":"123456"}'   # 204
curl -s -b op2.jar -X POST $P/platform/organisations/$ORG/reactivation -H 'content-type: application/json' -d '{"reason":"...","totp_code":"123456"}'            # a DIFFERENT operator: 200, status active
```

Reactivation does not revive old sessions; people log in again.

## Stage 11. Verify

| Check | Command | Expected |
|---|---|---|
| both services ready | `curl $T/readyz`, `curl $P/readyz` | `{"status":"ready","database":"ok","schema":"ok"}` |
| migrations | `$C exec clinical-db psql -U postgres -d clinical -tAc "select max(version) from schema_migrations"` | `24` |
| the hardening | `docker inspect <container> --format '{{.Config.User}} {{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}}'` | `10001:10001 true [ALL]` |
| ports | `docker inspect <container> --format '{{json .HostConfig.PortBindings}}'` | `HostIp 127.0.0.1` only; the database publishes nothing |
| roles | `select rolname, rolcanlogin from pg_roles where rolname like 'clinical_%'` | all `t`, except `clinical_platform` which is `f` when no platform profile is used |
| the whole scenario | `scripts/compose_validation/validate_onboarding_compose.sh SCRATCH IMAGE` | all checks PASS (`TENANT_ISOLATION_EVIDENCE.md` for what a pass covers) |

## Optional: a synthetic demonstration (two hospitals, twelve accounts)

On a **local scratch stack** only, `scripts/onboarding_demo_seed.py` creates two hospitals labelled `[SYNTHETIC DEMO]`, each with an Administrator, an Orderer, a Lab technician, an Interpreter, an Approver and an Auditor, **through the public APIs only** (no SQL, no database connection). It refuses unless `--i-understand-this-is-synthetic` is given and both base URLs are `http://127.0.0.1:PORT`; it never overwrites its output file.

```bash
python3 scripts/onboarding_demo_seed.py --i-understand-this-is-synthetic \
    --platform http://127.0.0.1:8001 --tenant http://127.0.0.1:8000 \
    --activate-from bootstrap_material.json --out demo_credentials.json     # or --operator-file for an operator that is already active
```

`--activate-from` activates the first operator named in the bootstrap material with a random password and authenticator; `--out` (mode 600) receives every demo account's e-mail, password and authenticator secret (a login needs a code, so the secret is part of the account): treat it as the demo's only credential store and delete it with the stack. Run on the scratch stack on 2026-11-29 it created 2 hospitals and 12 accounts in about 5 minutes (the services allow ten unauthenticated calls a minute); the verification logged in as both Administrators, listed 6 active staff each, found the `[SYNTHETIC DEMO]` labels, and counted 12 `user_activated` and 12 `invitation_accepted` audit rows. A first attempt failed with `429` because each invitee had its own pacing window; fixed before the recorded run.

## Stage 12. Stop and clean

`$C --profile with-db --profile platform down` stops and keeps the database volume; **`down -v` deletes the database volume** (and with it every hospital, user and audit row). Delete `secrets/` and any file holding tokens (the validation scripts write their scratch material under the directory you give them and the run's record says to delete it).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `clinical-platform` never healthy; `/readyz` 503 with `database_unreachable` | `clinical-platform-init` did not run (profile not enabled), so `clinical_platform` is `NOLOGIN`; start with `--profile platform` |
| the bootstrap job exits 1 on connect | the platform profile was not started with it: use `--profile platform --profile ops` |
| `429` on login or activation | more than 10 attempts in a minute from one source (per route class); wait `Retry-After` |
| an authenticator code is refused with the right digits | it was already used at this 30-second step: wait for the next code |
| `docker build` fails with `certificate verify failed` | proxy CA: stage 0 |
| `network bridge not found` when building | the Docker daemon has no default bridge (this environment): build with `--network host` |
