"""
Genome assembly / build validation.

GEPER fetches reference sequence context from Ensembl (see
pipeline/sequence_context.py), which requires knowing the correct
genome build (e.g. GRCh37 vs GRCh38). Using the wrong build doesn't
raise a loud error -- it silently returns *plausible-looking* sequence
for the wrong coordinates, which then quietly corrupts every
downstream DNA/RNA/protein model input and BLAST/ClinVar/dbSNP lookup
for that variant.

This module does a lightweight, best-effort preflight check *before*
any variant is processed:

  1. Try to detect the assembly the VCF itself claims (from ##reference
     / ##contig header lines, or contig-length fingerprinting as a
     fallback).
  2. If the caller also supplied --assembly and it definitely
     disagrees with what the VCF declares, stop the run with an
     informative error (AssemblyMismatchError) rather than silently
     mis-fetching reference sequence for millions of variants.
  3. If detection succeeds but the caller supplied nothing, return the
     detected build so the orchestrator can pass it on to Ensembl
     automatically instead of relying on Ensembl's current default.
  4. If detection is inconclusive, the outcome depends on whether the
     CALLER established the build:
       - `--assembly` given: warn and proceed. An informal header is
         not itself fatal; the build has been established, on purpose,
         by the caller.
       - `--assembly` absent: STOP (AssemblyMismatchError). Nobody has
         established the build, and proceeding means Ensembl's default
         silently becomes the answer.

     THIS REVERSES THIS MODULE'S ORIGINAL ITEM 4, which read: "If
     detection is inconclusive, warn and proceed -- we should never
     block a run just because header metadata was informal or missing;
     sequence_context.py's per-variant REF-mismatch warning remains as
     a second line of defense." Quoted rather than deleted because the
     reasoning was sound and the trade was deliberate. Ruled the other
     way by the human on 2026-09-10: that second line of defense is
     real (`sequence_context.py` logs "Reference mismatch for ..." per
     variant) but it is a WARNING, PER VARIANT, ON A RUN THAT HAS
     ALREADY FETCHED THE WRONG BUILD -- it reports the symptom after
     the decision that caused it. In his words, warning but never
     blocking here "is the exact failure class the build check exists
     to prevent, moved one layer down".

  5. ONE NARROW EXCEPTION TO THE STOP IN 4 (human ruling, 2026-09-11,
     card #15): a run that is EXACTLY ALL-MITOCHONDRIAL proceeds with no
     build, and the report says the build check was skipped and why.
     Its coordinates could not have been wrong: the revised Cambridge
     Reference Sequence (rCRS) numbers chrM identically in GRCh37 and
     GRCh38. "Exactly" means every record AND every header contig is on
     the mitochondrion, and there is at least one record -- see
     `mito_only_exemption_reason`. An exception that admitted "mostly
     mito" would be the refusal with a hole in it.
"""

import re
from typing import List, Optional

from utils.exceptions import AssemblyMismatchError
from utils.logger import get_logger

logger = get_logger(__name__)

_GRCH37_MARKERS = ("grch37", "hg19", "b37")
_GRCH38_MARKERS = ("grch38", "hg38", "b38")

# Well-known chromosome-1 lengths, keyed by build. Used only as a
# fallback fingerprint when the header doesn't explicitly name a build
# (e.g. contig lines with a `length=` attribute but no `assembly=`).
_CHR1_LENGTH_BY_BUILD = {
    249_250_621: "GRCh37",
    248_956_422: "GRCh38",
}

_CONTIG_LENGTH_RE = re.compile(r"length=(\d+)", re.IGNORECASE)
_CONTIG_ID_RE = re.compile(r"ID=(chr)?1,", re.IGNORECASE)


def _marker_re(markers) -> "re.Pattern[str]":
    """A build marker counts only as a WHOLE TOKEN (optionally followed by a patch suffix such as p13). A bare substring
    test matched `b38` inside the hex md5 of a `##contig` line and `hg38` inside an unrelated note, so a GRCh37 VCF could
    be classified GRCh38 (PIPE-05)."""
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(markers) + r")(?:p\d+)?(?![a-z0-9])")


_GRCH37_RE = _marker_re(_GRCH37_MARKERS)
_GRCH38_RE = _marker_re(_GRCH38_MARKERS)
_CONTIG_ASSEMBLY_RE = re.compile(r"[<,]assembly=([^,>]+)", re.IGNORECASE)


def _builds_named_in(text: str) -> set:
    found = set()
    lowered = text.lower()
    if _GRCH37_RE.search(lowered):
        found.add("GRCh37")
    if _GRCH38_RE.search(lowered):
        found.add("GRCh38")
    return found


