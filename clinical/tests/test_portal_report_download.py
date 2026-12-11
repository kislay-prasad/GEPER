"""
The patient-facing report, from the wording templates to the patient's download (`GET /portal/me/reports/{id}/document`).

The database cases run on the PRODUCTION default (`clinical_web` under a database-bound tenant). The final-report renderer and
the object store are the in-memory test seams; the patient report's own renderer, the data layer's checks and hash
verification are the real ones. The template wording here is test text, not clinical wording.
"""

# ruff: noqa: F811  (fixtures are imported by name and requested as parameters, the repo idiom)

import base64
import json
import pathlib
import re
import zlib

import pytest

from clinical import data_provenance, final_report, patient_report
from clinical.artifact_store import ArtifactStoreUnavailable
from clinical.data_access import PORTAL_RELEASE_CONSUMER, AuthorizationError, NotFoundError
from clinical.final_report import RenderedFinalReport
from clinical.tests.second_approver import BASIS, PASSWORD
from clinical.tests.test_closure_data16_rpt19_withdrawn_reports import (  # noqa: F401  (fixtures and helpers)
    THE_REFUSAL,
    _retract,
    bound_http,
    owner_conn,
)
from clinical.tests.test_portal_email_login import _login, orgs  # noqa: F401  (fixtures)
from clinical.tests.test_stab_rpt01_final_report import memory_store  # noqa: F401
from clinical.tests.test_w136_trends_retraction import PATIENT_COOKIE, STAFF_COOKIE, _pipeline, vcf  # noqa: F401


# ─── helpers ─────────────────────────────────────────────────────────────────


def _variant(gene, classification, pos=1000, conditions=(), override=None):
    acmg = {"classification": classification}
    if override:
        acmg["clinician_override"] = {"new_classification": override}
    return {
        "variant": {"chrom": "17", "pos": pos, "ref": "C", "alt": "A"},
        "interpretation_result": {"gene_symbol": gene},
        "candidate_interpretation": {"acmg_classification": acmg},
        "clinvar": {
            "match_status": "matched",
            "matched_records": [
                {"variant_match": True, "eligible_for_variant_classification": True, "condition": list(conditions)}
            ]
        },
    }


def _results(*variants):
    return {
        "run_complete": True,
        "review_status": "reviewed",
        "assembly": "GRCh38",
        "variant_count": len(variants),
        "variants": list(variants),
    }


def _template(section):
    if section == "frame":
        return {field: f"Test wording: frame {field}." for field in patient_report._FRAME_FIELDS}
    fields = patient_report._VUS_FIELDS if section == "vus" else patient_report._CATEGORY_FIELDS
    return {field: f"Test wording: {section} {field}." for field in fields}


def _pdf_text(data):
    """The text reportlab drew: each page stream is ASCII85 and zlib encoded, and shows text with `(...) Tj`."""
    pieces = []
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", data, re.S):
        try:
            raw = zlib.decompress(base64.a85decode(stream.strip(), adobe=True))
        except zlib.error:
            continue  # the logo is a JPEG stream, not deflated text
        pieces += re.findall(rb"\(((?:\\.|[^\\()])*)\)\s*Tj", raw)
    # reportlab writes characters outside ASCII (the long dash) as octal escapes
    joined = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), b" ".join(pieces))
    return joined.decode("cp1252").replace("\\(", "(").replace("\\)", ")")


def _build(findings, templates=None, **changes):
    values = {
        "reference": "GPR-TEST00000001",
        "patient_name": "Test Person",
        "patient_dob": "1985-05-05",
        "test": {"name": "Panel", "genes": ["BRCA1"]},
        "assembly": "GRCh38",
        "findings": findings,
        "templates": {s: _template(s) for s in patient_report.SECTIONS} if templates is None else templates,
    }
    return patient_report.build_content(**{**values, **changes})


# ─── the rules, without a database ───────────────────────────────────────────


