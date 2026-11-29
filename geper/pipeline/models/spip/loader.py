"""
Loader for SPiP: locating an R interpreter, ensuring its CRAN package
dependencies, assembling a runtime working directory (vendored R
source + downloaded reference data, see this package's own
`__init__.py`), and invoking it as a subprocess against a one-variant
VCF.

Distinct from `pipeline.models.cache.WeightCache` (the generic
on-disk cache every plugin shares) the same way
`pipeline/models/spliceformer/loader.py` is: this module is about
*getting SPiP ready to run and running it*; `cache.py` is about
*where its downloaded reference-data files live on disk*.
"""

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pipeline.models import checkpoint_integrity as integrity
from utils.auto_install import auto_install_enabled, install_timeout_seconds, installer_refusal_reason
from utils.logger import get_logger

logger = get_logger(__name__)

REQUIRED_R_PACKAGES = ["foreach", "doParallel", "randomForest"]

DEFAULT_GENOME = "hg19"

_VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
_MAIN_SCRIPT_NAME = "SPiPv2.1_main.r"
# GEPER-authored driver, NOT part of the upstream vendored source --
# see its own header comment for exactly why it exists (a confirmed
# Windows-specific bug in SPiPv2.1_main.r's own %dopar% scoring loop:
# doParallel's PSOCK cluster workers don't inherit globals like
# `fileFormat` that SPiP_functions.r's scoring functions need, so
# running the upstream script as documented silently produces an
# all-NA/SPiPscore=-1 result for every variant on Windows). Reuses the
# same unmodified RefFiles/SPiP_libs/*.r functions directly, serially,
# in-process -- no parallel cluster, nothing to lose for GEPER's
# always-exactly-one-variant-per-call usage.
_DRIVER_SCRIPT_NAME = "geper_spip_driver.r"

# model.RData/RefFiles.RData are small enough to fetch straight from
# the upstream GitHub repo's own raw content host (same as any other
# source file); dataRefSeq<genome>.RData too. transcriptome_<genome>.RData
# is NOT in the git repo at all -- SPiPv2.1_main.r's own startup check
# (see its "Check transcriptome sequences..." block) points users at
# a separate SourceForge-hosted download for it, confirmed by reading
# that exact URL out of the script's own source rather than guessed.
#
# PIPE-12 follow-up: the GitHub files are fetched from an IMMUTABLE COMMIT, not from the movable `master` branch. Verified live
# 2026-11-28: `git ls-remote https://github.com/LBGC-CFB/SPiP.git` -> refs/heads/master = cae95fe0..., and the four files at that
# commit have the manifest digests. Any other commit is refused (APPROVED_SPIP_COMMITS); the tests keep this equal to
# `provenance.pinned_reference.identifier` of the four GitHub-hosted `spip.*` entries in checkpoint_manifest.json. The SourceForge
# transcriptome files below have NO immutable identifier (an unversioned /download URL): they stay protected by their SHA-256 only.
SPIP_GITHUB_COMMIT = "cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0"
APPROVED_SPIP_COMMITS = frozenset({SPIP_GITHUB_COMMIT})
_GITHUB_RAW_URL_TEMPLATE = "https://raw.githubusercontent.com/LBGC-CFB/SPiP/{commit}/"


def require_approved_spip_commit(commit) -> str:
    """Returns `commit` if it is exactly an approved 40-hex SPiP commit; otherwise raises
    `integrity.CheckpointReferenceNotApprovedError` (a `ModelLoadError`). Never falls back to the pinned commit."""
    return integrity.require_approved_reference(
        commit, APPROVED_SPIP_COMMITS, what="SPiP GitHub commit (LBGC-CFB/SPiP)"
    )


def github_raw_base(commit: str = SPIP_GITHUB_COMMIT) -> str:
    """Base URL of the GitHub-hosted reference files at an approved commit (never `master`/`main`/a tag)."""
    return _GITHUB_RAW_URL_TEMPLATE.format(commit=require_approved_spip_commit(commit))


_GITHUB_RAW_BASE = github_raw_base()
_GITHUB_RAW_URL_RE = re.compile(r"^https://raw\.githubusercontent\.com/LBGC-CFB/SPiP/(?P<ref>[^/]*)/")


def require_pinned_github_url(url: str) -> str:
    """Refuses a GitHub raw URL of the SPiP repository whose ref is not an approved commit (`master`, a tag, another commit).
    Applied at the fetch point, so it holds however the URL was built. A non-GitHub URL (SourceForge) passes through unchanged."""
    match = _GITHUB_RAW_URL_RE.match(url)
    if match is not None:
        require_approved_spip_commit(match.group("ref"))
    return url


