"""
B1 PREPARATION, DECISION-INDEPENDENT: CHARACTERISATION of the RPT-10 completeness gate (`signoff.structural_completeness_problems`,
enforced by `signoff.approve` BEFORE any write, local or clinical). These tests PIN TODAY'S EXACT BEHAVIOUR. They do not change the gate and
do not decide anything: no record of the "Option A" for the gate versus the protected C3 driver exists (see
docs/review/B1_RPT10_DECISION_PACKAGE.md), so what is pinned here is what IS, so that whichever decision is taken, the change to these rows
is visible and deliberate.

THE FIVE CASES (each with the exact refusal or success):

  1. LINKED run WITH a sample identity (a VCF with a sample column)   gate passes; `approve` goes on to the clinical service
  2. LINKED run WITHOUT one (a sites-only VCF)                        refused `sample_identity_missing` BEFORE any clinical contact
  3. UNLINKED run with a sample column                               signed
  4. UNLINKED sites-only run                                          refused `sample_identity_missing`; the directory is unchanged
  5. a ZERO-VARIANT complete run (with a sample column)               signed (a negative result is signable); the same run WITHOUT a
                                                                       sample column is refused for the identity alone

and the protected C3 harness's own VCF (an 8-column sites-only VCF) as the real parser reads it: `samples == []`.
"""

from __future__ import annotations

import copy
import json
import os

import pytest

from pipeline.vcf_parser import VCFParser
from review import signoff as s
from tests.test_rpt_c_signoff_integrity import CREDS, _link, _snapshot
from tests.test_signoff import _make_document
from utils.exceptions import SignoffError

C3_SITES_ONLY_VCF = (
    "##fileformat=VCFv4.2\n##reference=GRCh37\n"
    '##INFO=<ID=GENE,Number=1,Type=String,Description="Gene symbol hint">\n'
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
    "17\t41276043\t.\tC\tT\t.\t.\tGENE=BRCA1\n"
    "17\t41276044\t.\tA\tT\t.\t.\tGENE=BRCA1\n"
)
WITH_SAMPLE_VCF = (
    "##fileformat=VCFv4.2\n##reference=GRCh37\n"
    '##INFO=<ID=GENE,Number=1,Type=String,Description="Gene symbol hint">\n'
    '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPATIENT01\n"
    "17\t41276043\t.\tC\tT\t.\t.\tGENE=BRCA1\tGT\t0/1\n"
)


