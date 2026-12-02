"""
ONB-64: Origin and `Sec-Fetch-Site` protection for every STATE-CHANGING request of the tenant (clinical) application.

Why it exists. The tenant session cookie is `SameSite=Strict` and `__Host-` prefixed; that was the only CSRF control. It does not close login CSRF and does
not cover same-site sibling origins. This adds the rule the platform application already has (`clinical/platform_endpoints.py::_require_same_origin`),
with ONE deliberate difference: an origin named in `CLINICAL_ALLOWED_ORIGINS` is accepted even when the browser labels the request `same-site` or
`cross-site` (that is exactly what a distinct, trusted front-end host looks like); the platform rule refuses `Sec-Fetch-Site` before it looks at its
allow-list.

The rule, for POST, PUT, PATCH and DELETE (GET, HEAD and OPTIONS are never refused here):
  1. `Origin` present and equal (case-insensitively, trailing slash ignored) to an entry of `CLINICAL_ALLOWED_ORIGINS` -> allowed.
  2. `Sec-Fetch-Site` present and not `same-origin` or `none` -> refused (403 `forbidden_origin`).
  3. `Origin` present: its scheme must be http or https and its host (with port) must equal the request's `Host` header -> otherwise refused.
     (`Origin: null` is refused: it has no scheme.)
  4. neither header (a non-browser client: curl, a service, a script) -> allowed. Such a client holds the cookie only if it logged in itself.

Where it runs. As a dependency of the FastAPI application (`FastAPI(dependencies=[...])`), NOT as middleware: AUTH-11 is a recorded structural ruling
that the tenant application adds no middleware (`app.user_middleware == []` is pinned by several guard tests). An application-level dependency runs
before every route's own dependencies, so a refused request is answered before any session lookup (no authentication oracle) and never reaches a handler.

Behind a reverse proxy. The check compares `Origin` with the `Host` header the application receives. A proxy that rewrites `Host` (to an internal name)
makes every browser write a 403 unless the public origin is listed in `CLINICAL_ALLOWED_ORIGINS` (comma-separated, e.g. `https://clinic.example.org`) or the
proxy preserves `Host`. `X-Forwarded-Host` is NOT trusted (any client can send it). The list can only ADD an origin; it never relaxes the cookie.
"""

from __future__ import annotations

import os
from typing import FrozenSet
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, status

ALLOWED_ORIGINS_ENV = "CLINICAL_ALLOWED_ORIGINS"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_SAME_ORIGIN_FETCH_SITES = frozenset({"same-origin", "none"})
REFUSAL_DETAIL = "forbidden_origin"


def _normalise(origin: str) -> str:
    return origin.strip().lower().rstrip("/")


def allowed_origins() -> FrozenSet[str]:
    """The additive allow-list, read per request so a restart is the only operation needed to change it."""
    raw = os.environ.get(ALLOWED_ORIGINS_ENV, "")
    return frozenset(_normalise(part) for part in raw.split(",") if part.strip())


def _refuse() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=REFUSAL_DETAIL)


def require_same_origin(request: Request) -> None:
    """Refuse a cross-origin or cross-site state-changing request (see the module docstring for the exact rule)."""
    if request.method in _SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is not None and _normalise(origin) in allowed_origins():
        return
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site.strip().lower() not in _SAME_ORIGIN_FETCH_SITES:
        raise _refuse()
    if origin is None:
        return
    host = request.headers.get("host")
    parts = urlsplit(origin.strip())
    if not host or parts.scheme.lower() not in ("http", "https") or parts.netloc.lower() != host.strip().lower():
        raise _refuse()