_SOURCEFORGE_TRANSCRIPTOME_TEMPLATE = (
    "https://sourceforge.net/projects/splicing-prediction-pipeline/"
    "files/transcriptome/transcriptome_{genome}.RData/download"
)

# Filename -> where to fetch it from (relative to _GITHUB_RAW_BASE),
# always placed at runtime_dir/RefFiles/<filename>. Genome-independent.
_GITHUB_REFDATA_FILES: Dict[str, str] = {
    "model.RData": "RefFiles/model.RData",
    "RefFiles.RData": "RefFiles/RefFiles.RData",
}


def find_rscript() -> Optional[str]:
    """Locates an `Rscript` executable: PATH first, then the standard
    Windows per-machine install directories (winget/the official R
    for Windows installer both install under `Program Files`, and
    neither adds itself to PATH by default)."""
    on_path = shutil.which("Rscript")
    if on_path:
        return on_path
    for base in (r"C:\Program Files\R", r"C:\Program Files (x86)\R"):
        base_path = Path(base)
        if not base_path.is_dir():
            continue
        for version_dir in sorted(base_path.iterdir(), reverse=True):
            candidate = version_dir / "bin" / "Rscript.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def _run_r_expr(rscript_path: str, expr: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run([rscript_path, "-e", expr], capture_output=True, text=True, timeout=timeout)


def is_r_package_installed(rscript_path: str, package: str) -> bool:
    result = _run_r_expr(rscript_path, f'cat(requireNamespace("{package}", quietly=TRUE))', timeout=60)
    return result.stdout.strip() == "TRUE"


# PIPE-12 closure (W4): the R packages SPiP needs are installed from CRAN SOURCE TARBALLS at an exact version whose SHA-256 is pinned in
# pipeline/models/checkpoint_manifest.json (ids `cran:<package>_<version>.tar.gz`); the digest is verified BEFORE `R CMD INSTALL`
# compiles/installs anything, and the install is an explicit opt-in (`GEPER_AUTO_INSTALL`, like every other runtime install; PIPE-11).
# Before this, `install.packages(..., repos='https://cloud.r-project.org')` installed whatever CRAN served that day, ungated and unhashed.
# Dependency order: each package's pinned dependencies come first. `codetools` is a "recommended" package that ships with R; it is pinned
# too so a minimal R still resolves `foreach`'s import, and it is only installed when R does not already have it.
CRAN_PACKAGE_PINS: Tuple[Tuple[str, str], ...] = (
    ("iterators", "1.0.14"),
    ("codetools", "0.2-20"),
    ("foreach", "1.5.2"),
    ("doParallel", "1.0.17"),
    ("randomForest", "4.7-1.2"),
)
# What each required package needs installed first (CRAN DESCRIPTION Depends/Imports, restricted to non-base packages).
_CRAN_DEPENDENCIES: Dict[str, Tuple[str, ...]] = {
    "foreach": ("codetools", "iterators"),
    "doParallel": ("foreach", "iterators"),
    "randomForest": (),
    "iterators": (),
    "codetools": (),
}
_CRAN_CURRENT_URL = "https://cran.r-project.org/src/contrib/{name}_{version}.tar.gz"
_CRAN_ARCHIVE_URL = "https://cran.r-project.org/src/contrib/Archive/{name}/{name}_{version}.tar.gz"


def cran_artifact_id(name: str, version: str) -> str:
    """Manifest id of one pinned CRAN source tarball, e.g. `cran:foreach_1.5.2.tar.gz`."""
    return f"cran:{name}_{version}.tar.gz"


def _cran_pin(name: str) -> Tuple[str, str]:
    for pinned_name, version in CRAN_PACKAGE_PINS:
        if pinned_name == name:
            return pinned_name, version
    raise integrity.CheckpointNotPinnedError(
        f"R package '{name}' has no pinned CRAN version in pipeline/models/spip/loader.py::CRAN_PACKAGE_PINS: refusing to install it."
    )


def _install_closure(packages: List[str]) -> List[str]:
    """The packages (and their pinned dependencies) to install, in an order that satisfies every dependency; raises for an unpinned one."""
    ordered: List[str] = []

    def visit(name: str) -> None:
        _cran_pin(name)
        for dependency in _CRAN_DEPENDENCIES.get(name, ()):
            visit(dependency)
        if name not in ordered:
            ordered.append(name)

    for package in packages:
        visit(package)
    return ordered


