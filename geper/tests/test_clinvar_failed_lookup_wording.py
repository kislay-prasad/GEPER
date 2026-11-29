"""
A failed ClinVar lookup is not an absent ClinVar record (wording only).

When the ClinVar stage fails, `pipeline/orchestrator.py::_run_clinvar_stage` returns
`{"query": None, "found": False, "error": <text>}`. Four reviewer-facing texts used to describe that as
"no ClinVar record was found" (BP6's reason, the confidence note, the prioritization note, and the
interpretation evidence line). Each now says the lookup failed and that it is not known whether ClinVar holds
a record. These tests pin:

1. the new wording for a FAILED lookup, against the unchanged wording for a SUCCESSFUL lookup that found no
   record (`not_found`), a position-only result, a missing result (`None`/`{}`) and a matched result;
2. that nothing but wording changed: BP6 stays `not_evaluated` with the same strength/direction/category, the
   confidence and priority numbers are identical, and a whole-engine run differs between "failed" and
   "no record" ONLY in strings that name the failed lookup;
3. that `_clinvar_crossref` is untouched (no new stored key) and the version-1/version-2 content hashes do
   not depend on the wording.
"""

import copy
import os
import sys
import unittest

from pipeline.acmg_rules import ACMGRuleEngine
from pipeline.confidence_engine import ConfidenceEngine
from pipeline.interpretation import InterpretationEngine
from pipeline.prioritization_engine import PrioritizationEngine
from report.models import compute_content_hash
from utils.clinvar_records import lookup_failure_detail

_FIXTURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "offline_evidence")
if _FIXTURE_DIR not in sys.path:
    sys.path.insert(0, _FIXTURE_DIR)

from loader import load_fixture  # noqa: E402 -- must follow the sys.path insert above

# The shape the orchestrator stores for a failed ClinVar stage, with the two sanitized messages it really
# produces (`database/clinvar_client.py::_request_json`; neither names a URL).
FAILED = {"query": None, "found": False, "error": "ClinVar request failed after 3 attempts"}
FAILED_OFFLINE = {
    "query": None,
    "found": False,
    "error": "ClinVar request skipped: ClinVar was confirmed offline at startup.",
}
FAILED_EMPTY_ERROR = {"query": None, "found": False, "error": ""}

# A SUCCESSFUL lookup that found nothing at the position.
NOT_FOUND = {
    "query": ["17[chr] AND 43094298[chrpos38]"],
    "found": False,
    "match_status": "not_found",
    "evidence_policy": "clinvar-single-allele-v1",
    "record_count": 0,
    "matched_record_count": 0,
    "context_record_count": 0,
    "records": [],
    "matched_records": [],
    "context_records": [],
    "individual_records_conflict": False,
    "multiple_eligible_records": False,
    "record_type_warnings": [],
    "primary_record": None,
}

_OTHER = {
    "accession": "VCV000054169",
    "uid": "54169",
    "clinical_significance": "Pathogenic",
    "review_status": "reviewed by expert panel",
    "variant_match": False,
}
POSITION_ONLY = {
    **NOT_FOUND,
    "match_status": "position_only",
    "record_count": 1,
    "records": [_OTHER],
}
_MATCHED_RECORD = {
    "accession": "VCV000041804",
    "uid": "41804",
    "clinical_significance": "Benign",
    "review_status": "reviewed by expert panel",
    "variant_match": True,
    "eligible_for_variant_classification": True,
}
MATCHED = {
    **NOT_FOUND,
    "found": True,
    "match_status": "matched",
    "record_count": 2,
    "matched_record_count": 1,
    "records": [_OTHER, _MATCHED_RECORD],
    "matched_records": [_MATCHED_RECORD],
    "primary_record": _MATCHED_RECORD,
}

OLD_BP6_ABSENT = "no ClinVar record was found for this exact variant."
OLD_CONFIDENCE_ABSENT = "No ClinVar record found for this variant."
OLD_PRIORITY_ABSENT = "No ClinVar record found."
OLD_EVIDENCE_ABSENT = "No ClinVar record found; clinical significance is undetermined from this source."

