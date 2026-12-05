"""mtDNA population-frequency evidence from the gnomAD v3.1 mitochondrial callset, and the heteroplasmy context of a call.

Why a separate module: the nuclear gnomAD lookup (`pipeline/gnomad`) queries only the nuclear exome/genome datasets, so for a chrM variant
"absent from gnomAD" was a query-target gap, not rarity (see acmg_rules `_MTDNA_STRUCTURALLY_INAPPLICABLE_REASONS`). This module reads the
mitochondrial callset itself, from a LOCAL snapshot built by `scripts/build_mtdna_snapshot.py` from gnomAD's own chrM sites VCF. The snapshot is a
generated artefact: it is never committed (no genomic datasets in Git) and is located through `GEPER_MTDNA_GNOMAD_SNAPSHOT`.

Thresholds are the McCormick et al. 2020 mtDNA specification, read from the primary text (doi:10.1002/humu.24107, "PM2, BA1, BS1: Variant frequency"):
  * PM2_Supporting: frequency below 0.00002 (0.002%, 1/50,000) in reliable mitochondrial genome databases.
  * BA1: frequency exceeding 0.01 (1%) is stand-alone benign evidence, provided there is no conflicting evidence for pathogenicity.
  * BS1: 0.005 to 0.0099 (0.5-0.99%) is strong evidence for benign classification.
Frequency basis (a stated choice, not in the specification): BA1/BS1 use the HOMOPLASMIC allele frequency (gnomAD AF_hom, heteroplasmy >= 0.95), the
quantity comparable with the GenBank consensus-sequence frequencies the thresholds were derived from, and the lower (more conservative) number. PM2 uses
the TOTAL observed carrier frequency (AC_hom + AC_het) / AN, so any observation of the allele withholds PM2. Heteroplasmic observations below 0.10 are not
counted by gnomAD in either AC and so are outside both quantities.

What this module does NOT do: it does not determine the individual's haplogroup, so a `hap_defining_variant` flag is carried as CONTEXT only. The
specification treats a haplogroup-defining variant as benign in an individual of that haplogroup and as curated normally in a different one; without the
individual's haplogroup that decision cannot be made, so BA1 here rests on population frequency alone. MITOMAP and HelixMTdb are not read (see
docs/MTDNA_EVIDENCE.md for why).
"""

from __future__ import annotations

import gzip
import hashlib
import os
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

# McCormick et al. 2020 (doi:10.1002/humu.24107).
PM2_SUPPORTING_MAX_AF = 0.00002
BA1_MIN_AF_EXCLUSIVE = 0.01
BS1_MIN_AF = 0.005

# gnomAD's own heteroplasmy bins for the callset (INFO descriptions of AC_hom / AC_het in the source VCF header).
HOMOPLASMIC_MIN = 0.95
HETEROPLASMIC_MIN = 0.10
# McCormick 2020 (BP2/BP5 section): most pathogenic variants at low heteroplasmy (generally below 20%) are unlikely to be causative.
LOW_HETEROPLASMY_CAUTION_BELOW = 0.20

SNAPSHOT_ENV = "GEPER_MTDNA_GNOMAD_SNAPSHOT"
SNAPSHOT_FORMAT = "geper-mtdna-gnomad-snapshot/1"
COLUMNS = ("pos", "ref", "alt", "filters", "hap_defining", "common_low_het", "an", "ac_hom", "ac_het", "max_hl")
# Filters that make a site's population numbers unreliable for criterion use (the callset's own FILTER descriptions).
UNRELIABLE_FILTERS = ("artifact_prone_site", "indel_stack")

SOURCE_NAME = "gnomAD v3.1 mitochondrial callset (GRCh38 chrM)"


class SnapshotError(ValueError):
    """The snapshot file is missing, malformed, or fails its own integrity check."""


def _open(path: Path):
    return gzip.open(path, "rt", encoding="utf-8") if str(path).endswith(".gz") else open(path, "r", encoding="utf-8")


