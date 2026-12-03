"""
bridge/assembly_identity.py
───────────────────────────
Establishes, and then declares in the VCF header, the genome build of a combined-workflow run.

Why this exists: Kim's freeBayes VCF carries no ``##assembly=`` line, and the clinical worker's `validate_vcf_build`
accepts only a literal ``##assembly=`` header. Before this module the operator had to hand-edit the VCF (found in the
backend E2E run), or the build was silently left unset.

Contract (the bridge never assumes a build):
  * Evidence is collected from every source that can name a build: the operator's explicit ``--assembly``, Kim's
    ``detected_genome_build`` checkpoint field, the reference FASTA's own contig lengths (chr1 length is
    build-specific), and any ``##assembly=`` line already in the VCF.
  * An unrecognised spelling is refused, never guessed.
  * Two sources that name different builds are refused as a conflict, never resolved by precedence.
  * No source naming a build at all is refused, never defaulted. (A mitochondrial-only reference cannot establish a
    build by itself -- rCRS is identical in GRCh37 and GRCh38 -- so the operator must declare it.)
  * The pipeline is GRCh38-only: any verified build other than GRCh38 is refused.
  * ``##assembly=GRCh38`` is written only after the checks above pass, to a COPY of the VCF; Kim's own output is
    never modified.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

SUPPORTED_BUILD = "GRCh38"

# One canonical spelling per build; mirrors GEPER's `canonical_assembly` / the clinical `ASSEMBLY_CANONICAL`.
_CANONICAL = {
    "grch38": "GRCh38",
    "hg38": "GRCh38",
    "b38": "GRCh38",
    "grch37": "GRCh37",
    "hg19": "GRCh37",
    "b37": "GRCh37",
}

# chr1 length is the one contig length that tells the two builds apart.
_CHR1_LENGTH_BUILD = {248956422: "GRCh38", 249250621: "GRCh37"}
_CHR1_NAMES = ("chr1", "1")
_MT_NAMES = {"MT", "M", "CHRM", "CHRMT", "NC_012920.1"}


class AssemblyIdentityError(Exception):
    """Raised when the build is missing, unknown, conflicting or unsupported. Carries a plain message."""


def canonical_build(value: str, source: str) -> str:
    key = (value or "").strip().lower()
    build = _CANONICAL.get(key)
    if build is None:
        raise AssemblyIdentityError(
            f"Unknown genome build {value!r} from {source}. Recognised spellings: GRCh38/hg38/b38, GRCh37/hg19/b37."
        )
    return build


def fasta_contig_lengths(fasta_path: str) -> Optional[Dict[str, int]]:
    """Contig name -> length from the FASTA's `.fai` if present, else a scan. None if the file cannot be read."""
    path = Path(fasta_path)
    fai = Path(str(path) + ".fai")
    lengths: Dict[str, int] = {}
    try:
        if fai.exists():
            for line in fai.read_text().splitlines():
                fields = line.split("\t")
                if len(fields) >= 2:
                    lengths[fields[0]] = int(fields[1])
            if lengths:
                return lengths
        if not path.is_file():
            return None
        opener = gzip.open if path.suffix == ".gz" else open
        name: Optional[str] = None
        count = 0
        with opener(path, "rt") as handle:  # type: ignore[operator]
            for raw in handle:
                if raw.startswith(">"):
                    if name is not None:
                        lengths[name] = count
                    name, count = raw[1:].split()[0], 0
                else:
                    count += len(raw.strip())
        if name is not None:
            lengths[name] = count
    except (OSError, ValueError):
        return None
    return lengths or None


def build_from_fasta(lengths: Optional[Dict[str, int]]) -> Optional[str]:
    """The build named by chr1's length; None when there is no chr1. An unrecognised chr1 length is refused."""
    if not lengths:
        return None
    for name in _CHR1_NAMES:
        if name in lengths:
            build = _CHR1_LENGTH_BUILD.get(lengths[name])
            if build is None:
                raise AssemblyIdentityError(
                    f"Reference FASTA chr1 length {lengths[name]} matches neither GRCh37 nor GRCh38; "
                    "the build cannot be verified and this pipeline supports GRCh38 only."
                )
            return build
    return None


def is_mitochondrial_only(lengths: Optional[Dict[str, int]]) -> bool:
    return bool(lengths) and all(name.upper() in _MT_NAMES for name in lengths)


def _open_text(path: str):
    return gzip.open(path, "rt") if str(path).endswith(".gz") else open(path, "rt")