_INTERPRET_KWARGS = (
    "variant_dict",
    "dna_models_used",
    "clinvar_result",
    "dbsnp_result",
    "protein_result",
    "blast_result",
    "alphamissense_result",
    "mmsplice_result",
    "gnomad_result",
    "conservation_result",
    "clingen_result",
    "uniprot_result",
    "interpro_result",
    "alphafold_result",
    "rna_result",
    "ensemble_result",
    "transcript_result",
    "clinvar_codon_result",
    "spliceformer_result",
    "splicebert_result",
    "hpo_result",
    "phenotype_result",
    "functional_evidence_result",
)
_FIXTURE = load_fixture("nuclear_test_with_mt_evidence.json")


def _interpret(label, clinvar_result):
    evidence = copy.deepcopy(_FIXTURE[label]["evidence"])
    evidence["clinvar_result"] = copy.deepcopy(clinvar_result)
    return InterpretationEngine().interpret(**{name: evidence[name] for name in _INTERPRET_KWARGS})


def _differences(left, right, path=""):
    """(path, left, right) for every leaf that differs; a structural difference is reported at its parent."""
    if isinstance(left, dict) and isinstance(right, dict) and left.keys() == right.keys():
        return [d for k in left for d in _differences(left[k], right[k], f"{path}/{k}")]
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [d for i, (a, b) in enumerate(zip(left, right)) for d in _differences(a, b, f"{path}[{i}]")]
    return [] if left == right else [(path, left, right)]


class TestLookupFailureDetail(unittest.TestCase):
    def test_a_recorded_error_is_a_failure_and_returns_its_text(self):
        self.assertEqual(lookup_failure_detail(FAILED), "ClinVar request failed after 3 attempts")
        self.assertIn("confirmed offline", lookup_failure_detail(FAILED_OFFLINE))

    def test_an_empty_or_blank_error_is_still_a_failure(self):
        # `is not None`, not truthiness -- the same rule as report_generator._render_clinvar.
        self.assertEqual(lookup_failure_detail(FAILED_EMPTY_ERROR), "no detail returned")
        self.assertEqual(lookup_failure_detail({"error": "   "}), "no detail returned")

    def test_a_non_text_error_is_still_a_failure_and_never_raises(self):
        self.assertEqual(lookup_failure_detail({"error": 500}), "500")

    def test_successful_lookups_and_missing_results_are_not_failures(self):
        for result in (NOT_FOUND, POSITION_ONLY, MATCHED, {}, None, {"error": None}, "text", ["error"]):
            with self.subTest(result=result):
                self.assertIsNone(lookup_failure_detail(result))


class TestBp6Reason(unittest.TestCase):
    def test_a_failed_lookup_is_described_as_failed_not_as_absent(self):
        for failed in (FAILED, FAILED_OFFLINE, FAILED_EMPTY_ERROR):
            with self.subTest(error=failed["error"]):
                reason = ACMGRuleEngine._clinvar_not_found_reason(failed)
                self.assertIn("the ClinVar lookup failed", reason)
                self.assertIn("not known whether ClinVar holds a record", reason)
                self.assertNotIn("was found", reason)

    def test_the_failed_lookup_reason_carries_the_recorded_detail(self):
        reason = ACMGRuleEngine._clinvar_not_found_reason(FAILED)
        self.assertIn("ClinVar request failed after 3 attempts", reason)
        self.assertNotIn("http", reason.lower())  # the stored messages never name a URL; the wording adds none

    def test_a_successful_lookup_with_no_record_keeps_the_absent_wording_exactly(self):
        self.assertEqual(ACMGRuleEngine._clinvar_not_found_reason(NOT_FOUND), OLD_BP6_ABSENT)

    def test_missing_results_keep_their_existing_wording_exactly(self):
        for missing in (None, {}):
            self.assertEqual(ACMGRuleEngine._clinvar_not_found_reason(missing), OLD_BP6_ABSENT)

    def test_position_only_wording_is_unchanged(self):
        reason = ACMGRuleEngine._clinvar_not_found_reason(POSITION_ONLY)
        self.assertTrue(reason.startswith("no ClinVar record was found for this exact variant -- 1 other"), reason)

    def test_bp6_stays_not_evaluated_with_unchanged_strength_direction_and_category(self):
        failed = ACMGRuleEngine._bp6(FAILED)
        absent = ACMGRuleEngine._bp6(NOT_FOUND)
        self.assertEqual(failed.status, "not_evaluated")
        for attribute in ("code", "status", "direction", "strength", "category", "evidence_sources", "confidence"):
            self.assertEqual(getattr(failed, attribute), getattr(absent, attribute), attribute)
        self.assertIn("the ClinVar lookup failed", failed.rationale)
        self.assertTrue(failed.rationale.endswith(ACMGRuleEngine._BP6_DEPRECATION_CAVEAT))
        self.assertEqual(
            absent.rationale, "Not evaluated: " + OLD_BP6_ABSENT + " " + ACMGRuleEngine._BP6_DEPRECATION_CAVEAT
        )

    def test_a_matched_benign_record_still_triggers_bp6(self):
        self.assertEqual(ACMGRuleEngine._bp6(MATCHED).status, "triggered")

    def test_the_cross_reference_structure_is_untouched(self):
        # No new stored key: a failed lookup and a missing result keep returning exactly what they always did.
        self.assertEqual(ACMGRuleEngine._clinvar_crossref(FAILED), {"available": False})
        self.assertEqual(ACMGRuleEngine._clinvar_crossref(NOT_FOUND), {"available": False})
        self.assertEqual(ACMGRuleEngine._clinvar_crossref(None), {"available": False})


