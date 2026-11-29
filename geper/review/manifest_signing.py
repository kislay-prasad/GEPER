"""
review/manifest_signing.py
──────────────────────────

RPT-22 (founder decision, Option A): DIGITALLY SIGNED LOCAL RUN MANIFESTS, and the same machinery for RPT-13's signed
REVOCATION NOTICE.

THE PROBLEM IT CLOSES. The sign-off manifest (`geper_signoff_manifest.json`) holds the SHA-256 of the signed results JSON and of
both PDFs. Until now it was plain JSON: anyone with write access to the run directory could edit a document, recompute its
hash, regenerate the manifest, and an UNLINKED run passed every local gate (a LINKED run is protected by the comparison with the
hashes the clinical service recorded). A signature over the manifest by a key the attacker does not hold removes that.

THE RULES (each is a refusal, never a default):

  * THE KEY LIVES OUTSIDE THE RUN DIRECTORY. `SIGNOFF_SIGNING_KEY_DIR` names a directory holding the private key file(s)
    (`<key_id>.private.pem`, mode 0600, checked) and the trusted-keys registry (`trusted_keys.json`). A key directory that is
    INSIDE a run directory, or that contains one, or that sits under any directory that holds a run (`geper_results.json`), is
    refused: we neither sign with nor trust such a key. There is NO environment variable, argument or file that turns signing or
    verification off (`MANIFEST_SIGNING_REQUIRED` is a module constant; the test suites give each test its own temporary key
    directory through a conftest fixture, they do not disable the policy).
  * VERIFICATION BEFORE TRUST. `verify_manifest` is called by every local gate before it believes any hash in the manifest. An
    unsigned manifest, a signature that does not verify, a manifest signed by an unknown or REVOKED key, or one whose signing time
    is outside its key's life, is refused with ONE fixed message (`REFUSAL_MESSAGE`) plus a short reason code.
  * KEY IDS, ROTATION, REVOCATION. Every signature names its key id. The registry lists each key's public key, status
    (`active` | `retired` | `revoked`) and dates. Exactly one key is `active`; only it signs. ROTATION makes a new key active and
    RETIRES the old one: a retired key still verifies the manifests it signed before its retirement and never signs again (a
    manifest claiming to be signed by it AFTER its retirement is refused). REVOCATION marks a key `revoked` at a time.
    A manifest signed by a revoked key is refused if its signing time is at or after the revocation time. A manifest whose
    signing time is BEFORE the revocation time still verifies (the key was good when it signed), with a warning, UNLESS the key
    was revoked as COMPROMISED, in which case nothing it ever signed is trusted (the signing time is written by the signer, so
    a holder of a stolen key can back-date it; `--compromised` is the answer to a stolen key, plain revocation to a retirement
    for cause where back-dating is not suspected). Runs refused after a compromised revocation are re-approved under a new key.

WHAT IT DOES NOT DO (stated, not hidden):
  * It does not stop someone with write access to the KEY DIRECTORY (or to the process environment that names it) from
    swapping the registry or the key. That directory is the trust anchor: it must be writable only by the operator who signs, and
    on a verifying host only the registry is needed (no private key). The signature protects the run directory, not the key
    directory.
  * A signature is not a timestamp authority: `signed_at` is written by the signer.
  * It does not make a copied-away file recallable.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from utils.exceptions import SignoffError

# The production policy. A MODULE CONSTANT, deliberately: no environment variable, argument or file switches it off. The test
# suites do not flip it either; each test gets its own temporary key directory (see the autouse fixtures in the conftests).
MANIFEST_SIGNING_REQUIRED = True

# NAMED WITHOUT THE `GEPER_` PREFIX ON PURPOSE. The protected C3 full-engine harness (geper/tests/test_c3_grch37_full_engine.py,
# `driver_environment`) deliberately strips every `GEPER_*` variable from the environment of the subprocess that runs the production
# sign-off (`signoff.approve` in c3_grch37_full_engine_driver.py). A `GEPER_`-prefixed key directory could therefore never reach that
# subprocess, and the protected harness (which may not be edited) could never sign once the RPT-10 question (B1) is decided. This
# name passes the filter, so a per-test key directory set by the conftest fixture reaches it. It is not a feature flag: nothing here
# is switched by it, it only says WHERE the key is.
KEY_DIR_ENV = "SIGNOFF_SIGNING_KEY_DIR"
REGISTRY_FILENAME = "trusted_keys.json"
PRIVATE_KEY_SUFFIX = ".private.pem"
ALGORITHM = "Ed25519"
RUN_RESULTS_FILENAME = "geper_results.json"  # a directory holding this is a run directory (literal: no import edge on signoff.py)

PURPOSE_MANIFEST = "geper-signoff-manifest/v1"
PURPOSE_REVOCATION = "geper-revocation-notice/v1"

REFUSAL_MESSAGE = (
    "The sign-off record's digital signature could not be verified, so nothing in it is trusted. Do not use or export this run. "
    "Contact the person who runs the signing keys (reason code: {code})."
)


class ManifestSignatureError(SignoffError):
    """A signature could not be produced or verified. `code` is a short stable reason; the message is fixed."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(REFUSAL_MESSAGE.format(code=code))
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class SignatureCheck:
    key_id: str
    signed_at: str
    key_status: str
    warnings: Tuple[str, ...] = field(default_factory=tuple)