def _download_cran_tarball(name: str, version: str, dest_dir: Path) -> Path:
    """Downloads one pinned CRAN tarball (current location, then the Archive location of the same file name) and verifies its bytes
    against the manifest BEFORE returning. A mismatch deletes the download and raises `CheckpointDigestMismatchError`."""
    import requests

    artifact_id = cran_artifact_id(name, version)
    integrity.require_pinned(artifact_id)  # nothing unpinned is fetched
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{name}_{version}.tar.gz"
    last_error: Optional[Exception] = None
    for template in (_CRAN_CURRENT_URL, _CRAN_ARCHIVE_URL):
        url = template.format(name=name, version=version)
        try:
            with requests.get(url, stream=True, timeout=60) as response:
                response.raise_for_status()
                with open(dest, "wb") as fh:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            fh.write(chunk)
        except (
            requests.RequestException
        ) as exc:  # not at this location (CRAN moves a superseded version to the Archive): try the next
            last_error = exc
            dest.unlink(missing_ok=True)
            continue
        try:
            integrity.verify_file(dest, artifact_id)
        except integrity.CheckpointIntegrityError:
            dest.unlink(missing_ok=True)
            raise
        return dest
    raise RuntimeError(f"Could not download the pinned CRAN package {name}_{version}.tar.gz: {last_error}")


def _find_r_binary(rscript_path: str) -> Optional[str]:
    """`R` next to `Rscript` (the same installation), else on PATH."""
    sibling = Path(rscript_path).with_name("R.exe" if rscript_path.lower().endswith(".exe") else "R")
    if sibling.is_file():
        return str(sibling)
    return shutil.which("R")


def ensure_r_packages(rscript_path: str, packages: List[str] = REQUIRED_R_PACKAGES) -> bool:
    """
    Idempotent setup mirroring `utils.auto_install.ensure_pip_package_available`'s "cheap check, install if missing" shape, for R packages.

    PIPE-12 closure: missing packages are installed ONLY when `GEPER_AUTO_INSTALL` allows runtime installs (PIPE-11: unset outside Colab
    means no), from the pinned CRAN tarballs above, each verified by SHA-256 before `R CMD INSTALL` is run on it. Nothing is installed
    from "whatever CRAN serves today". When installs are not allowed the function returns False with the reason in the log (the image or
    the operator must provision the packages), exactly as the pip installer does.

    Installs into R's own per-user library directory (`Sys.getenv("R_LIBS_USER")`), created if it doesn't exist yet -- NOT the default
    `.libPaths()[1]` (R's system-wide library under the R installation itself), which a non-admin install has no write access to. R only
    auto-adds `R_LIBS_USER` to `.libPaths()` for a given process if the directory already exists at that process's startup -- creating
    it once here is therefore sufficient for every later `Rscript` invocation (including the real SPiP run in `run_spip` below).
    """
    missing = [p for p in packages if not is_r_package_installed(rscript_path, p)]
    if not missing:
        return True
    if not auto_install_enabled():
        logger.warning(installer_refusal_reason(f"R package(s) {missing} (needed by SPiP)"))
        return False

    try:
        plan = [name for name in _install_closure(missing) if not is_r_package_installed(rscript_path, name)]
    except integrity.CheckpointIntegrityError as exc:
        logger.error(f"PIPE-12: refusing to install R packages for SPiP: {exc}")
        return False
    r_binary = _find_r_binary(rscript_path)
    if r_binary is None:
        logger.error("Could not find the 'R' executable next to Rscript; cannot run R CMD INSTALL.")
        return False

    userlib_result = _run_r_expr(
        rscript_path,
        'userlib <- Sys.getenv("R_LIBS_USER"); dir.create(userlib, recursive=TRUE, showWarnings=FALSE); cat(userlib)',
    )
    userlib = (userlib_result.stdout or "").strip()
    if not userlib:
        logger.error("R reported no R_LIBS_USER directory; cannot install SPiP's R packages into a user library.")
        return False
    logger.info(f"Installing pinned R package(s) for SPiP into '{userlib}': {plan}")
    with tempfile.TemporaryDirectory(prefix="spip_cran_") as scratch:
        for name in plan:
            _name, version = _cran_pin(name)
            try:
                tarball = _download_cran_tarball(name, version, Path(scratch))
            except integrity.CheckpointIntegrityError as exc:
                logger.error(
                    f"PIPE-12: the CRAN tarball for '{name}' is not the pinned file; nothing was installed from it: {exc}"
                )
                return False
            except Exception as exc:  # noqa: BLE001 - a network failure leaves the package missing, which the caller reports
                logger.error(f"Could not fetch pinned CRAN package '{name}': {exc}")
                return False
            result = subprocess.run(
                [r_binary, "CMD", "INSTALL", f"--library={userlib}", str(tarball)],
                capture_output=True,
                text=True,
                timeout=max(600, install_timeout_seconds()),
            )
            if result.returncode != 0:
                logger.error(f"R CMD INSTALL of {name} failed: {(result.stderr or result.stdout or '').strip()[-800:]}")
                return False
    return all(is_r_package_installed(rscript_path, p) for p in missing)