class TestTemplatesAndFindings:
    @pytest.mark.parametrize(
        "section, field, text",
        [
            ("vus", "meaning", "You have {disease}."),
            ("vus", "heading", "Result for {gene}"),
            ("frame", "introduction", "Report { unclosed"),
            ("negative", "meaning", "No finding in {gene}."),
            ("frame", "introduction", "रिपोर्ट"),
            ("frame", "lab_address", "   "),
        ],
    )
    def test_wording_outside_the_rules_is_refused(self, section, field, text):
        with pytest.raises(patient_report.PatientReportError):
            patient_report.validate_template(section, {**_template(section), field: text})

    def test_the_draft_wording_offered_for_clinical_review_fits_the_rules(self):
        path = pathlib.Path(__file__).resolve().parents[2] / "docs" / "patient_report" / "DRAFT_TEMPLATES_en.json"
        drafts = json.loads(path.read_text(encoding="utf-8"))
        assert sorted(drafts) == sorted(patient_report.SECTIONS)
        for section, body in drafts.items():
            patient_report.validate_template(section, body)

    def test_a_template_has_exactly_its_fields(self):
        with pytest.raises(patient_report.PatientReportError):
            patient_report.validate_template("vus", {**_template("vus"), "extra": "x"})

    def test_an_upheld_override_is_the_classification_shown(self):
        found = patient_report.findings_from_signed_results(
            _results(_variant("BRCA1", "Pathogenic", override="Uncertain Significance"))
        )
        assert [(f["category"], f["classification"]) for f in found] == [("vus", "Uncertain significance")]

    @pytest.mark.parametrize(
        "results",
        [
            {**_results(), "run_complete": False},
            {**_results(), "review_status": "draft"},
            {**_results(_variant("BRCA1", "Pathogenic")), "variant_count": 2},
            _results(_variant("BRCA1", "Risk allele")),
            _results(_variant("BRCA1", None)),
            _results(_variant("", "Pathogenic")),
        ],
    )
    def test_results_that_cannot_be_read_fully_give_no_report(self, results):
        with pytest.raises(patient_report.PatientReportError):
            patient_report.findings_from_signed_results(results)

    def test_each_category_needs_its_own_approved_template(self):
        findings = patient_report.findings_from_signed_results(_results(_variant("BRCA1", "Likely Pathogenic")))
        assert patient_report.sections_needed(findings) == ["frame", "likely_pathogenic"]
        with pytest.raises(patient_report.PatientReportError, match="likely_pathogenic"):
            _build(findings, templates={"frame": _template("frame"), "pathogenic": _template("pathogenic")})
        assert patient_report.sections_needed([]) == ["frame", "negative"]

    def test_a_condition_appears_only_when_the_approver_picks_a_recorded_one(self):
        findings = patient_report.findings_from_signed_results(
            _results(_variant("BRCA1", "Pathogenic", conditions=["Hereditary example syndrome"]))
        )
        key = findings[0]["key"]
        assert _build(findings)["sections"][0]["findings"][0]["conditions"] == []
        chosen = _build(findings, conditions={key: ["Hereditary example syndrome"]})
        assert chosen["sections"][0]["findings"][0]["conditions"] == ["Hereditary example syndrome"]
        for bad in ({key: ["Something else"]}, {"1:1:A>T": []}, {key: "Hereditary example syndrome"}):
            with pytest.raises(patient_report.PatientReportError):
                _build(findings, conditions=bad)

    @pytest.mark.parametrize(
        "recorded, section",
        [
            ("Pathogenic", "pathogenic"),
            ("Likely Pathogenic", "likely_pathogenic"),
            ("Uncertain Significance", "vus"),
            ("Benign", "benign"),
            ("Likely Benign", "likely_benign"),
        ],
    )
    def test_each_classification_has_its_own_section_and_template(self, recorded, section):
        findings = patient_report.findings_from_signed_results(_results(_variant("BRCA1", recorded)))
        assert patient_report.sections_needed(findings) == ["frame", section]
        made = _build(findings, templates={"frame": _template("frame"), section: _template(section)})
        assert [s["category"] for s in made["sections"]] == [section]
        with pytest.raises(patient_report.PatientReportError, match=section):
            _build(findings, templates={"frame": _template("frame")})

    @pytest.mark.parametrize("recorded", ["Pathogenic", "Likely Pathogenic"])
    def test_a_finding_without_a_condition_is_flagged_for_review(self, recorded):
        findings = patient_report.findings_from_signed_results(_results(_variant("BRCA1", recorded)))
        content = _build(findings)
        assert len(content["review_flags"]) == 1 and "record no condition" in content["review_flags"][0]
        text = _pdf_text(patient_report.render_pdf(content, version=1, approval=None))
        assert "Needs clinician review" in text and "MISSING" in text

    @pytest.mark.parametrize("status", ["matched", "position_only", "not_found"])
    def test_an_uncertain_finding_with_no_recorded_condition_is_not_blocked_after_a_completed_check(self, status):
        variant = _variant("BRCA1", "Uncertain Significance")
        variant["clinvar"] = {"match_status": status, "matched_records": []}
        content = _build(patient_report.findings_from_signed_results(_results(variant)))
        assert content["review_flags"] == []
        entry = content["sections"][0]["findings"][0]
        assert entry["conditions"] == [] and entry["condition_statement"] == "Test wording: vus no_condition_statement."
        text = _pdf_text(patient_report.render_pdf(content, version=1, approval=None))
        assert "no_condition_statement" in text and "MISSING" not in text

    @pytest.mark.parametrize("clinvar", [None, {}, {"matched_records": []}, {"match_status": "error", "matched_records": []}])
    def test_an_uncertain_finding_without_a_completed_check_is_missing_information(self, clinvar):
        variant = {**_variant("BRCA1", "Uncertain Significance"), "clinvar": clinvar}
        content = _build(patient_report.findings_from_signed_results(_results(variant)))
        assert "completed ClinVar check" in content["review_flags"][0]
        assert content["sections"][0]["findings"][0]["condition_statement"] is None

    def test_a_recorded_condition_of_an_uncertain_finding_is_never_shown_or_dropped_without_a_decision(self):
        findings = patient_report.findings_from_signed_results(
            _results(_variant("BRCA1", "Uncertain Significance", conditions=["Recorded condition"]))
        )
        undecided = _build(findings)
        assert "state that none is established" in undecided["review_flags"][0]
        assert undecided["sections"][0]["findings"][0]["conditions"] == []
        none = _build(findings, conditions={findings[0]["key"]: []})
        assert none["review_flags"] == [] and none["sections"][0]["findings"][0]["condition_statement"]
        assert "Recorded condition" not in _pdf_text(patient_report.render_pdf(none, version=1, approval=None))

    def test_older_uncertain_wording_without_the_sentence_cannot_release_a_finding_without_a_condition(self):
        templates = {s: _template(s) for s in patient_report.SECTIONS}
        del templates["vus"]["no_condition_statement"]
        findings = patient_report.findings_from_signed_results(_results(_variant("BRCA1", "Uncertain Significance")))
        assert "no sentence" in _build(findings, templates=templates)["review_flags"][0]

    def test_only_synthetic_content_carries_the_watermark_and_is_called_a_test_record(self):
        for kwargs in ({"allow_synthetic_data": True}, {"synthetic_records": True}):
            content = _build([], **kwargs)
            assert content["synthetic"] is True
            approved = patient_report.render_pdf(content, version=1, approval=_APPROVAL)
            text = _pdf_text(approved)
            assert patient_report.SYNTHETIC_WATERMARK in text and "Synthetic test record" in text
            assert patient_report.SYNTHETIC_WATERMARK in _pdf_text(patient_report.render_pdf(content, version=1, approval=None))
        genuine = _build([])
        text = _pdf_text(patient_report.render_pdf(genuine, version=1, approval=_APPROVAL))
        assert genuine["synthetic"] is False and "SYNTHETIC" not in text.upper()
        assert f"{genuine['reference']}  |  Version 1  |  Approved  |  Page 1 of 1" in text

    def test_no_confidentiality_label_is_printed_or_in_the_file_properties(self):
        for approval in (_APPROVAL, None):
            data = patient_report.render_pdf(_build([]), version=1, approval=approval)
            assert "confidential" not in _pdf_text(data).lower() and b"onfidential" not in data

    def test_gene_level_disease_lists_never_name_a_condition(self):
        variant = {**_variant("BRCA1", "Pathogenic"), "orphanet": {"diseases": ["Gene-level disease"]}}
        variant["hpo"] = {"diseases": ["Another gene-level disease"]}
        assert patient_report.findings_from_signed_results(_results(variant))[0]["available_conditions"] == []

    def test_benign_findings_need_no_condition(self):
        findings = patient_report.findings_from_signed_results(
            _results(_variant("TTN", "Benign"), _variant("MYH7", "Likely Benign", pos=2000))
        )
        assert _build(findings)["review_flags"] == []

    @pytest.mark.parametrize("address", ["[Laboratory address not configured]", "A Temporary Synthetic Address"])
    def test_a_stand_in_laboratory_address_is_flagged_unless_development_allows_it(self, address):
        templates = {s: _template(s) for s in patient_report.SECTIONS}
        templates["frame"]["lab_address"] = address
        assert "stand-in text" in _build([], templates=templates)["review_flags"][0]
        assert _build([], templates=templates, allow_synthetic_data=True)["review_flags"] == []

    def test_technical_names_are_only_those_the_signed_results_carry(self):
        variant = _variant("BRCA1", "Pathogenic")
        assert patient_report.findings_from_signed_results(_results(variant))[0]["details"] == {}
        variant["normalization"] = {"hgvs_c": "NM_000000.0:c.1A>G", "hgvs_g": "", "hgvs_p": None}
        variant["transcript"] = {"found": True, "transcript": {"transcript_id": "NM_000000.0"}}
        details = patient_report.findings_from_signed_results(_results(variant))[0]["details"]
        assert details == {"hgvs_c": "NM_000000.0:c.1A>G", "transcript": "NM_000000.0"}

    def test_every_page_has_the_letterhead_the_original_logo_and_its_number(self):
        findings = patient_report.findings_from_signed_results(
            _results(*(_variant(f"GENE{i}", "Pathogenic", pos=1000 + i, conditions=["Example"]) for i in range(30)))
        )
        content = _build(findings, conditions={f["key"]: ["Example"] for f in findings})
        approval = {
            "full_name": "Dr Test Signer",
            "registration_number": "REG-0001",
            "hospital": "Test Hospital",
            "issued_on": "2026-01-02",
            "approved_at": "2026-01-02 03:04 UTC",
        }
        data = patient_report.render_pdf(content, version=2, approval=approval)
        text = _pdf_text(data)
        pages = len(re.findall(rb"/Type /Page\b", data))
        assert pages > 2
        for line in ("Test wording: frame lab_name.", "Test wording: frame lab_address."):
            assert text.count(line) == pages, line
        assert all(f"Page {n} of {pages}" in text for n in range(1, pages + 1))
        assert "2026-01-02 03:04 UTC" in text and patient_report.verification_reference(content) in text
        assert "genetic test report" not in text.lower() and "My GE Report" not in text
        assert b"Test Person" not in data  # not in the file's own properties (page text is compressed)
        embedded = re.findall(rb"/DCTDecode.*?stream\r?\n(.*?)endstream", data, re.S)
        assert len(embedded) == 1  # one copy, used on every page
        assert base64.a85decode(embedded[0].strip(), adobe=True) == patient_report.LOGO_PATH.read_bytes()

    def test_a_very_large_panel_with_many_findings_still_lays_out(self):
        genes = [f"GENE{i:04d}" for i in range(900)]
        findings = patient_report.findings_from_signed_results(
            _results(*(_variant(g, "Benign", pos=1000 + i) for i, g in enumerate(genes[:300])))
        )
        content = _build(findings, test={"name": "Panel", "genes": genes})
        text = _pdf_text(patient_report.render_pdf(content, version=1, approval=None))
        assert "300 genes, listed below" in text and "GENE0899" in text and "GENE0299" in text

    def test_a_name_the_font_cannot_print_stops_the_report(self):
        with pytest.raises(patient_report.PatientReportError):
            _build([], patient_name="रोगी")

    def test_the_draft_is_marked_and_unsigned_and_markup_in_data_is_printed_as_text(self):
        content = _build([], patient_name="A <b>Person</b> & Co")
        text = _pdf_text(patient_report.render_pdf(content, version=1, approval=None))
        assert "NOT APPROVED" in text and "carries no signature" in text
        assert "<b>Person</b>" in text.replace(" ", "")  # drawn in fragments, as text and not as markup
        assert "Test wording: negative meaning." in text