class TestConfidenceNote(unittest.TestCase):
    def test_failed_versus_absent_wording(self):
        failed = ConfidenceEngine._clinical_quality(FAILED, None, 3.0)
        absent = ConfidenceEngine._clinical_quality(NOT_FOUND, None, 3.0)
        self.assertIn("ClinVar lookup failed (ClinVar request failed after 3 attempts)", failed.rationale)
        self.assertIn("could not be assessed", failed.rationale)
        self.assertNotIn("No ClinVar record found", failed.rationale)
        self.assertIn(OLD_CONFIDENCE_ABSENT, absent.rationale)
        self.assertNotIn("lookup failed", absent.rationale)

    def test_only_the_wording_differs_from_a_successful_empty_lookup(self):
        failed = ConfidenceEngine._clinical_quality(FAILED, None, 3.0)
        absent = ConfidenceEngine._clinical_quality(NOT_FOUND, None, 3.0)
        for attribute in ("category", "weight", "presence", "quality", "contribution", "sources_checked"):
            self.assertEqual(getattr(failed, attribute), getattr(absent, attribute), attribute)

    def test_missing_result_and_position_only_keep_their_wording(self):
        self.assertIn(OLD_CONFIDENCE_ABSENT, ConfidenceEngine._clinical_quality(None, None, 3.0).rationale)
        self.assertIn(OLD_CONFIDENCE_ABSENT, ConfidenceEngine._clinical_quality({}, None, 3.0).rationale)
        self.assertIn(
            "No ClinVar record found for this exact variant",
            ConfidenceEngine._clinical_quality(POSITION_ONLY, None, 3.0).rationale,
        )


class TestPrioritizationNote(unittest.TestCase):
    def test_failed_versus_absent_wording(self):
        failed = PrioritizationEngine._clinical_factor(FAILED, None, 2.0, [])
        absent = PrioritizationEngine._clinical_factor(NOT_FOUND, None, 2.0, [])
        self.assertIn("ClinVar lookup failed (ClinVar request failed after 3 attempts)", failed.rationale)
        self.assertIn("ClinVar evidence unavailable", failed.rationale)
        self.assertNotIn("No ClinVar record found", failed.rationale)
        self.assertIn(OLD_PRIORITY_ABSENT, absent.rationale)

    def test_only_the_wording_differs_from_a_successful_empty_lookup(self):
        reasons_failed, reasons_absent = [], []
        failed = PrioritizationEngine._clinical_factor(FAILED, None, 2.0, reasons_failed)
        absent = PrioritizationEngine._clinical_factor(NOT_FOUND, None, 2.0, reasons_absent)
        for attribute in ("factor", "weight", "value", "contribution", "reason_tag"):
            self.assertEqual(getattr(failed, attribute), getattr(absent, attribute), attribute)
        self.assertEqual(reasons_failed, reasons_absent)

    def test_missing_result_keeps_its_wording(self):
        self.assertIn(OLD_PRIORITY_ABSENT, PrioritizationEngine._clinical_factor(None, None, 2.0, []).rationale)