def refdata_artifact_id(filename: str) -> str:
    """PIPE-12: manifest id of one downloaded SPiP reference file (`model.RData`, `transcriptome_hg19.RData`, ...). Not
    parameterised by the upstream ref: the digest pins the bytes (and the GitHub files are fetched from a pinned commit)."""
    return f"spip.{filename}"


def _download_file(url: str, dest_path: Path, artifact_id: Optional[str] = None) -> None:
    import requests

    if artifact_id is None:
        raise ValueError("PIPE-12: _download_file requires the manifest artifact id of what it downloads.")
    integrity.require_pinned(artifact_id)  # nothing unpinned is fetched
    require_pinned_github_url(url)  # nothing is fetched from a movable ref either
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(dest_path.name + ".part")
    with requests.get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        with open(tmp_path, "wb") as fh:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    fh.write(chunk)
    # PIPE-12: the downloaded bytes are verified BEFORE they take the real name; a mismatch deletes the temp download and raises.
    try:
        integrity.verify_file(tmp_path, artifact_id)
    except integrity.CheckpointIntegrityError:
        tmp_path.unlink(missing_ok=True)
        raise
    tmp_path.replace(dest_path)


def prepare_runtime_dir(cache_dir: Path, genome: str = DEFAULT_GENOME) -> Path:
    """
    Assembles `cache_dir/runtime/`: a copy of the vendored R source
    (`vendor/`, this package's own `__init__.py` explains why it's a
    copy rather than running in place -- keeps the git-tracked vendor/
    tree pristine, downloaded data never gets mixed into source
    control, same separation `pipeline.models.cache.WeightCache`
    already enforces for every other plugin) plus the downloaded
    reference-data files SPiPv2.1_main.r hardcodes as living in
    `<script_dir>/RefFiles/` relative to wherever it's invoked from
    (confirmed by reading its own `scriptPath`/`inputref` derivation --
    there is no CLI override for these, unlike `--transcriptome`).
    Idempotent: skips work already done (source copy, each downloaded
    file) so repeated calls across a run are cheap.
    """
    runtime_dir = cache_dir / "runtime"
    ref_dir = runtime_dir / "RefFiles"
    ref_dir.mkdir(parents=True, exist_ok=True)

    main_script_dest = runtime_dir / _MAIN_SCRIPT_NAME
    if not main_script_dest.is_file():
        shutil.copy2(_VENDOR_DIR / _MAIN_SCRIPT_NAME, main_script_dest)

    driver_script_dest = runtime_dir / _DRIVER_SCRIPT_NAME
    if not driver_script_dest.is_file():
        shutil.copy2(_VENDOR_DIR / _DRIVER_SCRIPT_NAME, driver_script_dest)

    vendor_ref_dir = _VENDOR_DIR / "RefFiles"
    for item in vendor_ref_dir.iterdir():
        dest = ref_dir / item.name
        if item.is_dir():
            if not dest.is_dir():
                shutil.copytree(item, dest)
        elif not dest.is_file():
            shutil.copy2(item, dest)

    # PIPE-12: each downloaded reference file is pinned. One that is already on disk is VERIFIED here (reuse), never trusted for
    # existing; a mismatch raises and the file is left for the operator. Every file is checked to be pinned BEFORE any is fetched, so
    # an unpinned genome is refused without downloading the files that happen to be pinned.
    refseq_filename = f"dataRefSeq{genome}.RData"
    transcriptome_filename = f"transcriptome_{genome}.RData"
    wanted = [(filename, _GITHUB_RAW_BASE + relative_url) for filename, relative_url in _GITHUB_REFDATA_FILES.items()]
    wanted.append((refseq_filename, _GITHUB_RAW_BASE + f"RefFiles/{refseq_filename}"))
    wanted.append((transcriptome_filename, _SOURCEFORGE_TRANSCRIPTOME_TEMPLATE.format(genome=genome)))
    for filename, _url in wanted:
        integrity.require_pinned(refdata_artifact_id(filename))
        require_pinned_github_url(_url)

    for filename, url in wanted:
        dest = ref_dir / filename
        artifact_id = refdata_artifact_id(filename)
        if dest.is_file():
            integrity.verify_file(dest, artifact_id)
            continue
        logger.info(f"Downloading SPiP reference file '{filename}' ...")
        _download_file(url, dest, artifact_id)

    return runtime_dir