# ─── layout, with wording of realistic length ────────────────────────────────

_APPROVAL = {
    "full_name": "Dr Test Signer",
    "registration_number": "REG-0001",
    "hospital": "Test Hospital",
    "issued_on": "2026-01-02",
    "approved_at": "2026-01-02 03:04 UTC",
}
_CLASSES = ("Pathogenic", "Likely Pathogenic", "Uncertain Significance", "Benign", "Likely Benign")


def _draft_wording():
    path = pathlib.Path(__file__).resolve().parents[2] / "docs" / "patient_report" / "DRAFT_TEMPLATES_en.json"
    wording = json.loads(path.read_text(encoding="utf-8"))
    wording["frame"]["lab_address"] = "1 Example Road\nExample City"
    return wording


def _laid_out(variants, approval=_APPROVAL, **changes):
    """(content, the text of each page with its spaces removed) for a report on these variants."""
    findings = patient_report.findings_from_signed_results(_results(*variants))
    chosen = {
        f["key"]: f["available_conditions"]
        for f in findings
        if f["category"] in patient_report.CONDITION_CATEGORIES and f["available_conditions"]
    }
    content = _build(findings, templates=_draft_wording(), conditions=chosen, **changes)
    data = patient_report.render_pdf(content, version=1, approval=approval)
    pages = []
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", data, re.S):
        text = _pdf_text(b"stream\n" + stream + b"endstream")
        if text:
            pages.append(text.replace(" ", ""))
    assert len(pages) == len(re.findall(rb"/Type /Page\b", data))
    for number, page in enumerate(pages, start=1):
        assert f"Page{number}of{len(pages)}" in page and "confidential" not in page.lower()
        assert "TestPerson" in page and content["reference"] in page  # every page says whose it is
    return content, pages


def _squash(value):
    return value.replace(" ", "")


def _page_with(pages, value):
    found = [page for page in pages if _squash(value) in page]
    assert len(found) == 1, (value, len(found))
    return found[0]


