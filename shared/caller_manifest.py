"""Variant-caller completion MANIFEST (schema ``geper-caller-manifest/1``).

A bare "the caller completed" flag is a claim, not evidence: nothing ties it to a run, a sample, a reference or a file. The
negative-result pathway therefore accepts a MANIFEST that the caller stage wrote next to its output VCF, and re-derives every
checkable fact from the files themselves. A self-declared completion flag is never sufficient.

What the manifest carries (all required unless marked optional)
  schema_version      ``geper-caller-manifest/1``
  run_id, sample_id   identity of the run and of the sample the caller was run for
  caller              name, version, ``binary_sha256`` (identity of the executable that produced the calls)
  reference           ``fasta_name``, ``fasta_sha256``, ``fai_sha256``, ``contig_count``, ``total_length``; optional ``assembly``
  input               alignment provenance: ``alignment_name``, ``alignment_size_bytes``, ``alignment_header_sha256``
  execution           ``command`` (argv list), ``started_at``, ``finished_at``, ``exit_code``
  completion          ``status`` == "completed", ``completed_at``
  output              ``vcf_name``, ``vcf_sha256``, ``vcf_size_bytes``, ``record_count``
  upstream            optional: the complete manifest this one was DERIVED from (see `derive_manifest`)
  integrity           ``digest_sha256`` over the canonical body; optional ``signature_hmac_sha256``

What validation proves, and what it does not
  * It proves that the manifest is internally consistent, matches the VCF bytes (checksum, size, record count, the sample
    named in the VCF header), the expected sample, the expected run and, where the files are available, the reference.
  * ``digest_sha256`` detects accidental damage and naive editing. It does NOT stop someone who edits the body and recomputes
    the digest. Tamper resistance needs ``signature_hmac_sha256``: set ``GEPER_CALLER_MANIFEST_HMAC_KEY`` where manifests are
    produced and verified (a verifier that has a key REQUIRES a valid signature: an unsigned manifest is refused);
    set ``GEPER_CALLER_MANIFEST_REQUIRE_SIGNATURE=true`` to require a signature even where no key is configured (then every
    manifest is refused until a key exists). Whether a signing
    key is required in production is a security-owner decision (docs/FOUNDER_ENGINEERING_DECISIONS.md, D2).
  * It does not prove the caller made the *right* calls, only that this caller ran to completion and wrote this exact file.

Pure functions; no network. Every refusal is a reason code in ``ManifestVerdict.reasons``; nothing is repaired or defaulted.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import socket
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

SCHEMA_VERSION = "geper-caller-manifest/1"
MANIFEST_FILENAME = "caller_manifest.json"
ENV_HMAC_KEY = "GEPER_CALLER_MANIFEST_HMAC_KEY"
ENV_REQUIRE_SIGNATURE = "GEPER_CALLER_MANIFEST_REQUIRE_SIGNATURE"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MAX_UPSTREAM_DEPTH = 4


# ── small helpers ─────────────────────────────────────────────────────────────


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def count_vcf_records(path: str) -> int:
    """Records (non-header lines) of an uncompressed or gzip VCF. Raises OSError/ValueError on unreadable input."""
    import gzip

    opener = gzip.open if str(path).endswith((".gz", ".bgz")) else open
    n = 0
    with opener(path, "rt", encoding="utf-8") as fh:  # type: ignore[operator]
        for line in fh:
            if line.strip() and not line.startswith("#"):
                n += 1
    return n


def vcf_header_samples(path: str) -> List[str]:
    """Sample names from the ``#CHROM`` line of the VCF at `path` (empty list when there is none)."""
    import gzip

    opener = gzip.open if str(path).endswith((".gz", ".bgz")) else open
    with opener(path, "rt", encoding="utf-8") as fh:  # type: ignore[operator]
        for line in fh:
            if line.startswith("#CHROM"):
                cols = line.rstrip("\n").split("\t")
                return cols[9:] if len(cols) > 9 else []
            if not line.startswith("#"):
                break
    return []