class TestWholeEngine(unittest.TestCase):
    def test_a_failed_lookup_changes_only_strings_that_name_the_failure(self):
        for label in _FIXTURE:
            with self.subTest(variant=label):
                failed = _interpret(label, FAILED)
                absent = _interpret(label, NOT_FOUND)
                differences = _differences(failed, absent)
                self.assertTrue(differences, "the failed lookup should read differently from an absent record")
                for path, failed_value, absent_value in differences:
                    self.assertIsInstance(failed_value, str, path)
                    self.assertIsInstance(absent_value, str, path)
                    # "Lookup errored" is the explainability engine's own, pre-existing wording for a failed lookup.
                    self.assertRegex(failed_value, r"(?i)lookup (failed|errored)", path)
                    self.assertNotRegex(absent_value, r"(?i)lookup (failed|errored)", path)

    def test_classification_points_criteria_and_confidence_do_not_depend_on_the_wording(self):
        for label in _FIXTURE:
            with self.subTest(variant=label):
                failed = _interpret(label, FAILED)
                absent = _interpret(label, NOT_FOUND)
                for key in (
                    "classification",
                    "net_points",
                    "pathogenic_points",
                    "benign_points",
                    "interpretation_outcome",
                    "combining_rule_trace",
                    "review_required_reasons",
                ):
                    self.assertEqual(failed["acmg_evaluation"][key], absent["acmg_evaluation"][key], key)
                for group in ("triggered_criteria", "not_evaluated_criteria"):
                    self.assertEqual(
                        [c["code"] for c in failed["acmg_evaluation"][group]],
                        [c["code"] for c in absent["acmg_evaluation"][group]],
                        group,
                    )

    def test_bp6_is_not_evaluated_when_the_lookup_fails_and_says_so(self):
        for label in _FIXTURE:
            with self.subTest(variant=label):
                evaluation = _interpret(label, FAILED)["acmg_evaluation"]
                bp6 = evaluation["all_criteria"]["BP6"]
                self.assertEqual(bp6["status"], "not_evaluated")
                self.assertIn("the ClinVar lookup failed", bp6["rationale"])

    def test_the_interpretation_evidence_line_for_a_failed_lookup(self):
        label = next(iter(_FIXTURE))
        failed = " ".join(_interpret(label, FAILED)["supporting_evidence"])
        absent = " ".join(_interpret(label, NOT_FOUND)["supporting_evidence"])
        self.assertIn("ClinVar lookup failed (ClinVar request failed after 3 attempts)", failed)
        self.assertIn("could not be determined from this source", failed)
        self.assertNotIn("No ClinVar record found", failed)
        self.assertIn(OLD_EVIDENCE_ABSENT, absent)


class TestContentHashIndependence(unittest.TestCase):
    @staticmethod
    def _document(bp6_reason):
        return {
            "assembly": "GRCh38",
            "variants": [
                {
                    "variant": {"chrom": "17", "pos": 43094298, "ref": "A", "alt": "C"},
                    "clinvar": copy.deepcopy(FAILED),
                    "interpretation_result": {"gene_symbol": "BRCA1", "acmg_classification": "Uncertain Significance"},
                    "candidate_interpretation": {
                        "acmg_classification": {
                            "classification": "Uncertain Significance",
                            "triggered_criteria": [],
                            "not_evaluated_count": 1,
                            "all_criteria": [{"code": "BP6", "status": "not_evaluated", "reason": bp6_reason}],
                        },
                        "evidence_sources": [],
                        "context_data_sources": [],
                    },
                }
            ],
        }

    def test_version_1_and_version_2_hashes_do_not_depend_on_the_not_evaluated_wording(self):
        old = self._document(OLD_BP6_ABSENT)
        new = self._document("the ClinVar lookup failed (ClinVar request failed after 3 attempts), so ...")
        for version in (1, 2):
            self.assertEqual(compute_content_hash(old, version), compute_content_hash(new, version), version)


if __name__ == "__main__":
    unittest.main()
