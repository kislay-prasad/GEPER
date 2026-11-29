"""PIPE-14: a REF/genome mismatch found while building the sequence context is surfaced in the variant's errors, with or without
the (optional) normalization stage."""

from unittest import mock

from pipeline.orchestrator import GeperPipeline
from pipeline.sequence_context import SequenceContext, SequenceContextGenerator
from pipeline.vcf_parser import Variant


def _variant(ref="A"):
    return Variant(chrom="17", pos=10, variant_id=".", ref=ref, alt="G", qual=None, filter_status=None)


def _generator(window):
    g = SequenceContextGenerator(assembly="GRCh38")
    g._get_region_cached = mock.MagicMock(return_value=window)
    g.compute_window = mock.MagicMock(return_value=("17", 1, len(window)))
    return g


def test_build_context_records_a_mismatch_and_leaves_a_match_clean():
    window = "C" * 9 + "T" + "C" * 5  # genome base at pos 10 is T
    assert _generator(window).build_context(_variant("A"), 5).reference_mismatch == "VCF REF='A', genome='T'"
    assert _generator(window).build_context(_variant("T"), 5).reference_mismatch is None


def _pipeline():
    p = GeperPipeline.__new__(GeperPipeline)
    p.sequence_context_gen = mock.Mock(assembly="GRCh37")
    return p


def _context(mismatch):
    return SequenceContext("17", 1, 15, 5, "C" * 15, "C" * 15, 9, reference_mismatch=mismatch)


def test_a_mismatch_is_appended_to_the_variant_errors_with_the_assembly():
    errors = []
    _pipeline()._note_sequence_context_reference_check(_context("VCF REF='A', genome='T'"), _variant(), errors)
    assert len(errors) == 1 and "Reference allele mismatch at 17:10" in errors[0] and "GRCh37" in errors[0]


def test_no_mismatch_adds_nothing_and_a_normalization_report_is_not_duplicated():
    errors = []
    _pipeline()._note_sequence_context_reference_check(_context(None), _variant(), errors)
    assert errors == []
    errors = ["Reference allele mismatch at 17:10: already reported by the normalization stage"]
    _pipeline()._note_sequence_context_reference_check(_context("VCF REF='A', genome='T'"), _variant(), errors)
    assert len(errors) == 1