def is_runtime_ready(cache_dir: Path, genome: str = DEFAULT_GENOME) -> bool:
    ref_dir = cache_dir / "runtime" / "RefFiles"
    required = [
        "model.RData",
        "RefFiles.RData",
        f"dataRefSeq{genome}.RData",
        f"transcriptome_{genome}.RData",
        "SPiP_libs",
        "VPP_table.txt",
        "VPN_table.txt",
    ]
    runtime_dir = cache_dir / "runtime"
    return (
        (runtime_dir / _MAIN_SCRIPT_NAME).is_file()
        and (runtime_dir / _DRIVER_SCRIPT_NAME).is_file()
        and all((ref_dir / name).exists() for name in required)
    )


def build_minimal_vcf(chrom: str, pos: int, ref: str, alt: str, variant_id: str = ".") -> str:
    """
    Minimal VCF SPiP's own `readVCF` (RefFiles/SPiP_libs/SPiP_functions.r)
    accepts: at least one header line before `#CHROM...` (its own
    header-reading loop reads lines until it finds one starting with
    `#CHROM`), then the standard 8 mandatory VCF columns. Verified
    against the upstream repo's own `testVar.vcf` example, including
    its "chr17"-style (not bare "17") contig naming convention.

    The mitochondrial contig needs its own case: SPiP's underlying
    BSgenome.Hsapiens.UCSC.hg38 reference has no 'chrMT' contig, only
    'chrM' -- a bare re-prefix maps an Ensembl-style 'MT' input to the
    non-existent 'chrMT' (round 15 finding). Fixed here as defence in
    depth, but note this is currently unreachable in practice: SPiP's
    own vendored `RefFiles/getGenomeSequenceFromBSgenome.r` (line ~110)
    filters `chr=="chrM"` OUT of its transcriptome before SPiP ever
    runs, so no MT variant reaches a transcript match regardless of how
    this function spells the contig. Do not read a passing test on this
    function as proof that SPiP works end-to-end for MT -- it doesn't;
    SPiP never gets that far.
    """
    bare = chrom[3:] if chrom.lower().startswith("chr") else chrom
    chrom = "chrM" if bare.upper() in ("M", "MT") else (chrom if chrom.startswith("chr") else f"chr{chrom}")
    return (
        "##fileformat=VCFv4.0\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
        f"{chrom}\t{pos}\t{variant_id}\t{ref}\t{alt}\t.\t.\t.\n"
    )


def run_spip(
    rscript_path: str,
    runtime_dir: Path,
    chrom: str,
    pos: int,
    ref: str,
    alt: str,
    genome: str = DEFAULT_GENOME,
    variant_id: str = ".",
    timeout: int = 600,
) -> str:
    """
    Writes a one-variant VCF and invokes `geper_spip_driver.r` (this
    package's own serial driver -- see `_DRIVER_SCRIPT_NAME`'s comment
    above and the driver script's own header for why it exists instead
    of the vendored `SPiPv2.1_main.r` directly) against it, returning
    the raw tab-delimited output file's text. Output column layout is
    identical to what `SPiPv2.1_main.r` itself would produce in VCF-
    input/text-output mode -- the driver reuses the exact same column
    list, just without going through that script's own broken-on-
    Windows parallel loop.

    No persistent R process: every call here reloads the ~400MB
    combined reference-data set from disk, unlike the in-process
    PyTorch plugins in this family (Enformer/Borzoi/SpliceFormer/
    SpliceBERT), which load once and reuse. Documented in SpipPlugin's
    own docstring, not silently understated.
    """
    with tempfile.TemporaryDirectory(prefix="spip_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        input_vcf = tmp_path / "input.vcf"
        output_txt = tmp_path / "output.txt"
        input_vcf.write_text(build_minimal_vcf(chrom, pos, ref, alt, variant_id), encoding="utf-8")

        cmd = [
            rscript_path,
            str(runtime_dir / _DRIVER_SCRIPT_NAME),
            "--input",
            str(input_vcf),
            "--output",
            str(output_txt),
            "--GenomeAssenbly",
            genome,
            "--runtimeDir",
            str(runtime_dir),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0 or not output_txt.is_file():
            raise RuntimeError(
                f"SPiP subprocess failed (exit {result.returncode}): "
                f"{(result.stderr or result.stdout or '').strip()[:2000]}"
            )
        return output_txt.read_text(encoding="utf-8")