# ── time and encoding helpers ────────────────────────────────────────────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: Any, what: str) -> datetime:
    if not isinstance(value, str):
        raise ManifestSignatureError("time_malformed", what)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ManifestSignatureError("time_malformed", what) from exc
    if parsed.tzinfo is None:
        raise ManifestSignatureError("time_malformed", what)
    return parsed


def canonical_json(value: Any) -> bytes:
    """One deterministic byte form for a JSON value: sorted keys, no whitespace, ASCII-escaped."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def _payload(purpose: str, body: Dict[str, Any], key_id: str, signed_at: str) -> bytes:
    return b"\n".join(
        [purpose.encode("ascii"), canonical_json({"body": body, "key_id": key_id, "signed_at": signed_at, "alg": ALGORITHM})]
    )


# ── the key directory ────────────────────────────────────────────────────────────────────────────────────────────────────


def configured_key_dir() -> Optional[str]:
    value = os.environ.get(KEY_DIR_ENV, "").strip()
    return value or None


def _real(path: str) -> str:
    return os.path.realpath(os.path.abspath(path))


def _is_inside(inner: str, outer: str) -> bool:
    inner, outer = _real(inner), _real(outer)
    return inner == outer or inner.startswith(outer.rstrip(os.sep) + os.sep)


def _ancestor_run_dir(path: str) -> Optional[str]:
    """The nearest ancestor-or-self of `path` that holds a run (a results JSON), or None."""
    current = _real(path)
    while True:
        if os.path.exists(os.path.join(current, RUN_RESULTS_FILENAME)):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def check_key_dir_placement(key_dir: str, run_dir: Optional[str]) -> None:
    """Refuse a key directory that the run directory's writer could reach: inside the run, containing the run, or under any run."""
    if run_dir is not None:
        if _is_inside(key_dir, run_dir):
            raise ManifestSignatureError("key_dir_inside_run_directory")
        if _is_inside(run_dir, key_dir):
            raise ManifestSignatureError("run_directory_inside_key_dir")
    if _ancestor_run_dir(key_dir) is not None:
        raise ManifestSignatureError("key_dir_inside_a_run_directory")


def _check_private_mode(path: str) -> None:
    if os.name != "posix":  # pragma: no cover -- POSIX modes do not exist on Windows; the placement rules still apply
        return
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        raise ManifestSignatureError("private_key_mode_not_0600")


def _check_registry_mode(path: str) -> None:
    if os.name != "posix":  # pragma: no cover
        return
    if stat.S_IMODE(os.stat(path).st_mode) & 0o022:
        raise ManifestSignatureError("registry_writable_by_others")


def _registry_path(key_dir: str) -> str:
    return os.path.join(key_dir, REGISTRY_FILENAME)


def _private_path(key_dir: str, key_id: str) -> str:
    return os.path.join(key_dir, f"{key_id}{PRIVATE_KEY_SUFFIX}")


def _require_key_dir(run_dir: Optional[str]) -> str:
    key_dir = configured_key_dir()
    if key_dir is None:
        raise ManifestSignatureError("signing_key_dir_not_configured")
    if not os.path.isdir(key_dir):
        raise ManifestSignatureError("signing_key_dir_missing")
    check_key_dir_placement(key_dir, run_dir)
    return key_dir


def load_registry(key_dir: str) -> Dict[str, Any]:
    path = _registry_path(key_dir)
    if not os.path.isfile(path):
        raise ManifestSignatureError("registry_missing")
    _check_registry_mode(path)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            registry = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ManifestSignatureError("registry_unreadable") from exc
    keys = registry.get("keys") if isinstance(registry, dict) else None
    if not isinstance(keys, list) or not all(isinstance(k, dict) for k in keys):
        raise ManifestSignatureError("registry_malformed")
    return registry