def _canonical(body: Mapping[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _hmac_key() -> Optional[bytes]:
    raw = os.environ.get(ENV_HMAC_KEY)
    return raw.encode("utf-8") if raw else None


def signature_required() -> bool:
    return os.environ.get(ENV_REQUIRE_SIGNATURE, "").strip().lower() in ("1", "true", "yes", "on")


def _body_of(manifest: Mapping[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in manifest.items() if k != "integrity"}


def seal(body: Mapping[str, Any]) -> Dict[str, Any]:
    """Attach ``integrity`` (digest, and an HMAC signature when a key is configured) to a manifest body."""
    body = dict(body)
    body.pop("integrity", None)
    payload = _canonical(body)
    integrity: Dict[str, Any] = {"digest_sha256": hashlib.sha256(payload).hexdigest()}
    key = _hmac_key()
    if key:
        integrity["signature_hmac_sha256"] = hmac.new(key, payload, hashlib.sha256).hexdigest()
    return {**body, "integrity": integrity}


# ── building ──────────────────────────────────────────────────────────────────


def _reference_block(reference_fasta: str, assembly: Optional[str]) -> Dict[str, Any]:
    fai = reference_fasta + ".fai"
    contigs = 0
    total = 0
    if os.path.isfile(fai):
        for line in Path(fai).read_text().splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1].isdigit():
                contigs += 1
                total += int(parts[1])
    block: Dict[str, Any] = {
        "fasta_name": os.path.basename(reference_fasta),
        "fasta_sha256": sha256_file(reference_fasta),
        "fai_sha256": sha256_file(fai) if os.path.isfile(fai) else "",
        "contig_count": contigs,
        "total_length": total,
    }
    if assembly:
        block["assembly"] = assembly
    return block


def build_manifest(
    *,
    run_id: str,
    sample_id: str,
    caller_name: str,
    caller_version: str,
    caller_binary_path: Optional[str],
    reference_fasta: str,
    alignment_path: str,
    alignment_header_sha256: str,
    command: Sequence[str],
    started_at: str,
    finished_at: str,
    exit_code: int,
    vcf_path: str,
    assembly: Optional[str] = None,
) -> Dict[str, Any]:
    """Build and seal a manifest from the files as they are NOW. Raises when a file it must describe is unreadable: a manifest
    is never written for output that cannot be hashed."""
    binary_sha = ""
    if caller_binary_path and os.path.isfile(caller_binary_path):
        binary_sha = sha256_file(caller_binary_path)
    body = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "sample_id": sample_id,
        "caller": {"name": caller_name, "version": caller_version, "binary_sha256": binary_sha},
        "reference": _reference_block(reference_fasta, assembly),
        "input": {
            "alignment_name": os.path.basename(alignment_path),
            "alignment_size_bytes": os.path.getsize(alignment_path),
            "alignment_header_sha256": alignment_header_sha256,
        },
        "execution": {
            "command": [str(c) for c in command],
            "started_at": started_at,
            "finished_at": finished_at,
            "exit_code": int(exit_code),
            "host": socket.gethostname(),
        },
        "completion": {"status": "completed", "completed_at": _utc_now()},
        "output": {
            "vcf_name": os.path.basename(vcf_path),
            "vcf_sha256": sha256_file(vcf_path),
            "vcf_size_bytes": os.path.getsize(vcf_path),
            "record_count": count_vcf_records(vcf_path),
        },
    }
    return seal(body)


def derive_manifest(
    upstream: Mapping[str, Any], derived_vcf_path: str, *, derivation: str, produced_by: str, assembly: Optional[str] = None
) -> Dict[str, Any]:
    """A manifest for a VCF DERIVED from the caller's VCF by a deterministic, content-preserving step (e.g. adding the
    ``##reference`` header so the engine can read the build). The upstream manifest is embedded UNCHANGED, so its own digest and
    signature still verify, and the new output is bound to it by checksum. The caller must have verified `upstream` first;
    `validate_manifest` re-verifies the whole chain."""
    base = {
        "schema_version": SCHEMA_VERSION,
        "run_id": upstream.get("run_id"),
        "sample_id": upstream.get("sample_id"),
        "caller": upstream.get("caller"),
        "reference": {**(upstream.get("reference") or {}), **({"assembly": assembly} if assembly else {})},
        "input": upstream.get("input"),
        "execution": upstream.get("execution"),
        "completion": upstream.get("completion"),
        "output": {
            "vcf_name": os.path.basename(derived_vcf_path),
            "vcf_sha256": sha256_file(derived_vcf_path),
            "vcf_size_bytes": os.path.getsize(derived_vcf_path),
            "record_count": count_vcf_records(derived_vcf_path),
        },
        "derivation": {
            "step": derivation,
            "produced_by": produced_by,
            "derived_from_vcf_sha256": (upstream.get("output") or {}).get("vcf_sha256"),
            "derived_at": _utc_now(),
        },
        "upstream": dict(upstream),
    }
    return seal(base)


def write_manifest(manifest: Mapping[str, Any], path: str) -> str:
    tmp = f"{path}.tmp"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return path


def load_manifest(path: str) -> Optional[Dict[str, Any]]:
    """The manifest at `path`, or None when absent/unreadable/not a JSON object (never raises)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ── validation ────────────────────────────────────────────────────────────────


@dataclass
class ManifestVerdict:
    valid: bool
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    summary: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"valid": self.valid, "reasons": list(self.reasons), "warnings": list(self.warnings), "summary": self.summary}


_REQUIRED = {
    "run_id": str,
    "sample_id": str,
    "caller": dict,
    "reference": dict,
    "input": dict,
    "execution": dict,
    "completion": dict,
    "output": dict,
    "integrity": dict,
}
_REQUIRED_NESTED = {
    "caller": ("name", "version", "binary_sha256"),
    "reference": ("fasta_name", "fasta_sha256", "contig_count", "total_length"),
    "input": ("alignment_name", "alignment_size_bytes", "alignment_header_sha256"),
    "execution": ("command", "started_at", "finished_at", "exit_code"),
    "completion": ("status", "completed_at"),
    "output": ("vcf_name", "vcf_sha256", "vcf_size_bytes", "record_count"),
}


def _parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _check_structure(m: Mapping[str, Any], reasons: List[str]) -> bool:
    ok = True
    for key, typ in _REQUIRED.items():
        v = m.get(key)
        if not isinstance(v, typ) or (typ is str and not v.strip()):
            reasons.append(f"field_missing_or_invalid:{key}")
            ok = False
    if not ok:
        return False
    for key, names in _REQUIRED_NESTED.items():
        block = m[key]
        for name in names:
            if name not in block:
                reasons.append(f"field_missing:{key}.{name}")
                ok = False
    if not ok:
        return False
    if m["caller"].get("name") in (None, "") or m["caller"].get("version") in (None, ""):
        reasons.append("caller_identity_incomplete")
        ok = False
    if not _SHA256.match(str(m["output"].get("vcf_sha256", ""))):
        reasons.append("output_checksum_missing_or_malformed")
        ok = False
    if not _SHA256.match(str(m["reference"].get("fasta_sha256", ""))):
        reasons.append("reference_checksum_missing_or_malformed")
        ok = False
    rc = m["output"].get("record_count")
    if not isinstance(rc, int) or isinstance(rc, bool) or rc < 0:
        reasons.append("output_record_count_invalid")
        ok = False
    sz = m["output"].get("vcf_size_bytes")
    if not isinstance(sz, int) or isinstance(sz, bool) or sz <= 0:
        reasons.append("output_size_invalid")
        ok = False
    return ok


def _check_completion(m: Mapping[str, Any], reasons: List[str]) -> None:
    comp, ex = m["completion"], m["execution"]
    if comp.get("status") != "completed":
        reasons.append("execution_not_completed")
    code = ex.get("exit_code")
    if not isinstance(code, int) or isinstance(code, bool) or code != 0:
        reasons.append("execution_exit_code_nonzero")
    started, finished, done = _parse_ts(ex.get("started_at")), _parse_ts(ex.get("finished_at")), _parse_ts(comp.get("completed_at"))
    if started is None or finished is None or done is None:
        reasons.append("execution_timestamps_invalid")
    elif not (started <= finished <= done):
        reasons.append("execution_timestamps_out_of_order")


def _check_integrity(m: Mapping[str, Any], reasons: List[str], warnings: List[str], *, require_signature: bool) -> None:
    payload = _canonical(_body_of(m))
    integ = m["integrity"]
    digest = integ.get("digest_sha256")
    if not isinstance(digest, str) or not hmac.compare_digest(digest, hashlib.sha256(payload).hexdigest()):
        reasons.append("integrity_digest_mismatch")
        return
    sig = integ.get("signature_hmac_sha256")
    key = _hmac_key()
    if isinstance(sig, str) and sig:
        if key is None:
            warnings.append("signature_present_but_no_key_configured_to_verify")
            if require_signature:
                reasons.append("signature_unverifiable_no_key")
        elif not hmac.compare_digest(sig, hmac.new(key, payload, hashlib.sha256).hexdigest()):
            reasons.append("integrity_signature_invalid")
    elif require_signature or key is not None:
        # With a signing key configured, signing is in use: an UNSIGNED manifest must not pass, or a forger would simply omit the
        # signature.
        reasons.append("signature_required_but_missing")


def validate_manifest(
    manifest: Any,
    *,
    vcf_path: Optional[str],
    expected_sample_id: Optional[str] = None,
    expected_run_id: Optional[str] = None,
    reference_fasta: Optional[str] = None,
    expected_assembly: Optional[str] = None,
    require_signature: Optional[bool] = None,
    _depth: int = 0,
) -> ManifestVerdict:
    """Validate `manifest` against the actual files. ``valid`` is True only when no reason was raised. The caller states what it
    expects (sample, run, reference file, assembly); an expectation that is not supplied is not checked and the verdict's
    ``summary['unchecked']`` lists it, so a reader can see what the verdict does NOT cover."""
    reasons: List[str] = []
    warnings: List[str] = []
    unchecked: List[str] = []
    if manifest is None:
        return ManifestVerdict(False, ["manifest_missing"])
    if not isinstance(manifest, Mapping):
        return ManifestVerdict(False, ["manifest_not_an_object"])
    if manifest.get("schema_version") != SCHEMA_VERSION:
        return ManifestVerdict(False, [f"schema_version_unsupported:{manifest.get('schema_version')!r}"])
    if not _check_structure(manifest, reasons):
        return ManifestVerdict(False, reasons)
    req_sig = signature_required() if require_signature is None else require_signature
    _check_integrity(manifest, reasons, warnings, require_signature=req_sig)
    _check_completion(manifest, reasons)

    # identity
    if expected_sample_id is None:
        unchecked.append("sample_id")
    elif manifest["sample_id"] != expected_sample_id:
        reasons.append("sample_mismatch")
    if expected_run_id is None:
        unchecked.append("run_id")
    elif manifest["run_id"] != expected_run_id:
        reasons.append("run_mismatch")
    ref = manifest["reference"]
    if reference_fasta is None:
        unchecked.append("reference_fasta")
    elif not os.path.isfile(reference_fasta):
        reasons.append("reference_file_missing")
    elif sha256_file(reference_fasta) != ref.get("fasta_sha256"):
        reasons.append("reference_mismatch")
    if expected_assembly is not None:
        if ref.get("assembly") is None:
            unchecked.append("assembly")
        elif ref.get("assembly") != expected_assembly:
            reasons.append("assembly_mismatch")

    # the output file
    out = manifest["output"]
    if vcf_path is None or not os.path.isfile(vcf_path):
        reasons.append("vcf_missing")
    else:
        if os.path.getsize(vcf_path) != out["vcf_size_bytes"]:
            reasons.append("vcf_size_mismatch")
        if sha256_file(vcf_path) != out["vcf_sha256"]:
            reasons.append("vcf_checksum_mismatch")
        else:
            try:
                if count_vcf_records(vcf_path) != out["record_count"]:
                    reasons.append("vcf_record_count_mismatch")
                samples = vcf_header_samples(vcf_path)
                if samples != [manifest["sample_id"]]:
                    reasons.append("vcf_sample_mismatch")
            except (OSError, EOFError, ValueError, zlib.error):  # UnicodeDecodeError is a ValueError
                reasons.append("vcf_unreadable")

    # derived manifests: the whole chain must verify, and the link must be exact
    upstream = manifest.get("upstream")
    if upstream is not None:
        derivation = manifest.get("derivation")
        if _depth >= _MAX_UPSTREAM_DEPTH:
            reasons.append("upstream_chain_too_deep")
        elif not isinstance(derivation, Mapping) or not isinstance(upstream, Mapping):
            reasons.append("derivation_record_missing")
        else:
            if derivation.get("derived_from_vcf_sha256") != (upstream.get("output") or {}).get("vcf_sha256"):
                reasons.append("upstream_link_mismatch")
            for key in ("run_id", "sample_id"):
                if upstream.get(key) != manifest.get(key):
                    reasons.append(f"upstream_{key}_mismatch")
            up = validate_manifest(
                upstream,
                vcf_path=None,  # the upstream file is not necessarily here; its identity is the checksum link above
                expected_sample_id=expected_sample_id,
                expected_run_id=expected_run_id,
                reference_fasta=reference_fasta,
                require_signature=req_sig,
                _depth=_depth + 1,
            )
            reasons.extend(f"upstream:{r}" for r in up.reasons if r != "vcf_missing")
            warnings.extend(f"upstream:{w}" for w in up.warnings)
    elif "derivation" in manifest:
        reasons.append("derivation_without_upstream")

    summary = {
        "schema_version": manifest.get("schema_version"),
        "run_id": manifest.get("run_id"),
        "sample_id": manifest.get("sample_id"),
        "caller": {k: manifest["caller"].get(k) for k in ("name", "version")},
        "output_vcf_sha256": out.get("vcf_sha256"),
        "record_count": out.get("record_count"),
        "completed_at": manifest["completion"].get("completed_at"),
        "signed": bool(manifest["integrity"].get("signature_hmac_sha256")),
        "unchecked": unchecked,
    }
    return ManifestVerdict(not reasons, reasons, warnings, summary)