def vcf_header_lines(vcf_path: str) -> List[str]:
    lines: List[str] = []
    with _open_text(vcf_path) as handle:
        for raw in handle:
            if not raw.startswith("#"):
                break
            lines.append(raw.rstrip("\n"))
    return lines


def build_declared_in_vcf(header: List[str]) -> Optional[str]:
    """The build named by the VCF's own `##assembly=` line(s); conflicting lines are refused."""
    builds = {
        canonical_build(line.split("=", 1)[1], "the VCF's ##assembly header")
        for line in header
        if line.lower().startswith("##assembly=")
    }
    if len(builds) > 1:
        raise AssemblyIdentityError(f"The VCF's ##assembly header lines name different builds: {sorted(builds)}.")
    return next(iter(builds), None)


@dataclass
class AssemblyIdentity:
    build: str
    evidence: Dict[str, str] = field(default_factory=dict)
    verification: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "build": self.build,
            "evidence": dict(self.evidence),
            "verification": self.verification,
            "supported_build": SUPPORTED_BUILD,
        }


def resolve_assembly_identity(
    declared: Optional[str],
    kim_detected: Optional[str],
    reference_fasta: Optional[str],
    vcf_path: str,
) -> AssemblyIdentity:
    evidence: Dict[str, str] = {}
    if declared:
        evidence["operator_declared"] = canonical_build(declared, "--assembly")
    if kim_detected:
        evidence["kim_detected"] = canonical_build(kim_detected, "Kim's detected_genome_build")

    lengths = fasta_contig_lengths(reference_fasta) if reference_fasta else None
    fasta_build = build_from_fasta(lengths)
    if fasta_build:
        evidence["reference_fasta_chr1_length"] = fasta_build

    vcf_build = build_declared_in_vcf(vcf_header_lines(vcf_path))
    if vcf_build:
        evidence["vcf_assembly_header"] = vcf_build

    named = set(evidence.values())
    if len(named) > 1:
        raise AssemblyIdentityError(f"Conflicting genome build evidence, refusing to pick one: {evidence}.")
    if not named:
        hint = (
            " The reference is mitochondrial-only (rCRS is identical in GRCh37 and GRCh38), so it cannot establish a "
            "build by itself."
            if is_mitochondrial_only(lengths)
            else ""
        )
        raise AssemblyIdentityError(
            "No genome build could be established: no --assembly was given, Kim detected none, the reference FASTA "
            f"has no recognisable chr1 and the VCF declares none.{hint} Pass --assembly GRCh38 to declare it."
        )
    (build,) = named
    if build != SUPPORTED_BUILD:
        raise AssemblyIdentityError(
            f"Verified genome build is {build}, but this pipeline supports {SUPPORTED_BUILD} only (evidence: "
            f"{evidence})."
        )

    independent = [k for k in evidence if k != "operator_declared"]
    if independent:
        verification = f"{SUPPORTED_BUILD} confirmed by independent evidence ({', '.join(sorted(independent))})."
    elif is_mitochondrial_only(lengths):
        verification = (
            "Operator-declared only: the mitochondrial-only reference cannot discriminate builds (rCRS is identical "
            "in GRCh37 and GRCh38) and nothing contradicts the declaration."
        )
    else:
        verification = "Operator-declared only; no independent evidence was available and none contradicts it."
    return AssemblyIdentity(build=build, evidence=evidence, verification=verification)


def declare_vcf_assembly(vcf_path: str, identity: AssemblyIdentity, out_path: str) -> str:
    """Write a copy of the VCF with `##assembly=<build>` in its header (Kim's file is never modified).

    If the VCF already declares exactly this build, it is returned unchanged.
    """
    header = vcf_header_lines(vcf_path)
    if build_declared_in_vcf(header) == identity.build:
        return vcf_path
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    inserted = False
    with _open_text(vcf_path) as src, open(out, "w") as dst:
        for raw in src:
            if raw.startswith("#CHROM") and not inserted:
                dst.write(f"##assembly={identity.build}\n")
                inserted = True
            dst.write(raw)
    if not inserted:
        raise AssemblyIdentityError(f"{vcf_path} has no #CHROM header line; cannot declare an assembly in it.")
    return str(out)


def write_identity_record(identity: AssemblyIdentity, declared_vcf: str, path: str) -> None:
    record = identity.to_dict()
    record["declared_vcf"] = declared_vcf
    Path(path).write_text(json.dumps(record, indent=2))