def _write_registry(key_dir: str, registry: Dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".registry-", dir=key_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(registry, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, _registry_path(key_dir))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _raw_public(private: Ed25519PrivateKey) -> bytes:
    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id_of(public_raw: bytes) -> str:
    return "ed25519-" + hashlib.sha256(public_raw).hexdigest()[:16]


# ── administration (CLI backing) ─────────────────────────────────────────────────────────────────────────────────────────


def _new_registry() -> Dict[str, Any]:
    return {"format": "geper-trusted-signing-keys", "version": 1, "keys": []}


def _create_key(key_dir: str, registry: Dict[str, Any], now: datetime) -> str:
    private = Ed25519PrivateKey.generate()
    public_raw = _raw_public(private)
    key_id = key_id_of(public_raw)
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    path = _private_path(key_dir, key_id)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
        fh.flush()
        os.fsync(fh.fileno())
    registry["keys"].append(
        {
            "key_id": key_id,
            "algorithm": ALGORITHM,
            "public_key": base64.b64encode(public_raw).decode("ascii"),
            "status": "active",
            "valid_from": now.isoformat(),
            "valid_until": None,
            "created_at": now.isoformat(),
            "retired_at": None,
            "revoked_at": None,
            "revocation_reason": None,
            "compromised": False,
        }
    )
    return key_id


def generate_key(key_dir: str, *, now: Optional[datetime] = None) -> str:
    """Create the key directory (0700) if needed, a first ACTIVE key and the registry. Refuses when an active key exists (rotate)."""
    check_key_dir_placement(key_dir, None)
    os.makedirs(key_dir, mode=0o700, exist_ok=True)
    now = now or _now()
    registry = load_registry(key_dir) if os.path.exists(_registry_path(key_dir)) else _new_registry()
    if any(k.get("status") == "active" for k in registry["keys"]):
        raise ManifestSignatureError("active_key_exists_use_rotate")
    key_id = _create_key(key_dir, registry, now)
    _write_registry(key_dir, registry)
    return key_id


def rotate_key(key_dir: str, *, now: Optional[datetime] = None) -> Tuple[str, Optional[str]]:
    """New key active; the previous active key is RETIRED (still verifies what it signed, never signs again). Returns (new, old)."""
    check_key_dir_placement(key_dir, None)
    now = now or _now()
    registry = load_registry(key_dir)
    old: Optional[str] = None
    for entry in registry["keys"]:
        if entry.get("status") == "active":
            entry["status"] = "retired"
            entry["retired_at"] = now.isoformat()
            entry["valid_until"] = now.isoformat()
            old = entry["key_id"]
    new = _create_key(key_dir, registry, now)
    _write_registry(key_dir, registry)
    return new, old


def revoke_key(
    key_dir: str, key_id: str, *, reason: str, compromised: bool = False, now: Optional[datetime] = None
) -> None:
    """Mark a key revoked as of now. Revoking the ACTIVE key leaves no active key: signing refuses until `rotate`/`generate`."""
    check_key_dir_placement(key_dir, None)
    if not reason or not reason.strip():
        raise ManifestSignatureError("revocation_reason_required")
    now = now or _now()
    registry = load_registry(key_dir)
    for entry in registry["keys"]:
        if entry.get("key_id") == key_id:
            if entry.get("status") == "revoked":
                raise ManifestSignatureError("already_revoked")
            entry["status"] = "revoked"
            entry["revoked_at"] = now.isoformat()
            entry["revocation_reason"] = reason.strip()[:300]
            entry["compromised"] = bool(compromised)
            if entry.get("valid_until") is None:
                entry["valid_until"] = now.isoformat()
            _write_registry(key_dir, registry)
            return
    raise ManifestSignatureError("unknown_key")


# ── signing ──────────────────────────────────────────────────────────────────────────────────────────────────────────────


def require_signing_ready(run_dir: Optional[str]) -> str:
    """Preflight, with NO side effect: raises `ManifestSignatureError` unless this host can sign right now. Returns the active key id.
    A linked sign-off calls this BEFORE the clinical service is written to, so a missing key never leaves a server approval with no
    local publication."""
    key_dir = _require_key_dir(run_dir)
    registry = load_registry(key_dir)
    active = [k for k in registry["keys"] if k.get("status") == "active"]
    if len(active) != 1:
        raise ManifestSignatureError("no_single_active_key")
    key_id = str(active[0].get("key_id"))
    path = _private_path(key_dir, key_id)
    if not os.path.isfile(path):
        raise ManifestSignatureError("private_key_missing")
    _check_private_mode(path)
    _load_private(path)
    return key_id


def _load_private(path: str) -> Ed25519PrivateKey:
    try:
        with open(path, "rb") as fh:
            key = serialization.load_pem_private_key(fh.read(), password=None)
    except (OSError, ValueError, TypeError) as exc:
        raise ManifestSignatureError("private_key_unreadable") from exc
    if not isinstance(key, Ed25519PrivateKey):
        raise ManifestSignatureError("private_key_wrong_type")
    return key


def sign_body(purpose: str, body: Dict[str, Any], run_dir: Optional[str], *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The signature block for `body` (a JSON object WITHOUT a `signature` key), made with the single ACTIVE key."""
    key_id = require_signing_ready(run_dir)
    key_dir = _require_key_dir(run_dir)
    private = _load_private(_private_path(key_dir, key_id))
    registry = load_registry(key_dir)
    entry = next(k for k in registry["keys"] if k.get("key_id") == key_id)
    if base64.b64decode(entry["public_key"]) != _raw_public(private):
        raise ManifestSignatureError("private_key_does_not_match_registry")
    signed_at = (now or _now()).isoformat()
    signature = private.sign(_payload(purpose, body, key_id, signed_at))
    return {
        "algorithm": ALGORITHM,
        "key_id": key_id,
        "signed_at": signed_at,
        "signature": base64.b64encode(signature).decode("ascii"),
    }


def sign_manifest(manifest: Dict[str, Any], run_dir: Optional[str], *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """`manifest` plus its `signature` block. Refuses (before anything is written by the caller) when this host cannot sign."""
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return {**body, "signature": sign_body(PURPOSE_MANIFEST, body, run_dir, now=now)}


# ── verification ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def verify_body(purpose: str, body_with_signature: Any, run_dir: Optional[str]) -> SignatureCheck:
    """Verify the `signature` block of a JSON object against the trusted-keys registry. Raises `ManifestSignatureError`."""
    if not isinstance(body_with_signature, dict):
        raise ManifestSignatureError("not_an_object")
    sig = body_with_signature.get("signature")
    if not isinstance(sig, dict):
        raise ManifestSignatureError("unsigned")
    body = {k: v for k, v in body_with_signature.items() if k != "signature"}
    key_id, signed_at, algorithm, encoded = (sig.get(k) for k in ("key_id", "signed_at", "algorithm", "signature"))
    if algorithm != ALGORITHM or not all(isinstance(x, str) and x for x in (key_id, signed_at, encoded)):
        raise ManifestSignatureError("signature_malformed")
    assert isinstance(key_id, str) and isinstance(signed_at, str) and isinstance(encoded, str)
    key_dir = _require_key_dir(run_dir)
    registry = load_registry(key_dir)
    entry = next((k for k in registry["keys"] if k.get("key_id") == key_id), None)
    if entry is None:
        raise ManifestSignatureError("unknown_key")
    try:
        public = Ed25519PublicKey.from_public_bytes(base64.b64decode(str(entry.get("public_key"))))
        signature = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ManifestSignatureError("signature_malformed") from exc
    if key_id_of(base64.b64decode(str(entry["public_key"]))) != key_id:
        raise ManifestSignatureError("registry_key_id_mismatch")
    try:
        public.verify(signature, _payload(purpose, body, key_id, signed_at))
    except InvalidSignature as exc:
        raise ManifestSignatureError("signature_invalid") from exc

    # The signature is genuine. Now: was this key allowed to sign at that time, and is it still trusted?
    signed = _parse_time(signed_at, "signed_at")
    status = str(entry.get("status"))
    warnings: List[str] = []
    valid_from = entry.get("valid_from")
    if valid_from is not None and signed < _parse_time(valid_from, "valid_from"):
        raise ManifestSignatureError("signed_before_key_valid")
    if status == "revoked":
        if entry.get("compromised"):
            raise ManifestSignatureError("key_revoked_as_compromised")
        revoked_at = entry.get("revoked_at")
        if revoked_at is None or signed >= _parse_time(revoked_at, "revoked_at"):
            raise ManifestSignatureError("key_revoked")
        warnings.append(
            f"signed with key {key_id}, which was revoked at {revoked_at}; this record claims to have been signed before then "
            "(the signing time is written by the signer)"
        )
    elif status == "retired":
        retired_at = entry.get("retired_at")
        if retired_at is not None and signed > _parse_time(retired_at, "retired_at"):
            raise ManifestSignatureError("signed_after_key_retired")
    elif status != "active":
        raise ManifestSignatureError("key_status_unknown")
    return SignatureCheck(key_id=key_id, signed_at=signed_at, key_status=status, warnings=tuple(warnings))


def verify_manifest(manifest: Any, run_dir: Optional[str]) -> SignatureCheck:
    """THE gate every reader of a manifest calls before believing any hash in it."""
    return verify_body(PURPOSE_MANIFEST, manifest, run_dir)


def verify_manifest_file(run_dir: str, filename: str = "geper_signoff_manifest.json") -> SignatureCheck:
    path = os.path.join(run_dir, filename)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
    except OSError as exc:
        raise ManifestSignatureError("manifest_unreadable") from exc
    except ValueError as exc:
        raise ManifestSignatureError("manifest_unparseable") from exc
    return verify_manifest(manifest, run_dir)
