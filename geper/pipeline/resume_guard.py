"""
pipeline/resume_guard.py
────────────────────────
WHAT A CHECKPOINT MAY BE RESUMED FROM, AND WHAT MAY NEVER BE OVERWRITTEN (PIPE-01, PIPE-02, PIPE-03).

THE DEFECTS THIS CLOSES (all reproduced from the code paths before the change):
  * PIPE-01: `run(resume=True)` merged EVERY variant of an existing `geper_results.json` into the new run without checking
    that the file came from the same input. The default output directory is a fixed path, so two consecutive runs on two
    different patients' VCFs produced a second report that carried the first patient's variants.
  * PIPE-02: resume matched variants by the ORIGINAL VCF coordinates on one side and the NORMALISED coordinates stored in
    the file on the other, so every trimmed or left-shifted indel was processed again and appended a second time.
  * PIPE-03: a re-run replaced a signed-off (reviewed / overridden) document with a draft, in place, with no backup.

THE RULES (all pure functions, no torch, no network, so they are testable anywhere):
  1. Every document the pipeline writes carries a `run_fingerprint`: the SHA-256 of the VCF bytes, the resolved assembly and
     the VCF's sample columns.
  2. A document is reused only if it is readable, still a `draft`, and its fingerprint equals this run's. A document with no
     fingerprint (written before this guard) cannot be verified and is NOT reused.
  3. Reused variants are matched on the ORIGINAL coordinates (the normalisation record keeps them) and only variants that are
     present in THIS run's VCF are carried over.
  4. A document that is not reused is never overwritten silently: a `reviewed`/`overridden` document stops the run with a clear
     error; a draft or unreadable file is MOVED aside (`geper_results.superseded-<UTC>.json`) so no work is lost.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

VariantKey = Tuple[str, int, str, str]

_CHUNK = 1024 * 1024


class ReviewedDocumentError(RuntimeError):
    """The output directory already holds a document that a person has reviewed; the pipeline must not replace it."""


def sha256_of_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_fingerprint(vcf_path: str, assembly: Optional[str], samples: Optional[Iterable[str]]) -> Dict[str, Any]:
    """The identity of THIS run's input. Hashing the bytes (not the path) is what separates two patients' files that
    share a name or a directory."""
    return {
        "vcf_sha256": sha256_of_file(vcf_path),
        "assembly": assembly,
        "vcf_samples": list(samples or []),
    }


def original_key_of_result(variant_result: Dict[str, Any]) -> VariantKey:
    """The key of a SAVED variant result in the coordinates the VCF used (PIPE-02). A saved result stores the normalised
    variant under `variant` and the original coordinates inside its normalisation record; fall back to `variant` itself when
    normalisation did not run."""
    variant = variant_result.get("variant") or {}
    normalized = (variant_result.get("normalization") or {}).get("normalized") or {}
    return (
        variant.get("chrom"),
        normalized.get("original_pos", variant.get("pos")),
        normalized.get("original_ref", variant.get("ref")),
        normalized.get("original_alt", variant.get("alt")),
    )


def checkpoint_verdict(prior_document: Any, fingerprint: Dict[str, Any]) -> Tuple[str, str]:
    """('reuse' | 'refuse_reviewed' | 'supersede', reason)."""
    if not isinstance(prior_document, dict):
        return "supersede", "the existing file is not a GEPER results document"
    status = prior_document.get("review_status", "draft")
    if status != "draft":
        return "refuse_reviewed", f"the existing document has review_status={status!r}"
    prior = prior_document.get("run_fingerprint")
    if not isinstance(prior, dict):
        return "supersede", "the existing document carries no input fingerprint, so it cannot be tied to this input"
    for key in ("vcf_sha256", "assembly", "vcf_samples"):
        if prior.get(key) != fingerprint.get(key):
            return "supersede", f"the existing document was produced from a different input ({key} differs)"
    return "reuse", "same input"


def reusable_results(prior_document: Dict[str, Any], current_keys: Set[VariantKey]) -> Tuple[List[Dict[str, Any]], int]:
    """(results whose original key is in this run's VCF, number of prior results left behind). A prior result for a variant
    this run will not process (a smaller --max-variants, say) is left behind rather than merged in."""
    keep: List[Dict[str, Any]] = []
    dropped = 0
    seen: Set[VariantKey] = set()
    for result in prior_document.get("variants", []) or []:
        key = original_key_of_result(result)
        if key in current_keys and key not in seen:
            keep.append(result)
            seen.add(key)
        else:
            dropped += 1
    return keep, dropped


def supersede(path: str, now: Optional[datetime] = None) -> str:
    """Move `path` aside (atomic rename in the same directory) and return the new name. Nothing is deleted."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    base, ext = os.path.splitext(path)
    target = f"{base}.superseded-{stamp}{ext}"
    counter = 1
    while os.path.exists(target):
        target = f"{base}.superseded-{stamp}-{counter}{ext}"
        counter += 1
    os.replace(path, target)
    return target


def load_prior(path: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(document, None) or (None, why it could not be read)."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh), None
    except (OSError, ValueError) as exc:
        return None, str(exc)


def atomic_write_text(path: str, text: str) -> None:
    """Write `text` so a crash leaves either the previous file or the complete new one, never a truncated file (PIPE-03)."""
    directory = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(directory, f".{os.path.basename(path)}.tmp-{os.getpid()}")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
