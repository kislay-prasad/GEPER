"""Bridge step 3: every analysis layer for one sample, after GEPER's small-variant interpretation.

Kim's ``genomic_extensions`` stage (kim_pipeline/pipeline/genomic_extensions) leaves the inputs that the new engines need
(``chrM.mpileup``, ``idxstats.tsv``, ``bcftools_stats.txt``) with a sealed manifest. GEPER leaves ``geper_results.json``.
This module joins them with a **laboratory analysis configuration** into a ``geper-analysis-manifest/1`` and runs
``geper/engines/workflow.py``, which writes ``<geper_output_dir>/genomic_results/`` (one document per layer, the unified
report and a checksummed bundle manifest). The clinical submission worker stores that directory when present.

What the laboratory configuration decides (``geper-lab-analysis-config/1``; paths relative to the file)::

    {
      "schema_version": "geper-lab-analysis-config/1",
      "ordered_layers": ["small_variant", "mitochondrial"],
      "layers": {"mitochondrial": {"caller_config": "mt_caller.json", "qc_config": "mt_qc.json", "rcrs_fasta": "rcrs.fa"}},
      "supplementary": {"aneuploidy": {"config": "aneu.json", "assay_type": "wgs", "baseline": "baseline.json"},
                        "roh": {"assay_type": "wgs"}, "mosaicism": {"config": "mosaic.json"}},
      "sample_qc": {"config": "sample_qc.json", "fingerprint_panel": "panel.tsv"}   # or {"document": "..."}
    }

With ``sample_qc.config`` the workflow computes the sample-QC gate (engines/sample_qc) from GEPER's VCF and, when Kim's
idxstats artefact verifies, the read-count sex evidence. Per-case inputs (declared sex, expected fingerprint, PED) are not
carried by the laboratory configuration; metrics that need them are reported not assessed.

No thresholds are invented here: every engine threshold comes from the laboratory files. Without a laboratory configuration only
the small-variant layer is ordered, which reproduces today's behaviour in the shared format.

Fail-safe: this step never changes Kim's or GEPER's outputs, and its failure does not fail the run; it is recorded on the result
(``genomic_results_error``) so the operator sees it. An extension artefact whose checksum no longer matches Kim's sealed
manifest is not used (the layer then reports unavailable, never negative).
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

LAB_CONFIG_SCHEMA = "geper-lab-analysis-config/1"
ANALYSIS_MANIFEST_SCHEMA = "geper-analysis-manifest/1"
EXTENSIONS_SCHEMA = "kim-genomic-extensions/1"
GENOMIC_RESULTS_DIRNAME = "genomic_results"

_LAB_LAYER_KEYS = {
    "mitochondrial": ("caller_config", "qc_config", "rcrs_fasta"),
}
_LAB_SUPPLEMENTARY_KEYS = {
    "aneuploidy": ("config", "assay_type", "baseline"),
    "roh": ("config", "assay_type"),
    "mosaicism": ("config", "caller_config"),
}


class LabConfigError(ValueError):
    pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _abs_from(base: Path, value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LabConfigError(f"{what} must be a path")
    p = Path(value)
    return str(p if p.is_absolute() else (base / p).resolve())


def load_lab_config(path: str) -> Dict[str, Any]:
    """Read and check a laboratory configuration; every path is returned absolute."""
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LabConfigError(f"cannot read laboratory analysis configuration {p}: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != LAB_CONFIG_SCHEMA:
        raise LabConfigError(f"schema_version must be {LAB_CONFIG_SCHEMA!r}")
    unknown = sorted(set(raw) - {"schema_version", "ordered_layers", "layers", "supplementary", "sample_qc"})
    if unknown:
        raise LabConfigError(f"unknown keys {unknown}")
    base = p.resolve().parent
    ordered = raw.get("ordered_layers", ["small_variant"])
    if not isinstance(ordered, list) or not all(isinstance(x, str) for x in ordered):
        raise LabConfigError("ordered_layers must be a list of layer names")
    layers: Dict[str, Dict[str, Any]] = {}
    for name, block in (raw.get("layers") or {}).items():
        if name not in _LAB_LAYER_KEYS or not isinstance(block, dict):
            raise LabConfigError(
                f"layers.{name}: not configurable from the bridge (supply it in the analysis manifest)"
            )
        bad = sorted(set(block) - set(_LAB_LAYER_KEYS[name]))
        if bad:
            raise LabConfigError(f"layers.{name}: unknown keys {bad}")
        layers[name] = {k: _abs_from(base, v, f"layers.{name}.{k}") for k, v in block.items()}
    supplementary: Dict[str, Dict[str, Any]] = {}
    for name, block in (raw.get("supplementary") or {}).items():
        if name not in _LAB_SUPPLEMENTARY_KEYS or not isinstance(block, dict):
            raise LabConfigError(f"supplementary.{name}: unknown analysis")
        bad = sorted(set(block) - set(_LAB_SUPPLEMENTARY_KEYS[name]))
        if bad:
            raise LabConfigError(f"supplementary.{name}: unknown keys {bad}")
        supplementary[name] = {
            k: (v if k == "assay_type" else _abs_from(base, v, f"supplementary.{name}.{k}")) for k, v in block.items()
        }
    sample_qc = raw.get("sample_qc")
    if sample_qc is not None:
        if not isinstance(sample_qc, dict) or set(sample_qc) not in (
            {"document"},
            {"config"},
            {"config", "fingerprint_panel"},
        ):
            raise LabConfigError(
                "sample_qc must be {'document': path} or {'config': path[, 'fingerprint_panel': path]}"
            )
        sample_qc = {k: _abs_from(base, v, f"sample_qc.{k}") for k, v in sample_qc.items()}
    return {"ordered_layers": list(ordered), "layers": layers, "supplementary": supplementary, "sample_qc": sample_qc}


def verified_extension_artifacts(kim_work_dir: str) -> Tuple[Dict[str, str], List[str]]:
    """``{role: absolute path}`` of Kim's extension artefacts that were produced and still match their recorded sha256.
    Problems (missing manifest, failed artefact, checksum mismatch) are returned, never raised."""
    root = Path(kim_work_dir) / "genomic_extensions"
    manifest_path = root / "extensions_manifest.json"
    if not manifest_path.is_file():
        return {}, ["genomic_extensions_manifest_missing"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"genomic_extensions_manifest_unreadable:{exc}"]
    if not isinstance(manifest, dict) or manifest.get("schema") != EXTENSIONS_SCHEMA:
        return {}, ["genomic_extensions_manifest_schema_unknown"]
    found: Dict[str, str] = {}
    problems: List[str] = []
    for art in manifest.get("artifacts") or []:
        if not isinstance(art, dict):
            continue
        role = str(art.get("role"))
        if art.get("status") != "produced":
            problems.append(f"{role}:{art.get('status')}:{art.get('reason')}")
            continue
        path = (root / str(art.get("path"))).resolve()
        if root.resolve() not in path.parents or not path.is_file():
            problems.append(f"{role}:artifact_missing")
            continue
        if _sha256_file(path) != art.get("sha256"):
            problems.append(f"{role}:sha256_mismatch")
            continue
        found[role] = str(path)
    return found, problems


def build_analysis_manifest(
    *,
    sample_id: str,
    run_id: str,
    assembly: str,
    reference: Mapping[str, Any],
    geper_results_json: str,
    geper_vcf: Optional[str],
    qc_metrics_json: Optional[str],
    caller_manifest: Optional[str],
    kim_work_dir: str,
    lab_config: Optional[Mapping[str, Any]],
) -> Tuple[Dict[str, Any], List[str]]:
    """The analysis manifest for ``engines.workflow`` (absolute paths) and the problems found while assembling it."""
    lab = lab_config or {"ordered_layers": ["small_variant"], "layers": {}, "supplementary": {}, "sample_qc": None}
    artifacts, problems = verified_extension_artifacts(kim_work_dir)
    small_variant: Dict[str, Any] = {"results": geper_results_json}
    for key, value in (("vcf", geper_vcf), ("qc_metrics", qc_metrics_json), ("caller_manifest", caller_manifest)):
        if value and Path(value).is_file():
            small_variant[key] = value
    layers: Dict[str, Any] = {"small_variant": small_variant}
    mt = lab["layers"].get("mitochondrial")
    if mt is not None and "chrm_mpileup" in artifacts:
        layers["mitochondrial"] = dict(mt, input=artifacts["chrm_mpileup"], input_format="mpileup")
    supplementary: Dict[str, Any] = {}
    for name, block in lab["supplementary"].items():
        entry = dict(block)
        if name == "aneuploidy":
            if "idxstats" not in artifacts:
                problems.append("aneuploidy:idxstats_not_available")
                continue
            entry["idxstats"] = artifacts["idxstats"]
        if name == "roh":
            if not geper_vcf:
                problems.append("roh:vcf_not_available")
                continue
            entry["vcf"] = geper_vcf
        supplementary[name] = entry
    manifest: Dict[str, Any] = {
        "schema_version": ANALYSIS_MANIFEST_SCHEMA,
        "sample_id": sample_id,
        "run_id": run_id,
        "assembly": assembly,
        "reference": {k: v for k, v in reference.items() if k in ("name", "version", "fasta_sha256") and v},
        "ordered_layers": list(lab["ordered_layers"]),
        "layers": layers,
        "supplementary": supplementary,
    }
    if lab.get("sample_qc"):
        sample_qc = dict(lab["sample_qc"])
        if "config" in sample_qc:
            if not geper_vcf:
                problems.append("sample_qc:vcf_not_available")  # the workflow then reports the gate as failed
            else:
                sample_qc["vcf"] = geper_vcf
            if "idxstats" in artifacts:
                sample_qc["idxstats"] = artifacts["idxstats"]
        manifest["sample_qc"] = sample_qc
    return manifest, problems


def workflow_command(python_bin: str, manifest_path: str, out_dir: str) -> List[str]:
    return [python_bin, "-m", "engines.workflow", "--manifest", manifest_path, "--out", out_dir]