def _chr1_length_build(header_lines: List[str]) -> Optional[str]:
    for line in header_lines:
        if not line.startswith("##contig"):
            continue
        if not _CONTIG_ID_RE.search(line):
            continue
        length_match = _CONTIG_LENGTH_RE.search(line)
        if length_match:
            return _CHR1_LENGTH_BY_BUILD.get(int(length_match.group(1)))
    return None


def detect_vcf_assembly(header_lines: List[str]) -> Optional[str]:
    """
    Best-effort detection of the genome build a VCF's header declares.
    Returns 'GRCh37', 'GRCh38', or None if undeterminable OR CONTRADICTORY.

    Evidence is read in tiers, and every marker must be a whole token (PIPE-05):
      1. the places that DECLARE a build: `##reference=` and the `assembly=` attribute of `##contig` lines;
      2. only if tier 1 names nothing, any other header text;
      3. the chr1 contig length, as the fallback fingerprint and as a cross-check.
    A header whose evidence names BOTH builds, or whose declared build contradicts the chr1 length, returns None, which
    `validate_assembly` already refuses without an explicit --assembly: a contradictory header must never silently pick one.
    """
    declared: set = set()
    for line in header_lines:
        lowered = line.lower()
        if lowered.startswith("##reference="):
            declared |= _builds_named_in(line.split("=", 1)[1])
        elif lowered.startswith("##contig"):
            for value in _CONTIG_ASSEMBLY_RE.findall(line):
                declared |= _builds_named_in(value)
    if not declared:
        declared = _builds_named_in("\n".join(header_lines))

    if len(declared) > 1:
        logger.warning(
            "VCF header names BOTH GRCh37 and GRCh38; the build is contradictory, so it is treated as undeterminable."
        )
        return None
    length_build = _chr1_length_build(header_lines)
    if declared:
        (named,) = declared
        if length_build is not None and length_build != named:
            logger.warning(
                f"VCF header names {named} but its chr1 contig length is that of {length_build}; contradictory, so "
                "the build is treated as undeterminable."
            )
            return None
        return named
    return length_build


#: What the report shows in place of a build for an exempt run. Deliberately
#: says BOTH halves the ruling requires -- that the check was skipped, and why.
MITO_ONLY_NOTE = (
    "Not applicable: mitochondrial-only run (build check skipped; rCRS positions are identical in GRCh37 and GRCh38)"
)

_CONTIG_ID_ANY_RE = re.compile(r"^##contig=<.*?\bID=([^,>]+)", re.IGNORECASE)


def _is_mitochondrial(name: str) -> bool:
    """chrM / M / MT / chrMT, any case. An EXACT match after dropping a `chr`
    prefix -- never startswith(), which would admit `chrMito_alt` or `MT2`."""
    token = name.strip()
    if token.lower().startswith("chr"):
        token = token[3:]
    return token.upper() in ("M", "MT")


def mito_only_exemption_reason(header_lines: List[str], record_chroms: Optional[List[str]]) -> Optional[str]:
    """
    Return `MITO_ONLY_NOTE` if this run is EXACTLY all-mitochondrial, else None.

    All three must hold:
      1. there is at least one record -- `all()` over nothing is True, so
         without this an empty file (or one whose records were never read)
         would count as "all mito";
      2. every record is on the mitochondrion;
      3. every contig the HEADER declares is on the mitochondrion.

    Records are checked, not just the header, because a header can declare
    only chrM while the body carries a nuclear record -- the header alone
    would admit exactly the file this exception must refuse.

    `record_chroms` is the records the run will PROCESS. Under
    `--max-variants` that is a prefix of the file; records past it produce
    no coordinates at all, so they cannot be mis-built.
    """
    if not record_chroms:
        return None
    if not all(_is_mitochondrial(chrom) for chrom in record_chroms):
        return None
    for line in header_lines:
        match = _CONTIG_ID_ANY_RE.match(line)
        if match and not _is_mitochondrial(match.group(1)):
            return None
    return MITO_ONLY_NOTE


def _normalize_build(build: str) -> str:
    """Collapse assorted spellings ('hg19', 'GRCh37', 'b37', ...) to one token."""
    token = build.lower().replace("-", "").replace("_", "").replace(".", "")
    if "37" in token or "hg19" in token:
        return "grch37"
    if "38" in token or "hg38" in token:
        return "grch38"
    return token


_CANONICAL_ASSEMBLIES = {"grch37": "GRCh37", "grch38": "GRCh38"}


