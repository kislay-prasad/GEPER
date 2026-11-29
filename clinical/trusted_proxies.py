"""
clinical/trusted_proxies.py
───────────────────────────
VF-07 / B8: VALIDATION of the reverse-proxy trust configuration.

`clinical/auth_endpoints.py::_effective_client_host` believes `X-Forwarded-For` ONLY when the socket peer is inside
`CLINICAL_TRUSTED_PROXIES` (founder decision AUTH-02). That function silently DROPS an entry it cannot parse, which is the safe
direction at request time (it trusts fewer proxies) but a bad one for an operator: a typo such as `10.0.0.0/33` leaves the service
running with NO trusted proxy, so every request is attributed to the proxy and the login throttle becomes one global bucket,
with nothing saying so. This module is the other half: the configuration is CHECKED when the service starts (an invalid value
refuses to start it, with the reason) and again by `/readyz` (a 503 that names the setting).

WHAT IS REFUSED, and why each is not a configuration anybody needs:
  * an entry that is not an IP address or a CIDR network (`10.0.0.0/33`, `proxy.example`, `10.0.0`);
  * `*`, and any network whose prefix length is 0 (`0.0.0.0/0`, `::/0`): "every peer is a trusted proxy" lets ANY caller write
    its own address into the throttle key, the audit trail and the session record, which is exactly what the setting exists to
    prevent. THERE IS NO OVERRIDE: a deployment that believes it needs one has a proxy it can name, and names it;
  * the unspecified addresses `0.0.0.0` and `::` (not an address a peer can have).
An unset or blank value is valid and means "nothing is trusted" (the default). The same wildcard rule is applied to uvicorn's own
`FORWARDED_ALLOW_IPS`, the second place in this stack where a proxy list is configured.

The module imports nothing from the rest of `clinical`, so it can run before anything else and cannot create an import cycle.
"""

from __future__ import annotations

import ipaddress
import os
from typing import List, Mapping, Optional

TRUSTED_PROXIES_ENV = "CLINICAL_TRUSTED_PROXIES"
UVICORN_FORWARDED_ALLOW_ENV = "FORWARDED_ALLOW_IPS"

_MAX_ECHO = 64


class TrustedProxiesConfigError(ValueError):
    """The reverse-proxy trust configuration is invalid. The message names the setting and the entry, never a credential."""


def _echo(entry: str) -> str:
    text = entry if len(entry) <= _MAX_ECHO else entry[:_MAX_ECHO] + "..."
    return repr(text)


def entry_problem(entry: str) -> str:
    """Why one entry is refused, or '' when it is acceptable. `entry` is already stripped and non-empty."""
    if entry == "*" or "*" in entry:
        return "a wildcard trusts every peer, so any caller could choose its own client address"
    try:
        network = ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return "not an IP address or CIDR network (e.g. 10.0.0.5, 10.0.0.0/24, 2001:db8::/32)"
    if network.prefixlen == 0:
        return "a /0 network trusts every peer, so any caller could choose its own client address"
    if network.network_address.is_unspecified:
        return "the unspecified address is not an address a proxy can have"
    return ""


def problems(raw: str) -> List[str]:
    """Every problem with a comma-separated list, one sentence each (empty list = valid, including unset or blank)."""
    found: List[str] = []
    for part in (raw or "").split(","):
        entry = part.strip()
        if not entry:
            continue
        why = entry_problem(entry)
        if why:
            found.append(f"{_echo(entry)}: {why}")
    return found


def configuration_problems(environ: Optional[Mapping[str, str]] = None) -> List[str]:
    """Problems in both proxy settings of the given environment (default: this process's), each prefixed by the setting's name."""
    env = os.environ if environ is None else environ
    found = [f"{TRUSTED_PROXIES_ENV} {p}" for p in problems(env.get(TRUSTED_PROXIES_ENV, ""))]
    # uvicorn accepts a bare `*` for FORWARDED_ALLOW_IPS and would then believe every peer; refuse that and /0 networks too.
    # Its other forms (addresses, networks, `unix:`) are uvicorn's to interpret, so only the wildcard rule is applied here.
    for part in (env.get(UVICORN_FORWARDED_ALLOW_ENV, "") or "").split(","):
        entry = part.strip()
        if not entry:
            continue
        if "*" in entry:
            found.append(f"{UVICORN_FORWARDED_ALLOW_ENV} {_echo(entry)}: a wildcard makes uvicorn believe X-Forwarded-For from every peer")
            continue
        try:
            if ipaddress.ip_network(entry, strict=False).prefixlen == 0:
                found.append(f"{UVICORN_FORWARDED_ALLOW_ENV} {_echo(entry)}: a /0 network makes uvicorn believe X-Forwarded-For from every peer")
        except ValueError:
            continue
    return found


def require_valid_configuration(environ: Optional[Mapping[str, str]] = None) -> None:
    """Raise `TrustedProxiesConfigError` naming every problem; return None when the configuration is acceptable."""
    found = configuration_problems(environ)
    if found:
        raise TrustedProxiesConfigError(
            "Refusing to start: the reverse-proxy trust configuration is invalid (docs/DEPLOYMENT_SECURITY_HEADERS.md). "
            + "; ".join(found)
            + ". Fix the value, or unset it to trust no proxy at all."
        )
