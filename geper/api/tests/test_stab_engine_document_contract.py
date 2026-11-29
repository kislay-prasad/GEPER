"""
TST-N10 (offline half): the worker's validator is checked against a document written by the REAL engine writer, and the stand-in
document every other worker test uses is checked against that real shape, so the two cannot drift apart unnoticed.

Every other worker test feeds the worker `standin_engine.valid_engine_document`, which is validated only by the worker's own
validator. This module closes the loop without the network or the heavy engine: `report/json_builder.py::JSONResultBuilder` is
the code `geper/main.py` uses to write `geper_results.json`, and it is cheap to drive directly.

NOT covered (still the opt-in `test_processing_real_engine.py`, which needs the network): that the whole engine, run end to end,
produces what the builder is given.
"""

import json

import pytest

from api.submission_worker import validate_engine_output
from api.tests.standin_engine import valid_engine_document
from report.json_builder import JSONResultBuilder


def _real_document(tmp_path, variants=1, complete=True):
    vcf = tmp_path / "sample.vcf"
    vcf.write_text("##fileformat=VCFv4.2\n")
    builder = JSONResultBuilder(input_vcf_path=str(vcf), assembly="GRCh38")
    for n in range(variants):
        builder.add_variant_result(
            {
                "variant": {"chrom": "1", "pos": 1000 + n, "ref": "A", "alt": "T"},
                "interpretation_result": {"gene_symbol": "REAL"},
            }
        )
    builder.run_complete = complete
    written = builder.write(str(tmp_path / "geper_results.json"))
    with open(written, encoding="utf-8") as fh:
        return json.load(fh), str(vcf)


class TestTheRealWriterSatisfiesTheWorkerContract:
    @pytest.mark.parametrize("variants", [0, 1, 3])
    def test_a_completed_real_document_is_accepted(self, tmp_path, variants):
        document, vcf = _real_document(tmp_path, variants=variants)
        assert validate_engine_output(document, vcf) == []
        assert document["variant_count"] == variants == len(document["variants"])

    def test_a_checkpoint_the_real_writer_produces_mid_run_is_refused(self, tmp_path):
        document, vcf = _real_document(tmp_path, variants=2, complete=False)
        assert "run_incomplete" in validate_engine_output(document, vcf)

    def test_the_real_document_is_always_a_draft(self, tmp_path):
        document, _ = _real_document(tmp_path)
        assert document["review_status"] == "draft" and document["reviewed_by"] is None


class TestTheStandInHasTheRealShape:
    def test_every_key_the_standin_carries_is_a_key_the_real_writer_writes(self, tmp_path):
        real, vcf = _real_document(tmp_path)
        standin = valid_engine_document(vcf)
        extra = set(standin) - set(real)
        assert not extra, f"the stand-in invents keys the real writer never writes: {sorted(extra)}"

    def test_shared_scalar_keys_have_the_same_type_in_both(self, tmp_path):
        real, vcf = _real_document(tmp_path)
        standin = valid_engine_document(vcf)
        for key in sorted(set(standin) & set(real)):
            if real[key] is None or standin[key] is None:
                continue  # an unset optional on one side says nothing about the type
            assert type(real[key]) is type(standin[key]), (
                f"{key}: real {type(real[key]).__name__}, stand-in {type(standin[key]).__name__}"
            )

    def test_the_standin_and_the_real_document_are_both_accepted_and_both_refused_for_the_same_reasons(self, tmp_path):
        real, vcf = _real_document(tmp_path)
        standin = valid_engine_document(vcf)
        assert validate_engine_output(real, vcf) == validate_engine_output(standin, vcf) == []
        for document in (real, standin):
            broken = dict(document, run_complete=False)
            assert validate_engine_output(broken, vcf) == ["run_incomplete"]
            claimed = dict(document, review_status="reviewed")
            assert "engine_output_claims_review" in validate_engine_output(claimed, vcf)