def canonical_assembly(build: Optional[str]) -> Optional[str]:
    """
    "GRCh37" or "GRCh38" for any spelling this module already treats as that build ('37', 'hg19', 'b37',
    'GRCh37.p13', 'hg38', 'b38', 'GRCh38.p14', ...), else None (unsupported or unrecognised: 'hg18', 'GRCh36',
    'T2T-CHM13', '', None). The one place that decides what a user-supplied `--assembly` means, so every consumer
    (ClinVar, dbSNP, gnomAD, AlphaMissense, ClinGen, PS1/PM5) receives one of exactly two spellings and none of them
    can silently treat an unrecognised string as GRCh38 (EVD-06).
    """
    if not isinstance(build, str) or not build.strip():
        return None
    return _CANONICAL_ASSEMBLIES.get(_normalize_build(build.strip()))


def validate_assembly(
    header_lines: List[str], cli_assembly: Optional[str], record_chroms: Optional[List[str]] = None
) -> Optional[str]:
    """
    Validate the requested --assembly (if any) against what the VCF
    header declares, before any variant is processed.

    Returns the assembly GEPER should actually use for Ensembl lookups
    (the CLI value if given and consistent, otherwise the detected
    value, otherwise None to let Ensembl fall back to its default).

    Raises AssemblyMismatchError if the VCF and --assembly definitely
    disagree.

    `record_chroms` (the chromosomes of the records the run will process)
    is needed only for the all-mitochondrial exception; without it that
    exception cannot be established and the refusal below stands.
    """
    detected = detect_vcf_assembly(header_lines)

    if cli_assembly is not None and cli_assembly != "":
        requested = canonical_assembly(cli_assembly)
        if requested is None:
            # An unrecognised spelling used to pass through untouched and every downstream normaliser fell back
            # to GRCh38 (EVD-06): refuse it instead of guessing.
            raise AssemblyMismatchError(
                f"Unsupported --assembly value '{cli_assembly}'. Supported builds: GRCh37 (also hg19, b37) and "
                "GRCh38 (also hg38, b38). Any other value would be silently treated as GRCh38 by some lookups."
            )
        cli_assembly = requested  # one canonical spelling from here on

    if detected is None:
        if cli_assembly is None and mito_only_exemption_reason(header_lines, record_chroms):
            # Card #15, ruled 2026-09-11. Returns None, which lets Ensembl use
            # its default -- harmless here and only here, because rCRS
            # positions do not differ between builds. The orchestrator puts
            # MITO_ONLY_NOTE on the report so the skip is disclosed.
            logger.warning(
                "Could not determine the input VCF's genome assembly/build, and no "
                "--assembly was given -- PROCEEDING ANYWAY because every record and "
                "every declared contig is mitochondrial, and rCRS positions are "
                "identical in GRCh37 and GRCh38. The report will say the build "
                "check was skipped and why."
            )
            return None
        if cli_assembly is None:
            # Nobody has established the build: not the VCF, not the
            # caller. Falling through here returned None, which
            # `SequenceContextGenerator` documents as "lets Ensembl use
            # its default" -- so a GRCh37 VCF would be annotated against
            # GRCh38 transcript structure and the resulting HGVS c.
            # coordinate would be confidently wrong rather than absent.
            # Refused for the same reason the mismatch below is refused;
            # the only difference is that there the wrong build is
            # stated and here it is assumed.
            raise AssemblyMismatchError(
                "Could not determine the input VCF's genome assembly/build "
                "from its header (no ##reference/##contig assembly tag and "
                "no recognizable chr1 contig length), and no --assembly was "
                "given. Reference-sequence and transcript lookups would be "
                "fetched from whichever build Ensembl defaults to, silently "
                "corrupting every downstream model input and every HGVS c. "
                "coordinate for every variant in this run. Re-run with "
                "--assembly GRCh38 or --assembly GRCh37 to state the build "
                "explicitly, or add a ##reference line to the VCF header so "
                "it can be detected."
            )
        logger.warning(
            "Could not determine the input VCF's genome assembly/build from "
            "its header (no ##reference/##contig assembly tag and no "
            f"recognizable chr1 contig length). Proceeding with --assembly={cli_assembly}; "
            "if results look wrong, double-check the VCF was generated "
            "against the build you expect (GRCh37 vs GRCh38)."
        )
        return cli_assembly

    logger.info(f"Detected VCF genome assembly/build: {detected} (from header).")

    if cli_assembly and _normalize_build(cli_assembly) != _normalize_build(detected):
        raise AssemblyMismatchError(
            f"Assembly mismatch: the VCF header indicates '{detected}' but "
            f"--assembly was set to '{cli_assembly}'. Reference-sequence "
            "lookups would be fetched from the wrong genome build, silently "
            "corrupting every downstream model input for every variant in "
            f"this run. Re-run with --assembly {detected} to match the VCF, "
            "or omit --assembly entirely to let GEPER use the detected "
            "build automatically, or correct the VCF's header if this "
            "detection is itself wrong."
        )

    return cli_assembly or canonical_assembly(detected) or detected
