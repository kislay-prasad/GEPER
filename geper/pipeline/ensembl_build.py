"""
PIPE-07: refuse an Ensembl REST answer that says it is for a different genome build than the one asked for.

`pipeline/sequence_context.py` (`/sequence/region`) and `pipeline/models/mmsplice/service.py` (`/overlap/region`) choose the build
with a `coord_system_version` query parameter on the main REST host. The register suspected the host might ignore it, which would
silently place GRCh38 data on GRCh37 coordinates. Measured against the real service (see
`tests/test_pipe07_ensembl_build_selection_live.py`) the parameter IS honoured on both routes, so the suspicion was not
reproduced; this module is the guard that makes the claim self-checking instead of an assumption:

  * a `/sequence/region` answer carries `"id": "chromosome:<assembly>:<chrom>:<start>:<end>:<strand>"`;
  * every `/overlap/region` feature carries `"assembly_name"`.

When either names a build, and it is not the build that was requested, the answer is REFUSED (an error, never a silent use).
When the answer names no build (a response shape without those fields) nothing can be checked and it is accepted as before: the
guard never invents a refusal, and never claims a verification it could not make. No clinical logic is involved.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional, Set

from pipeline.assembly_validator import canonical_assembly
from utils.exceptions import ExternalAPIError, SequenceGenerationError

_SEQUENCE_ID = re.compile(r"^[A-Za-z_]+:(?P<assembly>[^:]+):[^:]+:\d+:\d+:-?\d+$")


class EnsemblBuildMismatchError(SequenceGenerationError, ExternalAPIError):
    """Ensembl answered for a different genome build than the one requested. A `SequenceGenerationError` for the sequence
    route and an `ExternalAPIError` for the annotation route, so each caller's existing handling applies."""


def build_named_by_sequence_payload(payload: Any) -> Optional[str]:
    """The canonical build ("GRCh37" / "GRCh38") a `/sequence/region` entry says it is for, or None when it names none."""
    if not isinstance(payload, dict):
        return None
    identifier = payload.get("id")
    if not isinstance(identifier, str):
        return None
    match = _SEQUENCE_ID.match(identifier.strip())
    return canonical_assembly(match.group("assembly")) if match else None


def builds_named_by_features(features: Any) -> Set[str]:
    """The canonical builds named by `/overlap/region` features' `assembly_name` (empty when none names one)."""
    found: Set[str] = set()
    if isinstance(features, list):
        for feature in features:
            name = feature.get("assembly_name") if isinstance(feature, dict) else None
            canonical = canonical_assembly(name) if isinstance(name, str) else None
            if canonical:
                found.add(canonical)
    return found


def _expected(requested: Optional[str]) -> Optional[str]:
    return canonical_assembly(requested)


def require_sequence_build(payload: Any, requested: Optional[str], region: str) -> None:
    """Raise `EnsemblBuildMismatchError` if the `/sequence/region` answer names a build other than `requested`."""
    expected = _expected(requested)
    named = build_named_by_sequence_payload(payload)
    if expected and named and named != expected:
        raise EnsemblBuildMismatchError(
            f"Ensembl returned reference sequence for {named} although {expected} was requested for region '{region}'; "
            "the sequence was NOT used."
        )


def require_feature_build(features: Iterable[Any], requested: Optional[str], region: str) -> None:
    """Raise `EnsemblBuildMismatchError` if any `/overlap/region` feature names a build other than `requested`."""
    expected = _expected(requested)
    named = builds_named_by_features(list(features) if not isinstance(features, list) else features)
    if expected and named and named != {expected}:
        raise EnsemblBuildMismatchError(
            f"Ensembl returned exon annotation for {sorted(named)} although {expected} was requested for region '{region}'; "
            "the annotation was NOT used."
        )
