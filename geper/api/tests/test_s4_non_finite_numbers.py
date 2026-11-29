"""
WRK-13: a NaN or Infinity in an engine document.

BEFORE: `json.dump` wrote the literals `NaN` / `Infinity` (not valid JSON). The worker loaded them back, and
`record_pipeline_result` bound `json.dumps(run_document)` into a JSONB column that refuses them, so the clinical write failed
on every attempt (classified TRANSIENT and retried): a poison job.

NOW: the results builder nulls them (a NaN score reads as UNAVAILABLE, never as a value), the file is strict JSON, and the
worker's output validation refuses a document that still contains one (a document from an older engine) with a stable code,
instead of letting it reach the database.

No PostgreSQL needed.
"""

import json
import math

import pytest

from api.submission_worker import _contains_non_finite_number, validate_engine_output
from report.json_builder import JSONResultBuilder, null_non_finite


def _strict_loads(text):
    def refuse(constant):
        raise AssertionError(f"non-JSON literal {constant} in the output")

    return json.loads(text, parse_constant=refuse)


class TestNullNonFinite:
    def test_nan_and_both_infinities_become_none_everywhere(self):
        value = {"a": float("nan"), "b": [1.0, float("inf"), {"c": float("-inf")}], "d": (float("nan"), 2)}
        cleaned, count = null_non_finite(value)
        assert cleaned == {"a": None, "b": [1.0, None, {"c": None}], "d": [None, 2]}
        assert count == 4

    def test_finite_values_and_other_types_are_untouched_and_the_input_is_not_mutated(self):
        value = {"x": 1.5, "y": 0.0, "z": "NaN", "w": None, "v": True, "n": [1, 2]}
        before = json.dumps(value)
        cleaned, count = null_non_finite(value)
        assert cleaned == value and count == 0
        assert json.dumps(value) == before

    def test_a_string_that_says_nan_is_not_a_number(self):
        cleaned, count = null_non_finite({"label": "NaN", "other": "Infinity"})
        assert cleaned == {"label": "NaN", "other": "Infinity"} and count == 0


class TestTheBuilderWritesStrictJson:
    def _builder(self, **variant):
        builder = JSONResultBuilder(input_vcf_path="x.vcf")
        builder.variant_results.append({"variant": {"chrom": "1", "pos": 1, "ref": "A", "alt": "G"}, **variant})
        return builder

    def test_build_nulls_a_nan_score(self):
        document = self._builder(score=float("nan")).build()
        assert document["variants"][0]["score"] is None

    def test_write_produces_a_file_every_strict_parser_accepts(self, tmp_path):
        builder = self._builder(score=float("nan"), nested={"v": float("inf")}, ok=0.25)
        path = tmp_path / "geper_results.json"
        builder.write(str(path))
        loaded = _strict_loads(path.read_text(encoding="utf-8"))
        assert loaded["variants"][0]["score"] is None
        assert loaded["variants"][0]["nested"]["v"] is None
        assert loaded["variants"][0]["ok"] == 0.25

    def test_a_non_finite_that_only_appears_through_the_serialiser_default_is_also_nulled(self, tmp_path):
        class Scalar:
            """Stands in for a numpy scalar / tensor: not a float, converted by `_json_default` via .item()."""

            def item(self):
                return float("nan")

        path = tmp_path / "geper_results.json"
        self._builder(score=Scalar()).write(str(path))
        assert _strict_loads(path.read_text(encoding="utf-8"))["variants"][0]["score"] is None

    def test_a_document_with_no_non_finite_numbers_is_written_unchanged(self, tmp_path):
        builder = self._builder(score=0.5, tags=["a", "b"])
        path = tmp_path / "geper_results.json"
        builder.write(str(path))
        assert _strict_loads(path.read_text(encoding="utf-8"))["variants"][0] == {
            "variant": {"chrom": "1", "pos": 1, "ref": "A", "alt": "G"},
            "score": 0.5,
            "tags": ["a", "b"],
        }


class TestTheWorkerRefusesWhatItCannotStore:
    def _good(self, tmp_path):
        vcf = tmp_path / "in.vcf"
        vcf.write_text("x")
        return {
            "run_complete": True,
            "variants": [{"variant": {"chrom": "1"}}],
            "variant_count": 1,
            "review_status": "draft",
            "reviewed_by": None,
            "reviewed_at": None,
            "input_vcf_absolute_path": str(vcf),
        }, str(vcf)

    def test_a_clean_document_has_no_problems(self, tmp_path):
        document, vcf = self._good(tmp_path)
        assert validate_engine_output(document, vcf) == []

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
    def test_a_nan_or_infinity_anywhere_is_a_stable_non_storable_code(self, tmp_path, bad):
        document, vcf = self._good(tmp_path)
        document["variants"][0]["deep"] = {"list": [1, {"score": bad}]}
        assert validate_engine_output(document, vcf) == ["non_finite_number"]

    def test_the_json_literal_NaN_loaded_by_python_is_caught(self, tmp_path):
        document, vcf = self._good(tmp_path)
        loaded = json.loads('{"variants":[{"variant":{},"score":NaN}]}')
        document["variants"] = loaded["variants"]
        assert "non_finite_number" in validate_engine_output(document, vcf)

    def test_the_detector_ignores_strings_and_finite_numbers(self):
        assert _contains_non_finite_number({"a": "NaN", "b": [1, 2.5, None, True]}) is False
        assert _contains_non_finite_number({"a": [math.nan]}) is True