def _assert_ending_together(content, pages):
    last = pages[-1]
    for part in ("Limitations of this test", "General guidance", "Approval and verification", "Verification reference"):
        assert _squash(part) in last, part


def _assert_sections_whole(content, pages):
    """A section of up to three findings has its heading, findings, limitations and next steps on one page."""
    for section in content["sections"]:
        page = _page_with(pages, section["heading"])
        for finding in section["findings"]:
            assert _squash(f"Position: {finding['variant']}") in page, (section["category"], finding["gene"])
        for field in ("limitations", "follow_up"):
            assert _squash(section[field])[:18] in page, (section["category"], field)


def _of_each_class(count=1):
    return [
        _variant(f"GENE{c}{i}", recorded, pos=1000 + 100 * c + i, conditions=["Example condition"])
        for c, recorded in enumerate(_CLASSES)
        for i in range(count)
    ]


class TestLayout:
    def test_one_finding_of_each_class_keeps_every_section_whole(self):
        content, pages = _laid_out(_of_each_class())
        assert len(pages) <= 3
        assert _squash("Likely pathogenic findings") in pages[0]  # page 1 is used, not left half empty
        _assert_sections_whole(content, pages)
        _assert_ending_together(content, pages)

    def test_a_negative_report_is_one_page(self):
        content, pages = _laid_out([])
        assert len(pages) == 1
        _assert_ending_together(content, pages)

    @pytest.mark.parametrize("recorded", _CLASSES)
    def test_a_short_report_is_at_most_two_pages(self, recorded):
        content, pages = _laid_out([_variant("BRCA1", recorded, conditions=["Example condition"])])
        assert len(pages) <= 2
        _assert_sections_whole(content, pages)
        _assert_ending_together(content, pages)

    @pytest.mark.parametrize("count", [2, 3, 8, 30])
    def test_longer_reports_never_split_a_finding(self, count):
        content, pages = _laid_out(_of_each_class(count))
        _assert_ending_together(content, pages)
        for section in content["sections"]:
            for finding in section["findings"]:
                # the card's technical block is on exactly one page, and its gene is named there
                assert finding["gene"] in _page_with(pages, f"Position: {finding['variant']}")
        if count <= 3:
            _assert_sections_whole(content, pages)

    def test_long_names_conditions_and_changes_are_printed_in_full(self):
        gene = "LONGGENENAME" * 6
        condition = "A very long recorded condition name " * 60 + "ENDOFCONDITION"
        variant = _variant(gene, "Pathogenic", conditions=[condition])
        variant["variant"]["ref"] = "ACGT" * 400 + "TTTTGGGG"
        variant["normalization"] = {"hgvs_c": "NM_000000.0:c.1_1600del" + "ACGT" * 200 + "CCCCAAAA"}
        content, pages = _laid_out([variant])
        text = "".join(pages)
        for end in ("ENDOFCONDITION", "TTTTGGGG", "CCCCAAAA"):
            assert end in text, end
        assert text.count("LONGGENENAME") >= 6
        _assert_ending_together(content, pages)

    def test_a_draft_needing_review_is_marked_on_every_page(self):
        findings = patient_report.findings_from_signed_results(
            _results(*(_variant(f"GENE{i}", "Pathogenic", pos=1000 + i) for i in range(12)))
        )
        content = _build(findings, templates=_draft_wording())
        data = patient_report.render_pdf(content, version=1, approval=None)
        pages = len(re.findall(rb"/Type /Page\b", data))
        text = _pdf_text(data)
        assert pages > 1 and len(content["review_flags"]) == 12
        assert text.count("NOT APPROVED") >= pages and "Needs clinician review" in text
        assert "Approval and verification" not in text and "carries no signature" in text


class TestSampleDataStaysOutOfRealReports:
    @pytest.mark.parametrize(
        "changes",
        [
            {"patient_name": "Synthetic Sample Patient"},
            {"test": {"name": "Synthetic Test Panel"}},
        ],
    )
    def test_sample_patient_or_test_details_block_approval(self, changes):
        assert any("Synthetic or sample data" in f for f in _build([], **changes)["review_flags"])
        assert _build([], allow_synthetic_data=True, **changes)["review_flags"] == []

    def test_sample_conditions_and_identifiers_block_approval(self):
        sample_condition = _variant("BRCA1", "Pathogenic", conditions=["Synthetic sample condition A (not a real association)"])
        sample_change = _variant("BRCA1", "Benign")
        sample_change["normalization"] = {"hgvs_c": "NM_000000.0:c.1A>G"}
        for variant in (sample_condition, sample_change):
            findings = patient_report.findings_from_signed_results(_results(variant))
            chosen = (
                {findings[0]["key"]: findings[0]["available_conditions"]} if findings[0]["category"] == "pathogenic" else {}
            )
            flags = _build(findings, conditions=chosen)["review_flags"]
            assert any("Synthetic or sample data" in f for f in flags)

    def test_ordinary_details_are_not_taken_for_sample_data(self):
        assert not patient_report.holds_synthetic_data(
            ["Asha Raman", "Synthetic lethality panel", "Biosynthetic defect", "Dried blood sample", "NM_007294.4:c.68_69del"]
        )


_FABRICATED = "Synthetic sample condition 1 (not a real association)"
_NORMAL_LOOKING = "Hereditary example syndrome"


