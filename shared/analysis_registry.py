"""Validated-analysis registry: what each GEPER analysis layer can do today, and whether it is validated.

One reviewed, static row per analysis layer (the layers of shared/genomic_result.py). Each row keeps two independent
axes apart, because collapsing them is how an unvalidated capability gets described as "supported":

  implementation_state   implemented | partially_implemented | missing
                         what code exists, with the components and the features that are and are not there
  validation_state       not_validated | analytically_validated | clinically_validated
                         what evidence exists that the code's output is CORRECT; engineering tests are not validation

``status_label`` combines them into the four words a reader needs: ``clinically_validated`` only when the validation axis says
so, otherwise the implementation state.

How a row may change (enforced by shared/tests/test_analysis_registry.py)
  * Every component and test path must exist in the repository.
  * ``validation_state`` above ``not_validated`` requires ``validation_report`` naming an existing file under docs/validation/.
    No such file exists today, so EVERY layer is ``not_validated``, including the small-variant pipeline: its clinical
    validation (VALIDATION_READINESS_RUBRIC.md domain D1) is unscored. Its reports are drafts that require the human review
    the product's intended use mandates; that is unchanged by this registry.
  * ``clinically_validated`` requires ``implemented`` (a partial implementation cannot be clinically validated).
  * A ``missing`` layer lists no components.

What this registry does NOT do (yet)
  Nothing imports it. It changes no report, no route and no pipeline behaviour. ``validated_for_clinical_reporting`` is the
  gate a unified report will call (a later, separately approved phase); wiring it in today would mark every existing report
  as unvalidated, which is accurate but is a product decision, not an engineering one (docs/GENOMIC_RESULT_FORMAT.md).

Pure stdlib; no I/O at import. ``python -m shared.analysis_registry`` prints the registry as JSON.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional, Tuple

from shared import genomic_result as gr

IMPLEMENTED = "implemented"
PARTIALLY_IMPLEMENTED = "partially_implemented"
MISSING = "missing"
IMPLEMENTATION_STATES: Tuple[str, ...] = (IMPLEMENTED, PARTIALLY_IMPLEMENTED, MISSING)

NOT_VALIDATED = "not_validated"
ANALYTICALLY_VALIDATED = "analytically_validated"
CLINICALLY_VALIDATED = "clinically_validated"
VALIDATION_STATES: Tuple[str, ...] = (NOT_VALIDATED, ANALYTICALLY_VALIDATED, CLINICALLY_VALIDATED)

VALIDATION_REPORT_DIR = "docs/validation/"
AUDIT = "docs/GENOMIC_EXPANSION_AUDIT.md"


@dataclass(frozen=True)
class Component:
    path: str  # repository-relative
    role: str


@dataclass(frozen=True)
class InputRequirement:
    format: str
    description: str
    required: bool


@dataclass(frozen=True)
class AnalysisCapability:
    analysis_type: str
    title: str
    implementation_state: str
    validation_state: str
    validation_report: Optional[str]
    supported_assemblies: Tuple[str, ...]
    input_requirements: Tuple[InputRequirement, ...]
    output_schemas: Tuple[
        str, ...
    ]  # existing schema/ruleset identifiers the layer already emits, then the shared format
    components: Tuple[Component, ...]
    implemented_features: Tuple[str, ...]
    missing_features: Tuple[str, ...]
    evidence_sources: Tuple[str, ...]
    limitations: Tuple[str, ...]
    tests: Tuple[str, ...]  # repository-relative engineering tests (not validation)
    audit_reference: str

    @property
    def status_label(self) -> str:
        if self.validation_state == CLINICALLY_VALIDATED:
            return CLINICALLY_VALIDATED
        return self.implementation_state

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status_label"] = self.status_label
        return d


_NO_VALIDATION_LIMITATION = (
    "Not validated: no analytical or clinical validation study exists for this layer. Engineering tests show the code "
    "behaves as written, not that its results are correct for patients."
)

REGISTRY: Dict[str, AnalysisCapability] = {
    gr.SMALL_VARIANT: AnalysisCapability(
        analysis_type=gr.SMALL_VARIANT,
        title="Small variants (SNV, indel, MNV) with ACMG/AMP interpretation",
        implementation_state=IMPLEMENTED,
        validation_state=NOT_VALIDATED,
        validation_report=None,
        supported_assemblies=("GRCh37", "GRCh38"),
        input_requirements=(
            InputRequirement(
                "VCF 4.x (.vcf / .vcf.gz)",
                "small-variant calls; symbolic ALTs and breakends are skipped and counted",
                True,
            ),
            InputRequirement(
                "FASTQ + reference FASTA", "via kim_pipeline (FreeBayes); the bridge accepts GRCh38 only", False
            ),
            InputRequirement(
                "caller manifest (geper-caller-manifest/1)", "required for any negative-result report", False
            ),
            InputRequirement("QC metrics JSON", "required for any negative-result report", False),
        ),
        output_schemas=(
            "geper_results.json (unversioned)",
            "geper-negative-result/1",
            "geper-findings-classification/1",
            gr.SCHEMA_VERSION,
        ),
        components=(
            Component("kim_pipeline/pipeline/variant_calling/stage.py", "FreeBayes calling + caller manifest"),
            Component("geper/pipeline/vcf_parser.py", "VCF parsing; unanalysed records counted"),
            Component("geper/pipeline/orchestrator.py", "per-variant evidence stages"),
            Component("geper/pipeline/acmg_rules.py", "ACMG/AMP criteria and combination"),
            Component("geper/report/findings_classification.py", "P/LP, VUS, benign, unclassified categories"),
            Component("geper/report/negative_result.py", "fail-closed negative-result pathway"),
        ),
        implemented_features=(
            "19 of 28 ACMG/AMP criteria evaluated per variant (ACMG_CRITERIA_COVERAGE.md)",
            "population, clinical, conservation, protein and splice-prediction evidence with per-source provenance",
            "fail-closed negative-result reports (QC thresholds, caller completion)",
        ),
        missing_features=(
            "9 ACMG/AMP criteria never evaluated (PS2, PS4, PM3, PM6, PP2, PP5, BS2, BP2, BP5)",
            "gVCF, BAM and CRAM input",
        ),
        evidence_sources=(
            "ClinVar",
            "dbSNP",
            "gnomAD",
            "ClinGen",
            "UniProt",
            "InterPro",
            "AlphaFold DB",
            "Ensembl/MANE",
            "HPO",
            "Orphanet",
        ),
        limitations=(
            _NO_VALIDATION_LIMITATION,
            "Structural variants, repeat expansions, deep-intronic/regulatory variants and low-level mosaicism are not excluded.",
        ),
        tests=(
            "geper/tests/test_findings_classification.py",
            "geper/tests/test_negative_result_reports.py",
            "geper/tests/test_acmg_net_points.py",
            "geper/tests/test_variant_normalization.py",
            "kim_pipeline/tests/test_pipeline_variant_calling.py",
        ),
        audit_reference=AUDIT + " section 1.1",
    ),
    gr.COPY_NUMBER_VARIANT: AnalysisCapability(
        analysis_type=gr.COPY_NUMBER_VARIANT,
        title="Copy-number variants",
        implementation_state=PARTIALLY_IMPLEMENTED,
        validation_state=NOT_VALIDATED,
        validation_report=None,
        supported_assemblies=("GRCh37", "GRCh38"),
        input_requirements=(
            InputRequirement(
                "VCF 4.x, uncompressed, from an EXTERNAL approved caller",
                "<DEL> <DUP> <CNV> <CNn> with END or SVLEN; operator declares assembly and record_class 'cnv'",
                True,
            ),
        ),
        output_schemas=("structural_vcf/1 (call-set document)", gr.SCHEMA_VERSION),
        components=(
            Component("clinical/genome_analysis/structural.py", "CNV/SV records and validation"),
            Component("clinical/genome_analysis/structural_vcf.py", "external call-set ingestion"),
            Component("clinical/genome_analysis/visualization.py", "chromosome map layout"),
            Component("clinical/genome_endpoints.py", "clinician API"),
            Component(
                "clinical/migrations/0010_call_sets.sql", "immutable, tenant-scoped storage and caller approvals"
            ),
        ),
        implemented_features=(
            "ingestion and per-record validation (detected / uncertain / unsupported / invalid)",
            "assembly declaration checked against the VCF header",
            "storage with lifecycle, caller approval and retention",
            "clinician chromosome map",
        ),
        missing_features=(
            "CNV detection (no caller in kim_pipeline)",
            "interpretation (ClinGen/ACMG CNV standard, Riggs et al. 2020)",
            "population CNV frequency",
            "inclusion in the interpretation JSON and clinical PDF",
        ),
        evidence_sources=("ClinGen dosage sensitivity (loaded for small variants; not yet used for CNVs)",),
        limitations=(
            _NO_VALIDATION_LIMITATION,
            "A missing copy number is null, never 2; 'no call' is not 'normal'; karyotype is never inferred.",
        ),
        tests=(
            "clinical/tests/test_genome_structural.py",
            "clinical/tests/test_genome_structural_storage.py",
            "clinical/tests/test_callset_dao.py",
            "clinical/tests/test_genome_map_endpoints.py",
        ),
        audit_reference=AUDIT + " section 3.A",
    ),
    gr.STRUCTURAL_VARIANT: AnalysisCapability(
        analysis_type=gr.STRUCTURAL_VARIANT,
        title="Structural variants (deletions, duplications, inversions, insertions, breakends, translocations)",
        implementation_state=PARTIALLY_IMPLEMENTED,
        validation_state=NOT_VALIDATED,
        validation_report=None,
        supported_assemblies=("GRCh37", "GRCh38"),
        input_requirements=(
            InputRequirement(
                "VCF 4.x, uncompressed, from an EXTERNAL approved caller",
                "<DEL> <DUP> <INV> <INS> <BND> <TRA>, bracket and single breakends; operator declares record_class 'sv'",
                True,
            ),
        ),
        output_schemas=("structural_vcf/1 (call-set document)", gr.SCHEMA_VERSION),
        components=(
            Component("clinical/genome_analysis/structural.py", "SV records, breakend pairing"),
            Component("clinical/genome_analysis/structural_vcf.py", "external call-set ingestion"),
            Component("clinical/genome_analysis/visualization.py", "chromosome map layout"),
            Component(
                "clinical/migrations/0010_call_sets.sql", "immutable, tenant-scoped storage and caller approvals"
            ),
        ),
        implemented_features=(
            "ingestion and per-record validation; raw record preserved",
            "breakend pairing without labelling a translocation the source did not call",
            "storage and clinician chromosome map",
        ),
        missing_features=(
            "SV detection (no caller in kim_pipeline)",
            "gene-overlap annotation and interpretation",
            "population SV frequency",
            "inclusion in the interpretation JSON and clinical PDF",
        ),
        evidence_sources=(),
        limitations=(
            _NO_VALIDATION_LIMITATION,
            "Breakpoint imprecision is shown as a range; complex rearrangements are not resolved; no phasing.",
        ),
        tests=(
            "clinical/tests/test_genome_structural.py",
            "clinical/tests/test_genome_analysis.py",
            "clinical/tests/test_callset_lifecycle_db.py",
        ),
        audit_reference=AUDIT + " section 3.A",
    ),
    gr.MITOCHONDRIAL: AnalysisCapability(
        analysis_type=gr.MITOCHONDRIAL,
        title="Mitochondrial DNA variants and heteroplasmy",
        implementation_state=PARTIALLY_IMPLEMENTED,
        validation_state=NOT_VALIDATED,
        validation_report=None,
        supported_assemblies=("GRCh38",),
        input_requirements=(
            InputRequirement("VCF with chrM records", "per-sample allele fraction read as heteroplasmy", True),
            InputRequirement(
                "gnomAD v3.1 chrM snapshot",
                "GEPER_MTDNA_GNOMAD_SNAPSHOT; without it frequency criteria are not_evaluated",
                False,
            ),
        ),
        output_schemas=("geper_results.json variant['mtdna']", gr.SCHEMA_VERSION),
        components=(
            Component("geper/pipeline/mtdna/population.py", "gnomAD-mt population evidence, heteroplasmy context"),
            Component("geper/pipeline/acmg_rules.py", "mtDNA compartment gate (McCormick et al. 2020)"),
            Component("geper/scripts/build_mtdna_snapshot.py", "integrity-checked snapshot builder"),
        ),
        implemented_features=(
            "PM2_Supporting, BA1, BS1 from gnomAD-mt (McCormick et al. 2020 thresholds)",
            "heteroplasmy reported as context (homoplasmic / heteroplasmic / low-level)",
            "nuclear-only criteria and sources gated off for chrM",
        ),
        missing_features=(
            "low-level heteroplasmy detection in kim_pipeline (FreeBayes min-alternate-fraction 0.2)",
            "haplogroup assignment",
            "MITOMAP and HelixMTdb (blocked; docs/MTDNA_EVIDENCE.md)",
            "mtDNA in-silico predictors; large mtDNA deletions",
        ),
        evidence_sources=("gnomAD v3.1 mitochondrial callset", "ClinVar (cross-reference only)"),
        limitations=(
            _NO_VALIDATION_LIMITATION,
            "Population evidence alone cannot reach Likely Pathogenic or Pathogenic; tissue heteroplasmy may differ from blood.",
        ),
        tests=(
            "geper/tests/test_mtdna_population_evidence.py",
            "geper/tests/test_mtdna_compartment_gate.py",
            "geper/tests/test_mtdna_chrom_normalization.py",
        ),
        audit_reference=AUDIT + " section 3.B",
    ),
    gr.REPEAT_EXPANSION: AnalysisCapability(
        analysis_type=gr.REPEAT_EXPANSION,
        title="Repeat expansions (short tandem repeats)",
        implementation_state=MISSING,
        validation_state=NOT_VALIDATED,
        validation_report=None,
        supported_assemblies=(),
        input_requirements=(),
        output_schemas=(gr.SCHEMA_VERSION,),
        components=(),
        implemented_features=(),
        missing_features=("STR genotyping", "locus catalogue with thresholds", "interpretation"),
        evidence_sources=(),
        limitations=("Not implemented: repeat expansions are not assessed by GEPER.",),
        tests=(),
        audit_reference=AUDIT + " section 3.C",
    ),
    gr.RNA: AnalysisCapability(
        analysis_type=gr.RNA,
        title="RNA sequencing (expression, splicing, fusions)",
        implementation_state=MISSING,
        validation_state=NOT_VALIDATED,
        validation_report=None,
        supported_assemblies=(),
        input_requirements=(),
        output_schemas=(gr.SCHEMA_VERSION,),
        components=(),
        implemented_features=(),
        missing_features=(
            "RNA-seq alignment and QC",
            "aberrant splicing from reads",
            "expression outliers",
            "fusion transcripts",
        ),
        evidence_sources=(),
        limitations=(
            "Not implemented: no RNA is analysed. DNA-based splice PREDICTION belongs to the small-variant layer and is not RNA "
            "evidence.",
        ),
        tests=(),
        audit_reference=AUDIT + " section 3.D",
    ),
    gr.METHYLATION: AnalysisCapability(
        analysis_type=gr.METHYLATION,
        title="DNA methylation (imprinting loci, episignatures)",
        implementation_state=MISSING,
        validation_state=NOT_VALIDATED,
        validation_report=None,
        supported_assemblies=(),
        input_requirements=(),
        output_schemas=(gr.SCHEMA_VERSION,),
        components=(),
        implemented_features=(),
        missing_features=("methylation calling input", "imprinting-locus analysis", "episignatures"),
        evidence_sources=(),
        limitations=("Not implemented: methylation is not assessed by GEPER.",),
        tests=(),
        audit_reference=AUDIT + " section 3.E",
    ),
}


def capability(analysis_type: str) -> AnalysisCapability:
    """The registry row for a layer. Raises KeyError for an unknown layer (never a default row)."""
    return REGISTRY[analysis_type]


def validated_for_clinical_reporting(analysis_type: str) -> Tuple[bool, str]:
    """Whether results of this layer may be presented as clinical findings, and why. Unknown layers fail closed."""
    row = REGISTRY.get(analysis_type)
    if row is None:
        return False, "unknown_analysis_type"
    if row.implementation_state == MISSING:
        return False, "not_implemented"
    if row.validation_state == NOT_VALIDATED:
        return False, "not_validated"
    return True, row.validation_state


def presented_section_state(document: Dict[str, Any]) -> Tuple[str, Tuple[str, ...]]:
    """The state a unified report may SHOW for one genomic-result document.

    ``not_tested`` is shown as such. Any other state of a layer that is not validated for clinical reporting is shown as
    ``unavailable`` (its findings are not presented); an invalid document is ``unavailable`` too. Otherwise the derived state.
    """
    problems = gr.validate_document(document)
    if problems:
        return gr.STATE_UNAVAILABLE, ("invalid_document",) + tuple(problems)
    state = document["section_state"]
    if state == gr.STATE_NOT_TESTED:
        return state, tuple(document["section_state_reasons"])
    allowed, reason = validated_for_clinical_reporting(document["analysis_type"])
    if not allowed:
        return gr.STATE_UNAVAILABLE, (f"analysis_{reason}", f"derived_state:{state}")
    return state, tuple(document["section_state_reasons"])


def registry_document() -> Dict[str, Any]:
    return {
        "schema_version": "geper-analysis-registry/1",
        "result_schema_version": gr.SCHEMA_VERSION,
        "layers": [REGISTRY[t].to_dict() for t in gr.ANALYSIS_TYPES],
    }


if __name__ == "__main__":
    print(json.dumps(registry_document(), indent=2))
