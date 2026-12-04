"""
bridge/tests/e2e_synthetic.py
─────────────────────────────
WS6 support for the automated FASTQ -> report integration tests: DETERMINISTIC, SIMULATED data and the explicit, labelled
stand-ins for the links that cannot run in this environment. Standard library only, so the Kim-side tests (which must not
import the GEPER `pipeline` package, a different package of the same name) can use it too.

WHAT IS SIMULATED HERE, AND NOTHING ELSE
  * The FASTQ reads and the reference are synthetic (`write_reference`, `write_paired_fastq`): pseudo-random bases from a
    fixed seed, not a real sequencer run and not a real genome. Never real patient data.
  * `StandInAlignmentStage` replaces Kim's AlignmentStage (it needs bwa/minimap2 and samtools, which are not installed). It
    writes a placeholder file where the BAM would be and reports a mean depth COMPUTED from the FASTQ (bases / reference
    length), never a hard-coded number. It performs no alignment.
  * `StandInVariantCallingStage` replaces Kim's VariantCallingStage unless E2E_REAL_CALLER=1 (freebayes + bcftools installed, see
    docs/FREEBAYES_PIN.md); likewise the stand-in aligner is replaced by the real one with E2E_REAL_ALIGNER=1. It emits the VCF
    records a test asks for (REF taken from the synthetic reference) in the same header shape freebayes' output has: no
    `##assembly=` line. It calls no variants from reads.
  * `skip_dependency_check` replaces `assert_required_dependencies`, which would (correctly) refuse to start with the
    aligner and caller missing.

Everything else Kim does in `analyze --mode vcf_only` is the REAL code: argument parsing, config loading, reference
resolution, the real FastqValidator, the real QCStage (pure Python), the checkpoint and input manifest, resume checks,
genome-build detection. A result produced through these stand-ins says nothing about alignment or variant-calling accuracy.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

CONTIG = "chr17"
REF_LEN = 2000
READ_LEN = 100
STANDIN_LABEL = "SIMULATED-STANDIN (no aligner / caller binary was run)"

# Environment variables the stand-in caller reads (they cross the subprocess boundary of the bridge).
ENV_RECORDS = "E2E_STANDIN_VCF_RECORDS"  # JSON: [pos, ...] on CONTIG (ALT = the transition of the reference base); "[]" = no variant records
ENV_FLAVOUR = "E2E_STANDIN_VCF_FLAVOUR"  # normal | no_chrom_header | bad_pos

_BASES = "ACGT"
_TRANSITION = {"A": "G", "G": "A", "C": "T", "T": "C"}
_COMPLEMENT = str.maketrans("ACGT", "TGCA")


def _lcg(seed: int):
    state = seed & 0xFFFFFFFF
    while True:
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        yield state >> 16


def reference_sequence(length: int = REF_LEN, seed: int = 7) -> str:
    gen = _lcg(seed)
    return "".join(_BASES[next(gen) % 4] for _ in range(length))


def write_reference(directory: Path, name: str = "ref.fasta") -> str:
    path = Path(directory) / name
    seq = reference_sequence()
    path.write_text(f">{CONTIG}\n" + "\n".join(seq[i : i + 80] for i in range(0, len(seq), 80)) + "\n")
    return str(path)


def sample_sequence(
    snv_positions: Sequence[int] = (), deletions: Sequence[int] = (), insertions: Sequence[int] = ()
) -> str:
    """The synthetic SAMPLE genome: the reference with a transition substituted at each 1-based position (homozygous
    alternate: every read carries it). `deletions`: 1-based positions of one reference base removed. `insertions`: 1-based
    positions after which one base (the transition of the base there) is inserted. Indels are applied last, highest position
    first, so every position still refers to the REFERENCE. Empty = the sample equals the reference."""
    seq = list(reference_sequence())
    for pos in snv_positions:
        seq[int(pos) - 1] = _TRANSITION[seq[int(pos) - 1]]
    edits = [(int(p), "del") for p in deletions] + [(int(p), "ins") for p in insertions]
    for pos, kind in sorted(edits, reverse=True):
        if kind == "del":
            del seq[pos - 1]
        else:
            seq.insert(pos, _TRANSITION[seq[pos - 1]])
    return "".join(seq)


def write_paired_fastq(
    directory: Path,
    n_pairs: int = 400,
    quality_char: str = "I",
    tag: str = "SIM",
    snv_positions: Sequence[int] = (),
    deletions: Sequence[int] = (),
    insertions: Sequence[int] = (),
) -> Tuple[str, str]:
    """Paired FASTQ of `n_pairs` x READ_LEN reads drawn from the synthetic sample (the reference, plus a transition at each
    1-based `snv_positions`, which a REAL caller can then be asked to recover). `quality_char` is the Phred+33 character
    of every base ('I' = Q40, ':' = Q25, '+' = Q10). Deterministic: the same arguments give byte-identical files."""
    seq = sample_sequence(snv_positions, deletions, insertions)
    r1, r2 = Path(directory) / "sample_R1.fastq", Path(directory) / "sample_R2.fastq"
    qual = quality_char * READ_LEN
    with open(r1, "w") as f1, open(r2, "w") as f2:
        for i in range(n_pairs):
            start = (i * 37) % (REF_LEN - 2 * READ_LEN)
            fwd = seq[start : start + READ_LEN]
            rev = seq[start + READ_LEN : start + 2 * READ_LEN].translate(_COMPLEMENT)[::-1]
            f1.write(f"@{tag}{i:05d}/1\n{fwd}\n+\n{qual}\n")
            f2.write(f"@{tag}{i:05d}/2\n{rev}\n+\n{qual}\n")
    return str(r1), str(r2)


def vcf_records_env(positions: Optional[Sequence[int]]) -> dict:
    """The environment that makes the stand-in caller emit one SNV at each of these 1-based positions of CONTIG (REF = the
    synthetic reference base, ALT = its transition)."""
    return {ENV_RECORDS: json.dumps([int(p) for p in (positions or [])])}


# ─── the stand-ins for Kim's stages ───────────────────────────────────────────


class _Result:
    def __init__(self, payload: dict):
        self._payload = payload

    def to_dict(self) -> dict:
        return dict(self._payload)


def _count_bases(path: str) -> int:
    total = 0
    with open(path) as fh:
        for n, line in enumerate(fh):
            if n % 4 == 1:
                total += len(line.strip())
    return total


class StandInAlignmentStage:
    """SIMULATED aligner stage. See the module docstring: no alignment is performed."""

    def __init__(self, cfg=None):
        self._cfg = cfg or {}

    def run(self, fastq_r1, reference_fasta, output_dir, fastq_r2=None, sample_id="SAMPLE"):
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        bam = out / f"{sample_id}.sorted.bam"
        bam.write_text(f"{STANDIN_LABEL}: this is not a BAM file\n")
        ref_len = sum(len(line.strip()) for line in open(reference_fasta) if not line.startswith(">"))
        bases = _count_bases(fastq_r1) + (_count_bases(fastq_r2) if fastq_r2 else 0)
        return _Result(
            {
                "sample_id": sample_id,
                "aligner_used": STANDIN_LABEL,
                "reference_fasta": reference_fasta,
                "fastq_r1": fastq_r1,
                "fastq_r2": fastq_r2,
                "sorted_bam_path": str(bam),
                "markdup_bam_path": str(bam),
                "bai_path": "",
                # computed from the synthetic FASTQ, not asserted
                "metrics": {"mean_depth": round(bases / ref_len, 3), "simulated": True},
            }
        )


class StandInVariantCallingStage:
    """SIMULATED variant-caller stage. See the module docstring: no variant is called from reads."""

    def __init__(self, cfg=None):
        self._cfg = cfg or {}

    def run(self, bam_path, reference_fasta, output_dir, sample_id="SAMPLE", run_id=None):
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        ref = "".join(line.strip() for line in open(reference_fasta) if not line.startswith(">"))
        records = json.loads(os.environ.get(ENV_RECORDS, "[1000]"))
        flavour = os.environ.get(ENV_FLAVOUR, "normal")
        lines = [
            "##fileformat=VCFv4.2",
            f"##source={STANDIN_LABEL}",
            f"##reference=file://{reference_fasta}",
            f"##contig=<ID={CONTIG},length={len(ref)}>",
            '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">',
        ]
        if flavour != "no_chrom_header":
            lines.append("#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t" + sample_id)
        for pos in records:
            ref_base = ref[int(pos) - 1]
            alt = _TRANSITION[ref_base]
            pos_text = "ONE-THOUSAND" if flavour == "bad_pos" else str(pos)
            lines.append(f"{CONTIG}\t{pos_text}\t.\t{ref_base}\t{alt}\t60\tPASS\t.\tGT\t0/1")
        vcf = out / "filtered_variants.vcf"
        vcf.write_text("\n".join(lines) + "\n")
        # The manifest is REAL in structure and integrity (sealed over this file's actual bytes, validated by the same code), but
        # it names the SIMULATED caller: nothing here claims FreeBayes ran. Same run_id contract as the real stage.
        import hashlib

        from shared import caller_manifest as cm

        manifest = cm.build_manifest(
            run_id=run_id or "standin-run",
            sample_id=sample_id,
            caller_name=STANDIN_LABEL,
            caller_version="simulated",
            caller_binary_path=None,
            reference_fasta=reference_fasta,
            alignment_path=bam_path,
            alignment_header_sha256=hashlib.sha256(b"simulated").hexdigest(),
            command=[STANDIN_LABEL],
            started_at="1970-01-01T00:00:00Z",
            finished_at="1970-01-01T00:00:01Z",
            exit_code=0,
            vcf_path=str(vcf),
        )
        manifest_path = cm.write_manifest(manifest, str(out / cm.MANIFEST_FILENAME))
        return _Result(
            {
                "sample_id": sample_id,
                "caller": STANDIN_LABEL,
                "caller_manifest_path": str(manifest_path),
                "run_id": run_id,
                "bam_path": bam_path,
                "reference_fasta": reference_fasta,
                "raw_vcf_path": str(vcf),
                "filtered_vcf_path": str(vcf),
                "total_variants": len(records),
                "pass_variants": len(records),
                "snvs_pass": len(records),
                "indels_pass": 0,
                "filter_thresholds": {},
                "elapsed_seconds": 0.0,
            }
        )


ENV_REAL_CALLER = "E2E_REAL_CALLER"  # "1": keep Kim's REAL VariantCallingStage (freebayes + bcftools must be installed)
ENV_REAL_ALIGNER = "E2E_REAL_ALIGNER"  # "1": keep Kim's REAL AlignmentStage (minimap2 + samtools must be installed)


def install_kim_standins() -> None:
    """Replace, inside the REAL Kim runner module, only the two stages that need external binaries, and the startup tool check.
    E2E_REAL_ALIGNER=1 keeps the real alignment, BAM sorting/indexing and coverage measurement; E2E_REAL_CALLER=1 keeps the real
    FreeBayes variant-calling stage (and, with both set, Kim's real startup dependency check)."""
    import pipeline.orchestration.runner as runner_module

    if os.environ.get(ENV_REAL_ALIGNER) != "1":
        runner_module.AlignmentStage = StandInAlignmentStage
    if os.environ.get(ENV_REAL_CALLER) != "1":
        runner_module.VariantCallingStage = StandInVariantCallingStage


def skip_dependency_check() -> None:
    """Replace Kim's startup tool check, unless BOTH the real aligner and the real caller are requested: then the REAL check runs
    (and refuses to start if a tool is missing), because nothing is being stood in for."""
    if os.environ.get(ENV_REAL_ALIGNER) == "1" and os.environ.get(ENV_REAL_CALLER) == "1":
        return
    import pipeline.utils.dependency_validator as dv

    dv.assert_required_dependencies = lambda **_kw: dv.DependencyReport()


# ─── shim roots for the bridge's subprocess stages ────────────────────────────

_REPO_ROOT = Path(__file__).resolve().parents[2]


def write_kim_shim(directory: Path) -> Path:
    """A throw-away `kim_root` whose `main.py` installs the stand-ins and then runs the REAL `kim_pipeline/main.py` (its real
    argument parser, config loading and `cmd_analyze`). The bridge launches it exactly as it launches Kim: a subprocess with
    cwd = this directory."""
    root = Path(directory) / "kim_shim"
    root.mkdir(parents=True, exist_ok=True)
    real_kim = _REPO_ROOT / "kim_pipeline"
    (root / "main.py").write_text(
        "import runpy, sys\n"
        f"REAL = {str(real_kim)!r}\n"
        f"sys.path[:0] = [REAL, {str(_REPO_ROOT)!r}, {str(Path(__file__).resolve().parent)!r}]\n"
        "import e2e_synthetic\n"
        "e2e_synthetic.install_kim_standins()\n"
        "e2e_synthetic.skip_dependency_check()\n"
        "sys.argv[0] = REAL + '/main.py'\n"
        "runpy.run_path(REAL + '/main.py', run_name='__main__')\n"
    )
    return root


def write_engine_shim(directory: Path) -> Path:
    """A throw-away `geper_root` whose `main.py` is the labelled engine stand-in (geper/api/tests/e2e_engine.py): the real VCF
    parser and the real JSON writer, no AI model stack."""
    root = Path(directory) / "geper_shim"
    root.mkdir(parents=True, exist_ok=True)
    engine = _REPO_ROOT / "geper" / "api" / "tests" / "e2e_engine.py"
    (root / "main.py").write_text(
        "import runpy, sys\n"
        f"sys.argv[0] = {str(engine)!r}\n"
        f"runpy.run_path({str(engine)!r}, run_name='__main__')\n"
    )
    return root


def new_dirs(base: Path, *names: str) -> List[Path]:
    out = []
    for name in names:
        p = Path(base) / name
        p.mkdir(parents=True, exist_ok=True)
        out.append(p)
    return out


if __name__ == "__main__":  # pragma: no cover - not a CLI
    sys.exit("support module for tests; not runnable")