class TestSyntheticRecordsCannotLookGenuine:
    @staticmethod
    def _made(**mode):
        findings = patient_report.findings_from_signed_results(
            _results(
                _variant("BRCA1", "Pathogenic", pos=1, conditions=[_FABRICATED]),
                _variant("MSH2", "Likely Pathogenic", pos=2, conditions=[_NORMAL_LOOKING]),
                _variant("MYH7", "Uncertain Significance", pos=3),
                _variant("TTN", "Benign", pos=4),
            )
        )
        chosen = {f["key"]: f["available_conditions"] for f in findings if f["available_conditions"]}
        return _build(findings, conditions=chosen, templates=_draft_wording(), **mode)

    @pytest.mark.parametrize("mode", [{"allow_synthetic_data": True}, {"synthetic_records": True}])
    @pytest.mark.parametrize("approval", [_APPROVAL, None])
    def test_no_condition_is_named_and_no_clinical_approval_is_claimed(self, mode, approval):
        content = self._made(**mode)
        entries = [f for s in content["sections"] for f in s["findings"]]
        assert [f["conditions"] for f in entries] == [[], [], [], []]
        assert [f["condition_statement"] for f in entries] == [patient_report.SYNTHETIC_NO_CONDITION] * 3 + [None]
        assert _FABRICATED not in json.dumps(content) and _NORMAL_LOOKING not in json.dumps(content)

        data = patient_report.render_pdf(content, version=1, approval=approval)
        text = _pdf_text(data)
        flat = text.replace(" ", "")
        for value in (_FABRICATED, _NORMAL_LOOKING, "MISSING"):
            assert _squash(value) not in flat, value
        assert text.count("Condition association not supplied") == 3
        assert patient_report.SYNTHETIC_NO_APPROVAL in text
        assert text.count(patient_report.SYNTHETIC_WATERMARK) == len(re.findall(rb"/Type /Page\b", data))
        for claim in (*_APPROVAL.values(), "Approved by", "Approved at", "Approval and verification", "approved this patient",
                      "Synthetic test approval", "|  Approved  |"):
            if claim == _APPROVAL["issued_on"]:
                continue  # the issue date of the test record is printed
            assert claim not in text, claim

    def test_only_a_genuine_record_names_its_condition_and_its_approving_clinician(self):
        findings = patient_report.findings_from_signed_results(
            _results(_variant("BRCA1", "Pathogenic", conditions=[_NORMAL_LOOKING]))
        )
        content = _build(findings, conditions={findings[0]["key"]: [_NORMAL_LOOKING]}, templates=_draft_wording())
        text = _pdf_text(patient_report.render_pdf(content, version=1, approval=_APPROVAL))
        for expected in (_NORMAL_LOOKING, "Approved by", _APPROVAL["full_name"], _APPROVAL["registration_number"]):
            assert expected in text, expected
        for synthetic in ("SYNTHETIC", "Synthetic", "not supplied", "no clinical approval"):
            assert synthetic not in text, synthetic

    def test_a_fabricated_condition_name_blocks_a_genuine_report(self):
        assert any("Synthetic or sample data" in f for f in self._made()["review_flags"])


# ─── the workflow ────────────────────────────────────────────────────────────


class _Renderer:
    """The clinical final-report renderer's seam: signed results holding the variants the test asks for."""

    def __init__(self):
        self.results = _results(_variant("BRCA1", "Pathogenic", conditions=["Hereditary example syndrome"]))

    def __call__(self, payload):
        return RenderedFinalReport(
            results_json=json.dumps(self.results).encode(),
            full_pdf=b"%PDF-1.4 clinical full",
            short_pdf=b"%PDF-1.4 clinical short",
            content_hash="c" * 64,
            renderer_version="fake/1",
        )


@pytest.fixture()
def renderer(monkeypatch, memory_store):
    fake = _Renderer()
    monkeypatch.setattr(final_report, "render_final_report", fake)
    monkeypatch.setattr(final_report, "renderer_available", lambda: True)
    return fake


def _identity(owner_conn, session, number="REG-0001"):
    with owner_conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET full_name = %s, registration_number = %s, hospital = %s WHERE user_id = %s",
            ("Dr Test Signer", number, "Test Hospital", session.user_id),
        )
    owner_conn.commit()


def _report(org, owner_conn, vcf, upto="released", finalise=True, patient="own"):
    """A clinical report of `org`'s patient, with its stored final files unless asked otherwise."""
    dao = org["dao"]
    run = _pipeline(dao, org, org[patient], vcf, upto)
    owner_conn.commit()
    if finalise:
        # the signed report names its signer, so the approver's record must be complete
        _identity(owner_conn, org["approver"])
        dao.finalise_report(org["approver"], run["report_id"])
        owner_conn.commit()
    return run["report_id"]


def _second_pair_of_eyes(org):
    """Another Approver of the same hospital, to approve what the first one wrote."""
    if "reviewer" not in org:
        dao, email = org["dao"], f"wording-reviewer@{org['org_id']}.example"
        user_id = dao.create_user(org["org_id"], email, PASSWORD)
        dao.assign_role(org["staff"], user_id, "Approver", basis=BASIS)
        org["reviewer"] = dao.login(email, org["org_id"], PASSWORD)
    return org["reviewer"]


def _approved_templates(org, owner_conn, sections=patient_report.SECTIONS):
    dao, reviewer = org["dao"], _second_pair_of_eyes(org)
    made = {}
    for section in sections:
        draft = dao.create_patient_report_template(org["staff"], section, _template(section))
        dao.approve_patient_report_template(reviewer, draft["id"], draft["body_sha256"])
        made[section] = draft
    owner_conn.commit()
    return made


_CHOSEN = {"17:1000:C>A": ["Hereditary example syndrome"]}  # the default renderer's one variant


_PATIENT_OF_REPORT = (
    "SELECT o.patient_id FROM reports rep "
    "JOIN interpretations i ON i.org_id = rep.org_id AND i.id = rep.interpretation_id "
    "JOIN vcfs v ON v.org_id = i.org_id AND v.id = i.vcf_id "
    "JOIN sequencing_runs sr ON sr.org_id = v.org_id AND sr.id = v.sequencing_run_id "
    "JOIN samples s ON s.org_id = sr.org_id AND s.sample_id = sr.sample_id "
    "JOIN orders o ON o.org_id = s.org_id AND o.order_id = s.order_id WHERE rep.id = %s"
)


def _subjects(org, owner_conn, report_id):
    """The four records behind a patient report: (subject, id)."""
    org_id, signer = org["approver"].org_id, org["approver"].user_id
    with owner_conn.cursor() as cur:
        cur.execute(_PATIENT_OF_REPORT, (report_id,))
        patient_id = cur.fetchone()[0]
    return [("organisation", org_id), ("laboratory", org_id), ("clinician", signer), ("patient", patient_id)]


def _provenance(org, owner_conn, subject, subject_id, provenance="verified"):
    data_provenance.record(
        owner_conn,
        org_id=org["approver"].org_id,
        subject_type=subject,
        subject_id=subject_id,
        provenance=provenance,
        method="checked in a test",
        reference="TEST-1",
        recorded_by="Test Records Officer",
    )
    owner_conn.commit()


