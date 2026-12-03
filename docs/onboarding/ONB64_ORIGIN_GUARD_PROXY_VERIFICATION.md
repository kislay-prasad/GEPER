# ONB-64: Origin / Sec-Fetch-Site guard behind a reverse proxy (locally testable scenarios)

**Status: VERIFIED LOCALLY over real sockets (uvicorn behind nginx 1.24) on 2026-12-02. The hospital's own proxy product, TLS chain and SSO headers are NOT verified (external).**
Tests: `clinical/tests/test_onb64_reverse_proxy_real.py` (9 scenarios) and `clinical/tests/test_onb64_tenant_origin_guard.py` (43 in-process tests).

| Scenario | Result |
|---|---|
| Proxy preserves `Host` including the port (`proxy_set_header Host $http_host;`) | browser write allowed, no configuration |
| TLS-terminating proxy that preserves `Host` (public `https://`, upstream `http://`) | allowed: the rule compares host and port, not scheme |
| Proxy rewrites `Host` to an internal name | every browser write is 403 until the public origin is in `CLINICAL_ALLOWED_ORIGINS`; then allowed (even labelled `same-site`) |
| nginx `proxy_set_header Host $host;` on a non-default port | **403**: `$host` drops the port. Use `$http_host`, or list the origin |
| Client-supplied `X-Forwarded-Host` / `Forwarded` naming the attacker's origin | 403: forwarded headers are never trusted |
| Matching `Origin` but `Sec-Fetch-Site: cross-site` or `same-site` | 403 |
| Proxy strips `Origin` and `Sec-Fetch-Site` | the guard sees a non-browser request (allowed by the rule); the session cookie (`SameSite=Strict`, `__Host-`) still governs authentication |
| GET with hostile headers; POST with no browser headers | allowed (safe method; non-browser client) |
| `Origin: null`, mismatched port | 403 |

Deployment rule for the hospital: the proxy must preserve `Host` with its port (nginx `$http_host`, Apache `ProxyPreserveHost On`, HAProxy default) or the public origin must be listed in `CLINICAL_ALLOWED_ORIGINS`. Verify with the checklist in `docs/review/HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md` against the real proxy (external).