def parse_gnomad_chrm_vcf_record(line: str) -> Optional[Tuple[Any, ...]]:
    """One data line of gnomAD's chrM sites VCF -> a snapshot row, or None for a non-SNV / unparseable record (never guessed)."""
    cols = line.rstrip("\n").split("\t")
    if len(cols) < 8:
        return None
    pos, ref, alt, flt, info = cols[1], cols[3], cols[4], cols[6], cols[7]
    if "," in alt:
        return None  # the callset is split to one ALT per record; anything else is not trusted here
    fields: Dict[str, str] = {}
    flags = set()
    for item in info.split(";"):
        if "=" in item:
            k, v = item.split("=", 1)
            fields[k] = v
        else:
            flags.add(item)
    try:
        return (
            int(pos),
            ref,
            alt,
            "" if flt in ("PASS", ".") else flt.replace(";", ","),
            int("hap_defining_variant" in flags),
            int("common_low_heteroplasmy" in flags),
            int(fields["AN"]),
            int(fields["AC_hom"]),
            int(fields["AC_het"]),
            float(fields["max_hl"]),
        )
    except (KeyError, ValueError):
        return None


def build_snapshot_text(records: Iterable[Tuple[Any, ...]], *, source_url: str, source_sha256: str, release: str) -> str:
    """Serialise rows with the provenance header the loader will verify."""
    rows = sorted(records)
    ans = sorted(r[6] for r in rows)
    typical_an = ans[len(ans) // 2] if ans else 0
    body = "\n".join("\t".join(str(c) for c in r) for r in rows)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    header = [
        f"#format={SNAPSHOT_FORMAT}",
        f"#source={SOURCE_NAME}",
        f"#release={release}",
        f"#source_url={source_url}",
        f"#source_sha256={source_sha256}",
        "#licence=gnomAD primary data: CC0 1.0 (gnomAD Terms of Use; see geper/DATA_SOURCE_LICENSE_AUDIT.md)",
        f"#rows={len(rows)}",
        f"#typical_an={typical_an}",
        f"#body_sha256={digest}",
        "#" + "\t".join(COLUMNS),
    ]
    return "\n".join(header) + "\n" + body + "\n"


class MtPopulationProvider:
    """Read-only lookup over a verified snapshot. Construction fails loudly; `from_environment` degrades to an explicit 'unavailable'."""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        if not self.path.is_file():
            raise SnapshotError(f"mtDNA gnomAD snapshot not found: {self.path}")
        meta: Dict[str, str] = {}
        rows: Dict[Tuple[int, str, str], Tuple[Any, ...]] = {}
        body_lines = []
        with _open(self.path) as fh:
            for raw in fh:
                line = raw.rstrip("\n")
                if line.startswith("#"):
                    if "=" in line:
                        k, v = line[1:].split("=", 1)
                        meta[k] = v
                    continue
                if not line:
                    continue
                body_lines.append(line)
                p = line.split("\t")
                if len(p) != len(COLUMNS):
                    raise SnapshotError(f"malformed snapshot row (expected {len(COLUMNS)} columns): {line[:80]!r}")
                rows[(int(p[0]), p[1], p[2])] = (
                    p[3],
                    bool(int(p[4])),
                    bool(int(p[5])),
                    int(p[6]),
                    int(p[7]),
                    int(p[8]),
                    float(p[9]),
                )
        if meta.get("format") != SNAPSHOT_FORMAT:
            raise SnapshotError(f"unsupported snapshot format {meta.get('format')!r}; expected {SNAPSHOT_FORMAT!r}")
        if hashlib.sha256("\n".join(body_lines).encode("utf-8")).hexdigest() != meta.get("body_sha256"):
            raise SnapshotError("snapshot body does not match its recorded body_sha256 (file altered or truncated)")
        if int(meta.get("rows", "-1")) != len(rows):
            raise SnapshotError("snapshot row count does not match its header")
        self.meta = meta
        self._rows = rows

    @classmethod
    def from_environment(cls) -> Tuple[Optional["MtPopulationProvider"], Optional[str]]:
        """(provider, None) when configured and valid; (None, reason) otherwise. Never raises: an unusable snapshot is reported, not hidden."""
        path = os.environ.get(SNAPSHOT_ENV, "").strip()
        if not path:
            return None, (
                f"no mitochondrial population snapshot is configured ({SNAPSHOT_ENV} is unset); build one with "
                "scripts/build_mtdna_snapshot.py"
            )
        try:
            return cls(path), None
        except (SnapshotError, OSError, ValueError) as exc:
            return None, f"mitochondrial population snapshot unusable: {exc}"

    def lookup(self, pos: int, ref: str, alt: str) -> Dict[str, Any]:
        base: Dict[str, Any] = {
            "available": True,
            "source": SOURCE_NAME,
            "release": self.meta.get("release"),
            "snapshot_body_sha256": self.meta.get("body_sha256"),
            "source_sha256": self.meta.get("source_sha256"),
            "queried": {"pos": pos, "ref": ref, "alt": alt},
        }
        row = self._rows.get((pos, ref, alt))
        if row is None:
            # Absent from the mitochondrial callset itself (the right resource was asked). Callset size: every record shares one AN scale.
            base.update(found=False, an=self.meta.get("typical_an"), note="not listed in the gnomAD v3.1 chrM callset")
            return base
        filters, hap, low_het, an, ac_hom, ac_het, max_hl = row
        base.update(
            found=True,
            filters=[f for f in filters.split(",") if f],
            hap_defining_variant=hap,
            common_low_heteroplasmy=low_het,
            an=an,
            ac_hom=ac_hom,
            ac_het=ac_het,
            max_hl=max_hl,
            af_hom=(ac_hom / an) if an else None,
            af_het=(ac_het / an) if an else None,
            af_total=((ac_hom + ac_het) / an) if an else None,
        )
        return base


def unavailable_result(reason: str) -> Dict[str, Any]:
    return {"available": False, "source": SOURCE_NAME, "reason": reason}


def heteroplasmy_context(allele_fraction: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Describe one sample's measured heteroplasmy from the VCF parser's allele-fraction state ({status, value, reason, ...}).

    Never invents a level: a `not_run`/`error`/absent fraction is reported as unmeasured. The cautions are context for the reviewer; they do not
    change a classification (the specification ties the low-heteroplasmy caution to BP2/BP5, which this engine does not evaluate).
    """
    if not allele_fraction or allele_fraction.get("status") != "found" or allele_fraction.get("value") is None:
        reason = (allele_fraction or {}).get("reason") or "no per-sample allele fraction in the VCF"
        return {"measured": False, "reason": reason}
    value = float(allele_fraction["value"])
    if not 0.0 <= value <= 1.0:
        return {"measured": False, "reason": f"allele fraction {value!r} is outside 0-1"}
    if value >= HOMOPLASMIC_MIN:
        state = "homoplasmic"
    elif value >= HETEROPLASMIC_MIN:
        state = "heteroplasmic"
    else:
        state = "low_level"
    ctx: Dict[str, Any] = {"measured": True, "fraction": value, "state": state, "alt_depth": allele_fraction.get("alt_depth"), "depth": allele_fraction.get("depth")}
    if value < LOW_HETEROPLASMY_CAUTION_BELOW:
        ctx["caution"] = (
            f"Heteroplasmy {value:.1%} is below {LOW_HETEROPLASMY_CAUTION_BELOW:.0%}; McCormick et al. 2020 note that most pathogenic mtDNA variants at "
            "such low levels are unlikely to be causative of the individual's disease, although some (e.g. m.3243A>G, MIDD) can act below 10%. "
            "Clinical correlation and the tissue tested are required."
        )
    return ctx


def run_mtdna_stage(variant: Any, timer: Any = None) -> Dict[str, Any]:
    """Mitochondrial evidence for a chrM variant: gnomAD-mt population frequency and the sample's heteroplasmy context.

    Never raises and never reads a missing/unusable snapshot as 'absent' -- it returns `available: False` with the reason, which the ACMG engine
    reports as not_evaluated. `timer` is the orchestrator's stage-timer context manager factory (optional)."""
    from contextlib import nullcontext

    try:
        with (timer("mtdna") if timer else nullcontext()):
            provider, why = MtPopulationProvider.from_environment()
            population = provider.lookup(variant.pos, variant.ref, variant.alt) if provider is not None else unavailable_result(why or "")
    except Exception as exc:  # noqa: BLE001 - final defense-in-depth, reported not hidden
        population = unavailable_result(f"mitochondrial population stage failed: {str(exc) or type(exc).__name__}")
    heteroplasmy = {sample: heteroplasmy_context(fraction) for sample, fraction in (getattr(variant, "allele_fractions", None) or {}).items()}
    return {"population": population, "heteroplasmy": heteroplasmy, "assembly": "GRCh38 chrM (rCRS)"}