def _verify_all(org, owner_conn, report_id):
    for subject, subject_id in _subjects(org, owner_conn, report_id):
        _provenance(org, owner_conn, subject, subject_id)


def _patient_report(org, owner_conn, report_id, approve=True, conditions=_CHOSEN, verified=True):
    dao, signer = org["dao"], org["approver"]
    if verified:
        _verify_all(org, owner_conn, report_id)
    draft = dao.prepare_patient_report(signer, report_id, conditions)
    if approve:
        dao.approve_patient_report(signer, report_id, draft["content_sha256"])
    owner_conn.commit()
    return draft


def _audit(conn, action, resource_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT outcome, details FROM audit_log WHERE action = %s AND resource_id = %s ORDER BY log_id",
            (action, str(resource_id)),
        )
        rows = cur.fetchall()
    conn.rollback()
    return rows


def _path(report_id):
    return f"/portal/me/reports/{report_id}/document"


def _signed_in(client, tag):
    assert _login(client, f"own.{tag}@portal.example").status_code == 204


NOT_AVAILABLE = (404, {"detail": "report_document_not_available"})


def _answer(response):
    return response.status_code, response.json()


@pytest.mark.bound_tenancy
class TestWordingNeedsTwoPeople:
    def test_the_author_cannot_approve_and_the_wording_read_is_the_wording_approved(self, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        _report(a, owner_conn, vcf)
        dao, author, reviewer = a["dao"], a["staff"], _second_pair_of_eyes(a)
        draft = dao.create_patient_report_template(author, "vus", _template("vus"))
        with pytest.raises(AuthorizationError):
            dao.approve_patient_report_template(author, draft["id"], draft["body_sha256"])
        with pytest.raises(ValueError):
            dao.approve_patient_report_template(reviewer, draft["id"], "0" * 64)
        dao.approve_patient_report_template(reviewer, draft["id"], draft["body_sha256"])
        newer = dao.create_patient_report_template(author, "vus", {**_template("vus"), "meaning": "Revised."})
        dao.approve_patient_report_template(reviewer, newer["id"], newer["body_sha256"])
        states = [(t["version"], t["status"]) for t in dao.list_patient_report_templates(author)]
        assert states == [(1, "retired"), (2, "approved")]

    def test_another_hospital_neither_sees_nor_approves_them(self, orgs, owner_conn, vcf, renderer):
        a, b = orgs["a"], orgs["b"]
        _report(a, owner_conn, vcf)
        _report(b, owner_conn, vcf)
        draft = a["dao"].create_patient_report_template(a["staff"], "vus", _template("vus"))
        owner_conn.commit()
        assert b["dao"].list_patient_report_templates(b["staff"]) == []
        with pytest.raises(NotFoundError):
            b["dao"].approve_patient_report_template(b["approver"], draft["id"], draft["body_sha256"])


@pytest.mark.bound_tenancy
class TestFromDraftToDownload:
    def test_a_sample_signer_cannot_approve_a_real_report(self, orgs, owner_conn, vcf, renderer, monkeypatch):
        monkeypatch.delenv("CLINICAL_PATIENT_REPORT_ALLOW_SYNTHETIC_DATA", raising=False)
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        draft = _patient_report(a, owner_conn, report_id, approve=False)
        assert draft["content"]["review_flags"] == []
        with owner_conn.cursor() as cur:
            cur.execute("UPDATE users SET full_name = %s WHERE user_id = %s", ("Dr Synthetic Signer", a["approver"].user_id))
        owner_conn.commit()
        with pytest.raises(ValueError, match="synthetic or sample data"):
            a["dao"].approve_patient_report(a["approver"], report_id, draft["content_sha256"])
        owner_conn.rollback()
        assert "NOT APPROVED" in _pdf_text(a["dao"].get_patient_report_document(a["approver"], report_id))

    def test_nothing_reaches_the_patient_until_the_signing_approver_approves(
        self, bound_http, orgs, owner_conn, vcf, renderer, memory_store
    ):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _signed_in(bound_http, "a")
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE  # the clinical PDF exists and is not offered

        _approved_templates(a, owner_conn)
        draft = _patient_report(a, owner_conn, report_id, approve=False)
        preview = _pdf_text(a["dao"].get_patient_report_document(a["approver"], report_id))
        assert "NOT APPROVED" in preview and "Dr Test Signer" not in preview
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE
        with pytest.raises(ValueError):
            a["dao"].approve_patient_report(a["approver"], report_id, "0" * 64)

        a["dao"].approve_patient_report(a["approver"], report_id, draft["content_sha256"])
        owner_conn.commit()
        response = bound_http.get(_path(report_id))
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["content-disposition"].startswith('attachment; filename="genetic-report-')
        assert response.content == a["dao"].get_patient_report_document(a["approver"], report_id)
        text = _pdf_text(response.content)
        for expected in (
            "Own a",
            "1985-05-05",
            "BRCA1",
            "Pathogenic",
            "Test wording: pathogenic meaning.",
            "Dr Test Signer",
            "REG-0001",
            "Hereditary example syndrome",
            draft["content"]["reference"],
            "Page 1 of",
        ):
            assert expected in text, expected
        assert "NOT APPROVED" not in text

        # the signed clinical report is exactly what it was, and staff still read it
        clinical, _digest = a["dao"].get_final_report_artifact(a["approver"], report_id, "full-pdf")
        assert clinical == b"%PDF-1.4 clinical full"

        assert [row[0] for row in _audit(owner_conn, "patient_report_approved", report_id)][-1] == "success"
        read = _audit(owner_conn, "portal_report_document_read", report_id)[-1]
        assert read[0] == "success" and read[1]["patient_report_version"] == 1
        with owner_conn.cursor() as cur:
            cur.execute("SELECT templates, signer FROM patient_reports WHERE report_id = %s", (report_id,))
            templates, signer = cur.fetchone()
        owner_conn.rollback()
        assert sorted(templates) == ["frame", "pathogenic"] and templates["pathogenic"]["version"] == 1
        assert signer["registration_number"] == "REG-0001"

    def test_a_negative_result_uses_the_negative_template(self, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        renderer.results = _results()
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn, ("frame", "negative"))
        draft = _patient_report(a, owner_conn, report_id, conditions=None)
        assert [s["category"] for s in draft["content"]["sections"]] == ["negative"]

    def test_a_report_missing_a_condition_cannot_be_approved_or_downloaded(
        self, bound_http, orgs, owner_conn, vcf, renderer
    ):
        a = orgs["a"]
        renderer.results = _results(_variant("BRCA1", "Pathogenic"))
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        draft = _patient_report(a, owner_conn, report_id, approve=False, conditions=None)
        assert draft["review_flags"]
        with pytest.raises(ValueError, match="clinician review"):
            a["dao"].approve_patient_report(a["approver"], report_id, draft["content_sha256"])
        owner_conn.rollback()
        _signed_in(bound_http, "a")
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE

    def test_without_the_approved_template_nothing_is_written(self, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn, ("frame",))
        a["dao"].create_patient_report_template(a["staff"], "pathogenic", _template("pathogenic"))  # drafted, not approved
        with pytest.raises(patient_report.PatientReportError, match="pathogenic"):
            a["dao"].prepare_patient_report(a["approver"], report_id)
        assert a["dao"].get_patient_report(a["approver"], report_id) is None

    def test_a_template_retired_after_the_draft_stops_its_approval(self, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        templates = _approved_templates(a, owner_conn)
        draft = _patient_report(a, owner_conn, report_id, approve=False)
        a["dao"].retire_patient_report_template(a["approver"], templates["pathogenic"]["id"])
        with pytest.raises(ValueError, match="Prepare it again"):
            a["dao"].approve_patient_report(a["approver"], report_id, draft["content_sha256"])

    def test_only_the_approver_who_signed_may_make_it_and_only_for_a_finalised_report(
        self, orgs, owner_conn, vcf, renderer
    ):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        with pytest.raises(AuthorizationError):
            a["dao"].prepare_patient_report(_second_pair_of_eyes(a), report_id)
        unfinalised = _report(a, owner_conn, vcf, finalise=False)
        with pytest.raises(ValueError, match="final signed clinical report"):
            a["dao"].prepare_patient_report(a["approver"], unfinalised)

    def test_withdrawing_the_patient_report_stops_the_download_and_allows_a_new_version(
        self, bound_http, orgs, owner_conn, vcf, renderer
    ):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        _patient_report(a, owner_conn, report_id)
        with pytest.raises(ValueError, match="Withdraw"):
            _patient_report(a, owner_conn, report_id)
        a["dao"].withdraw_patient_report(a["approver"], report_id, "Wording to be corrected")
        owner_conn.commit()
        _signed_in(bound_http, "a")
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE
        assert _patient_report(a, owner_conn, report_id)["version"] > 1
        assert bound_http.get(_path(report_id)).status_code == 200


@pytest.mark.bound_tenancy
class TestNobodyElseAndNothingElse:
    def _ready(self, org, owner_conn, vcf, **kwargs):
        report_id = _report(org, owner_conn, vcf, **kwargs)
        if "templated" not in org:
            _approved_templates(org, owner_conn)
            org["templated"] = True
        _patient_report(org, owner_conn, report_id)
        return report_id

    def test_every_miss_is_the_one_refusal_and_carries_no_document(self, bound_http, orgs, owner_conn, vcf, renderer):
        a, b = orgs["a"], orgs["b"]
        mine = self._ready(a, owner_conn, vcf)
        same_hospital = self._ready(a, owner_conn, vcf, patient="first_patient")
        other_hospital = self._ready(b, owner_conn, vcf)
        unreleased = self._ready(a, owner_conn, vcf, upto="approved")  # patient report approved, clinical never released
        _signed_in(bound_http, "a")
        cookie = bound_http.cookies.get(PATIENT_COOKIE)
        for target in (same_hospital, other_hospital, unreleased, "0" * 32, "not-a-uuid"):
            response = bound_http.get(_path(target))
            assert (response.status_code, response.content) == THE_REFUSAL, target
        assert [row[0] for row in _audit(owner_conn, "portal_report_document_read", unreleased)] == ["denied"]
        bound_http.cookies.clear()
        for jar in ({}, {STAFF_COOKIE: cookie}, {PATIENT_COOKIE: "00000000-0000-0000-0000-000000000000"}):
            response = bound_http.get(_path(mine), cookies=jar)
            assert (response.status_code, response.content) == THE_REFUSAL, jar

    def test_a_retracted_report_gives_the_notice_and_never_the_document(self, bound_http, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = self._ready(a, owner_conn, vcf)
        _signed_in(bound_http, "a")
        _retract(a["dao"], owner_conn, a, report_id)
        response = bound_http.get(_path(report_id))
        assert response.status_code == 410, response.text
        assert response.json()["status"] == "withdrawn"
        assert b"%PDF" not in response.content
        assert [row[0] for row in _audit(owner_conn, "portal_withdrawn_report_read", report_id)] == ["denied"]

    def test_staff_get_no_patient_file_of_a_retracted_report(self, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = self._ready(a, owner_conn, vcf)
        assert a["dao"].get_patient_report_document(a["approver"], report_id) is not None
        _retract(a["dao"], owner_conn, a, report_id)
        assert a["dao"].get_patient_report_document(a["approver"], report_id) is None

    @pytest.mark.parametrize("fault", ["tampered", "missing", "unreachable"])
    def test_bytes_that_cannot_be_proved_are_not_served(
        self, fault, bound_http, orgs, owner_conn, vcf, renderer, memory_store
    ):
        report_id = self._ready(orgs["a"], owner_conn, vcf)
        with owner_conn.cursor() as cur:
            cur.execute("SELECT pdf_key, pdf_version_id FROM patient_reports WHERE report_id = %s", (report_id,))
            key, version = cur.fetchone()
        owner_conn.rollback()
        if fault == "unreachable":
            memory_store.fail_next = ArtifactStoreUnavailable("down")
        else:
            memory_store.tamper_for_test(key, version, b"%PDF-not-the-signed-file" if fault == "tampered" else None)
        _signed_in(bound_http, "a")
        response = bound_http.get(_path(report_id))
        assert _answer(response) == (503, {"detail": "report_document_temporarily_unavailable"})

    def test_a_staff_session_cannot_use_the_patients_read(self, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = self._ready(a, owner_conn, vcf)
        with pytest.raises(AuthorizationError):
            a["dao"].get_my_report_document(a["staff"], report_id)

    def test_the_staff_routes_refuse_the_anonymous_and_the_patient(self, bound_http, orgs, owner_conn, vcf, renderer):
        report_id = self._ready(orgs["a"], owner_conn, vcf)
        _signed_in(bound_http, "a")
        cookie = bound_http.cookies.get(PATIENT_COOKIE)
        bound_http.cookies.clear()
        for jar in ({}, {STAFF_COOKIE: cookie}, {PATIENT_COOKIE: cookie}):
            for path in (
                "/review/patient-report-templates",
                f"/review/reports/{report_id}/patient-report",
                f"/review/reports/{report_id}/patient-report/document",
            ):
                response = bound_http.get(path, cookies=jar)
                assert response.status_code == 401, (path, jar, response.status_code)


@pytest.mark.bound_tenancy
class TestHoldsAndRetentionCoverThePatientFile:
    def _file(self, owner_conn, report_id, store):
        with owner_conn.cursor() as cur:
            cur.execute("SELECT pdf_key, pdf_version_id FROM patient_reports WHERE report_id = %s", (report_id,))
            key, version = cur.fetchone()
        owner_conn.rollback()
        assert key.startswith("patient/")  # outside the clinical files' prefix
        return store.head(key, version)

    @pytest.mark.parametrize("held_first", [False, True])
    def test_a_legal_hold_reaches_it_whether_placed_before_or_after(
        self, held_first, orgs, owner_conn, vcf, renderer, memory_store
    ):
        a = orgs["a"]
        dao = a["dao"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        email = f"legal@{a['org_id']}.example"
        user_id = dao.create_user(a["org_id"], email, PASSWORD)
        dao.assign_role(a["staff"], user_id, "Legal and Privacy", basis=BASIS)
        legal = dao.login(email, a["org_id"], PASSWORD)
        if held_first:
            dao.place_legal_hold(legal, report_id, "dispute", "this report")
        _patient_report(a, owner_conn, report_id)
        if not held_first:
            dao.place_legal_hold(legal, report_id, "dispute", "this report")
        owner_conn.commit()
        assert self._file(owner_conn, report_id, memory_store).legal_hold is True

    @pytest.mark.final_artifact_gate
    def test_the_first_release_extends_its_retention(self, orgs, owner_conn, vcf, renderer, memory_store):
        a = orgs["a"]
        dao = a["dao"]
        report_id = _report(a, owner_conn, vcf, upto="approved")
        _approved_templates(a, owner_conn)
        _patient_report(a, owner_conn, report_id)
        before = self._file(owner_conn, report_id, memory_store).retain_until
        dao._release_report(a["staff"], report_id, consumer=PORTAL_RELEASE_CONSUMER, actor_id=a["staff"].user_id)
        owner_conn.commit()
        assert self._file(owner_conn, report_id, memory_store).retain_until > before


def _summary_path(report_id):
    return f"/portal/me/reports/{report_id}/summary"


@pytest.mark.bound_tenancy
class TestTheSummaryIsTheApprovedWording:
    """`GET /portal/me/reports/{id}/summary`: the same document as the download, as text, under the same conditions."""

    def test_nothing_until_approved_then_exactly_the_approved_wording(self, bound_http, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        draft = _patient_report(a, owner_conn, report_id, approve=False)
        _signed_in(bound_http, "a")
        assert _answer(bound_http.get(_summary_path(report_id))) == NOT_AVAILABLE

        a["dao"].approve_patient_report(a["approver"], report_id, draft["content_sha256"])
        owner_conn.commit()
        response = bound_http.get(_summary_path(report_id))
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["report_id"] == str(report_id)
        assert body["introduction"] == "Test wording: frame introduction."
        assert [s["meaning"] for s in body["sections"]] == ["Test wording: pathogenic meaning."]
        assert body["sections"][0]["findings"][0]["gene"] == "BRCA1"
        # the details printed for a doctor stay in the PDF
        assert sorted(body["sections"][0]["findings"][0]) == ["classification", "condition_statement", "conditions", "gene"]
        read = _audit(owner_conn, "portal_report_summary_read", report_id)[-1]
        assert read[0] == "success" and read[1]["patient_report_version"] == 1

    def test_a_withdrawn_patient_report_has_no_summary(self, bound_http, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        _patient_report(a, owner_conn, report_id)
        a["dao"].withdraw_patient_report(a["approver"], report_id, "Wording to be corrected")
        owner_conn.commit()
        _signed_in(bound_http, "a")
        assert _answer(bound_http.get(_summary_path(report_id))) == NOT_AVAILABLE

    def test_a_retracted_report_gives_the_notice_and_no_wording(self, bound_http, orgs, owner_conn, vcf, renderer):
        a = orgs["a"]
        report_id = _report(a, owner_conn, vcf)
        _approved_templates(a, owner_conn)
        _patient_report(a, owner_conn, report_id)
        _signed_in(bound_http, "a")
        _retract(a["dao"], owner_conn, a, report_id)
        response = bound_http.get(_summary_path(report_id))
        assert response.status_code == 410, response.text
        assert b"Test wording" not in response.content

    def test_every_miss_is_the_one_refusal(self, bound_http, orgs, owner_conn, vcf, renderer):
        a, b = orgs["a"], orgs["b"]
        _approved_templates(a, owner_conn)
        _approved_templates(b, owner_conn)
        mine = _report(a, owner_conn, vcf)
        same_hospital = _report(a, owner_conn, vcf, patient="first_patient")
        other_hospital = _report(b, owner_conn, vcf)
        for org, report_id in ((a, mine), (a, same_hospital), (b, other_hospital)):
            _patient_report(org, owner_conn, report_id)
        _signed_in(bound_http, "a")
        for target in (same_hospital, other_hospital, "0" * 32, "not-a-uuid"):
            response = bound_http.get(_summary_path(target))
            assert (response.status_code, response.content) == THE_REFUSAL, target
        bound_http.cookies.clear()
        response = bound_http.get(_summary_path(mine))
        assert (response.status_code, response.content) == THE_REFUSAL
