# Which patient portal works with this backend

The patient portal is a separate repo: `kislay-prasad/patient-geper`. It reaches this backend only through its web address.

| Backend branch | Portal repo | Portal branch |
|---|---|---|
| `patient-portal-backend` | `kislay-prasad/patient-geper` | `soma-assistant-step1` |

This branch adds, for the portal: emailed sign-in codes, Google sign-in, the SMS sign-in code (off until configured),
and cancelled-test answers. Migrations `0029` and `0030` (each with a rollback) must be applied before the portal's
sign-in-code and phone features work.

If a portal endpoint changes, update this file and `docs/BACKEND_VERSION.md` in the portal repo.