def _run(tmp_path, name, samples, variants=None):
    run = os.path.join(str(tmp_path), name)
    os.makedirs(run)
    document = copy.deepcopy(_make_document())
    document["vcf_samples"] = samples
    if variants is not None:
        document["variants"], document["variant_count"] = variants, len(variants)
    with open(os.path.join(run, s.RESULTS_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(document, fh)
    return run


def _approve(run):
    return s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")


class _Reached(Exception):
    """Raised by the clinical stand-in on its first use: proof that the gate let `approve` go on to the clinical service."""


class _Service:
    def __getattr__(self, name):
        raise _Reached(name)

    def login(self, *args, **kwargs):
        raise _Reached("login")


# ── the protected harness's VCF, read by the engine's own parser ──


def test_the_protected_c3_vcf_is_sites_only_and_the_engines_parser_reads_no_sample(tmp_path):
    """The exact shape the protected driver writes (8 columns, no FORMAT, no sample): the parser's `samples` is empty, and that
    list is what the orchestrator writes to `vcf_samples` (pipeline/orchestrator.py: `vcf_samples=parser.samples`)."""
    path = tmp_path / "c3.vcf"
    path.write_text(C3_SITES_ONLY_VCF, encoding="utf-8")
    parser = VCFParser(str(path))
    parser.parse()
    assert parser.samples == [] and parser.column_names[:8] == ["CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO"]
    assert len(parser.column_names) == 8


def test_a_vcf_with_a_sample_column_gives_the_engine_a_sample_identity(tmp_path):
    path = tmp_path / "s.vcf"
    path.write_text(WITH_SAMPLE_VCF, encoding="utf-8")
    parser = VCFParser(str(path))
    parser.parse()
    assert parser.samples == ["PATIENT01"]


# ── the gate itself, as a pure function ──


@pytest.mark.parametrize(
    "samples, expected",
    [
        (["SAMPLE01"], []),
        ([], ["sample_identity_missing"]),  # what a sites-only VCF produces
        ([""], ["sample_identity_missing"]),
        (["  "], ["sample_identity_missing"]),
        (None, ["sample_identity_missing"]),
    ],
)
def test_the_gate_reports_exactly_sample_identity_missing_for_a_document_with_no_usable_sample(samples, expected):
    document = copy.deepcopy(_make_document())
    document["vcf_samples"] = samples
    assert s.structural_completeness_problems(document) == expected


# ── 3 and 4: UNLINKED ──


def test_case_3_an_unlinked_run_with_a_sample_column_is_signed(tmp_path):
    run = _run(tmp_path, "r", ["PATIENT01"])
    manifest = _approve(run)
    assert manifest["content_hash"] and json.load(open(os.path.join(run, s.RESULTS_FILENAME)))["review_status"] == "reviewed"


def test_case_4_an_unlinked_sites_only_run_is_refused_for_the_sample_identity_and_nothing_is_written(tmp_path):
    run = _run(tmp_path, "r", [])
    before = _snapshot(run)
    with pytest.raises(SignoffError) as caught:
        _approve(run)
    message = str(caught.value)
    assert "sample_identity_missing" in message and "not a complete engine result" in message and "Nothing has been changed" in message
    assert _snapshot(run) == before
    # the message names ONLY that problem: every other structural check passes for the protected harness's document shape
    assert s.structural_completeness_problems(json.load(open(os.path.join(run, s.RESULTS_FILENAME)))) == ["sample_identity_missing"]


# ── 1 and 2: LINKED ──


def test_case_1_a_linked_run_with_a_sample_identity_passes_the_gate_and_goes_on_to_the_clinical_service(tmp_path):
    run = _run(tmp_path, "r", ["PATIENT01"])
    _link(run)
    with pytest.raises(_Reached):
        s.approve(run, clinical_credentials=CREDS, clinical_reason="r", clinical_data_access=_Service())


def test_case_2_a_linked_sites_only_run_is_refused_BEFORE_the_clinical_service_is_touched(tmp_path):
    run = _run(tmp_path, "r", [])
    _link(run)
    before = _snapshot(run)
    with pytest.raises(SignoffError, match="sample_identity_missing"):  # not _Reached: the stand-in was never used
        s.approve(run, clinical_credentials=CREDS, clinical_reason="r", clinical_data_access=_Service())
    assert _snapshot(run) == before


# ── 5: zero variants ──


def test_case_5_a_complete_zero_variant_run_with_a_sample_column_is_a_negative_result_and_is_signed(tmp_path):
    run = _run(tmp_path, "r", ["PATIENT01"], variants=[])
    assert s.structural_completeness_problems(json.load(open(os.path.join(run, s.RESULTS_FILENAME)))) == []
    manifest = _approve(run)
    document = json.load(open(os.path.join(run, s.RESULTS_FILENAME)))
    assert document["review_status"] == "reviewed" and document["variants"] == [] and manifest["variants"] == []


def test_case_5b_a_zero_variant_run_with_no_sample_column_is_refused_for_the_identity_alone(tmp_path):
    run = _run(tmp_path, "r", [], variants=[])
    assert s.structural_completeness_problems(json.load(open(os.path.join(run, s.RESULTS_FILENAME)))) == ["sample_identity_missing"]
    with pytest.raises(SignoffError, match="sample_identity_missing"):
        _approve(run)


def test_the_other_structural_problems_are_independent_of_the_sample_question(tmp_path):
    """Pinned so a change to the SAMPLE rule cannot silently loosen the others (run_incomplete, assembly_missing, variant list)."""
    document = copy.deepcopy(_make_document())
    document.update(vcf_samples=["PATIENT01"], run_complete=False, assembly=None, variant_count=99)
    assert s.structural_completeness_problems(document) == ["run_incomplete", "assembly_missing", "variant_count_inconsistent"]
