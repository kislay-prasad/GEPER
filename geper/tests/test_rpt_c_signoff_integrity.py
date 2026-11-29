"""
RPT-10, RPT-13, RPT-14 and RPT-22: integrity of the local sign-off tooling and the export path (DB-free).

  RPT-10  `approve()` refuses a run that is not a complete engine result (no `run_complete`, no assembly, no sample id, an
          inconsistent variant list), before any write. A complete run, including a complete run with zero variants (a
          negative result), is still signed.
  RPT-14  Deleting `clinical_link.json` must not turn a linked run into an unlinked one. The worker writes a marker beside the
          link; the manifest's `clinical` block and the audit log's clinical entries are further evidence. Any of them with the
          link missing is a hard refusal in every tool, the LIMS export and `status` included.
  RPT-22  A reviewed document with no `content_hash` is not "legacy" when it sits beside a manifest: the publication gate
          refuses it (and a manifest regenerated without the hash).
  RPT-13  The signed files cannot show a retraction. `list-pending` shows what is known (and never "not retracted" when it is
          not known); a retraction recorded by `refresh-revision` refuses the automated consumers.
"""

import copy
import hashlib
import io
import json
import os
from contextlib import redirect_stdout

import pytest

from api import submission_worker as worker
from report import export_lims as lims
from report.export_lims import LIMSExportBlockedError
from review import cli
from review import signoff as s
from review import signoff_status as st
from tests.signing_helpers import sign as _signed_for_test
from tests.test_signoff import _make_document, _write_run
from utils.exceptions import SignoffError

ORG, INTERP, REPORT = (
    "11111111-1111-4111-8111-111111111111",
    "22222222-2222-4222-8222-222222222222",
    "33333333-3333-4333-8333-333333333333",
)


def _write_results(run, mutate):
    path = os.path.join(run, s.RESULTS_FILENAME)
    with open(path, encoding="utf-8") as fh:
        document = json.load(fh)
    mutate(document)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(document, fh)


def _snapshot(run):
    """Every file under `run` and its bytes: a refusal must leave this unchanged."""
    out = {}
    for root, _dirs, files in os.walk(run):
        for name in files:
            full = os.path.join(root, name)
            with open(full, "rb") as fh:
                out[os.path.relpath(full, run)] = hashlib.sha256(fh.read()).hexdigest()
    return out


def _approve(run):
    return s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")


def _document_of(run):
    with open(os.path.join(run, s.RESULTS_FILENAME), encoding="utf-8") as fh:
        return json.load(fh)


def _link(run):
    worker._write_clinical_link(
        run,
        {
            "submission_id": "sub-1",
            "org_id": ORG,
            "order_id": "44444444-4444-4444-8444-444444444444",
            "sample_id": "55555555-5555-4555-8555-555555555555",
            "interpretation_id": INTERP,
            "report_id": REPORT,
            "vcf_id": "66666666-6666-4666-8666-666666666666",
            "submission_key": "k",
        },
    )


# ═══ RPT-10 ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════


def test_the_shared_fixture_is_a_complete_run():
    assert s.structural_completeness_problems(_make_document()) == []


_REMOVALS = {
    "run_complete_absent": (lambda d: d.pop("run_complete"), "run_incomplete"),
    "run_complete_false": (lambda d: d.update(run_complete=False), "run_incomplete"),
    "run_complete_truthy_not_true": (lambda d: d.update(run_complete=1), "run_incomplete"),
    "assembly_absent": (lambda d: d.pop("assembly"), "assembly_missing"),
    "assembly_null": (lambda d: d.update(assembly=None), "assembly_missing"),
    "assembly_blank": (lambda d: d.update(assembly="  "), "assembly_missing"),
    "samples_absent": (lambda d: d.pop("vcf_samples"), "sample_identity_missing"),
    "samples_empty": (lambda d: d.update(vcf_samples=[]), "sample_identity_missing"),
    "sample_blank": (lambda d: d.update(vcf_samples=[""]), "sample_identity_missing"),
    "variants_absent": (lambda d: d.pop("variants"), "variants_not_a_list"),
    "variants_not_a_list": (lambda d: d.update(variants={}), "variants_not_a_list"),
    "variant_count_wrong": (lambda d: d.update(variant_count=99), "variant_count_inconsistent"),
    "variant_count_absent": (lambda d: d.pop("variant_count"), "variant_count_inconsistent"),
    "variant_entry_malformed": (lambda d: d["variants"].__setitem__(0, {"no_variant": 1}), "variant_entry_malformed"),
}


@pytest.mark.parametrize("name", sorted(_REMOVALS))
def test_approve_refuses_an_incomplete_run_and_changes_nothing(tmp_path, name):
    mutate, code = _REMOVALS[name]
    run = _write_run(str(tmp_path))
    _write_results(run, mutate)
    before = _snapshot(run)
    with pytest.raises(SignoffError, match=code):
        _approve(run)
    assert _snapshot(run) == before, "a refused sign-off writes nothing (no PDF, manifest, patient meta or audit log)"
    assert not os.path.exists(os.path.join(run, s.MANIFEST_FILENAME))
    assert not os.path.exists(os.path.join(run, s.AUDIT_LOG_FILENAME))


def test_the_registers_probe_run_is_refused_with_every_code(tmp_path):
    """rpt/mand_probe.py: assembly, vcf_samples, run_complete removed and 0 variants."""
    run = _write_run(str(tmp_path))

    def strip(d):
        for key in (
            "assembly",
            "vcf_samples",
            "run_complete",
            "code_version",
            "model_checkpoints",
            "provenance",
            "qc_metrics",
        ):
            d.pop(key, None)
        d["variants"], d["variant_count"] = [], 0

    _write_results(run, strip)
    with pytest.raises(SignoffError) as raised:
        _approve(run)
    for code in ("run_incomplete", "assembly_missing", "sample_identity_missing"):
        assert code in str(raised.value)


def test_a_complete_run_is_still_signed(tmp_path):
    run = _write_run(str(tmp_path))
    manifest = _approve(run)
    assert manifest["content_hash"] and _document_of(run)["review_status"] == "reviewed"


def test_a_complete_run_with_zero_variants_is_a_negative_result_and_is_signed(tmp_path):
    """DECISION NOTE (RPT-10): zero variants alone is not refused; it is a legitimate negative result."""
    run = _write_run(str(tmp_path))
    _write_results(run, lambda d: d.update(variants=[], variant_count=0))
    assert s.structural_completeness_problems(_document_of(run)) == []
    _approve(run)
    assert _document_of(run)["review_status"] == "reviewed"


# ═══ RPT-14 ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════


def test_the_marker_names_agree_between_the_worker_and_the_signoff_tool():
    assert worker.CLINICAL_LINK_MARKER_FILENAME == s.CLINICAL_LINK_MARKER_FILENAME


def test_the_worker_writes_a_marker_beside_the_link(tmp_path):
    run = str(tmp_path)
    _link(run)
    assert os.path.exists(os.path.join(run, s.CLINICAL_LINK_FILENAME))
    with open(os.path.join(run, s.CLINICAL_LINK_MARKER_FILENAME), encoding="utf-8") as fh:
        marker = json.load(fh)
    assert marker["report_id"] == REPORT and marker["kind"] == "geper_clinical_link_marker"
    assert not [n for n in os.listdir(run) if n.endswith(".tmp")]


def test_a_new_attempt_sets_the_old_marker_aside_with_the_old_link(tmp_path):
    run = str(tmp_path)
    _link(run)
    moved = worker.InterpretationWorker._set_aside_stale_outputs(None, run, 2)
    assert len(moved) == 2
    assert not os.path.exists(os.path.join(run, s.CLINICAL_LINK_FILENAME))
    assert not os.path.exists(os.path.join(run, s.CLINICAL_LINK_MARKER_FILENAME))


def test_a_run_that_was_never_linked_still_reads_as_unlinked_and_signs(tmp_path):
    run = _write_run(str(tmp_path))
    assert s.read_clinical_link(run) is None
    _approve(run)
    assert s.read_clinical_link(run) is None  # its own sign-off (no clinical block) does not make it "linked"


def test_deleting_the_link_of_a_linked_run_makes_approve_refuse_and_change_nothing(tmp_path):
    run = _write_run(str(tmp_path))
    _link(run)
    os.remove(os.path.join(run, s.CLINICAL_LINK_FILENAME))
    before = _snapshot(run)
    with pytest.raises(s.ClinicalLinkMissingError, match="WAS linked"):
        _approve(run)
    assert _snapshot(run) == before


@pytest.mark.parametrize(
    "tool",
    [
        lambda run: s.prepare(run, None, "reason"),
        lambda run: s.finalise(run),
        lambda run: s.record_presented_artifacts(run),
        lambda run: s.override(run, "17:43106534:C>A", "Likely Pathogenic", "r", "dr@example.org"),
        lambda run: s.withdraw(run, "r", "dr@example.org"),
        lambda run: s.refresh_revision(run),
    ],
)
def test_every_tool_refuses_a_linked_run_whose_link_is_gone(tmp_path, tool):
    run = _write_run(str(tmp_path))
    _approve(
        run
    )  # signed first, so `withdraw` has a manifest to act on and is refused for the link, not for its absence
    _link(run)
    os.remove(os.path.join(run, s.CLINICAL_LINK_FILENAME))
    with pytest.raises(s.ClinicalLinkMissingError):
        tool(run)


def test_a_signed_manifest_naming_a_clinical_record_is_enough_evidence(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    path = os.path.join(run, s.MANIFEST_FILENAME)
    manifest = json.load(open(path, encoding="utf-8"))
    manifest["clinical"] = {"report_id": REPORT}
    json.dump(manifest, open(path, "w", encoding="utf-8"))
    with pytest.raises(s.ClinicalLinkMissingError, match="manifest"):
        s.read_clinical_link(run)


def test_an_audit_entry_naming_a_clinical_record_is_enough_evidence(tmp_path):
    run = _write_run(str(tmp_path))
    s._append_audit_log(run, {"action": "prepared_for_review", "report_id": REPORT})
    with pytest.raises(s.ClinicalLinkMissingError, match="audit log"):
        s.read_clinical_link(run)


def test_an_unreadable_audit_log_is_not_evidence_either_way(tmp_path):
    run = _write_run(str(tmp_path))
    with open(os.path.join(run, s.AUDIT_LOG_FILENAME), "wb") as fh:
        fh.write(b"\xff\xfe\x00 not utf-8\n")
    assert s.read_clinical_link(run) is None


def test_the_lims_export_refuses_a_linked_run_whose_link_is_gone(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    out = os.path.join(run, "ok.json")
    lims.export_lims_json(_document_of(run), out, run_dir=run)  # unlinked and signed: exports
    assert os.path.exists(out)
    os.remove(out)
    open(os.path.join(run, s.CLINICAL_LINK_MARKER_FILENAME), "w").write("{}")  # it was linked after all
    with pytest.raises(LIMSExportBlockedError, match="WAS linked"):
        lims.export_lims_json(_document_of(run), out, run_dir=run)
    with pytest.raises(LIMSExportBlockedError, match="WAS linked"):
        lims.export_lims_csv(_document_of(run), os.path.join(run, "x.csv"), run_dir=run)
    assert not os.path.exists(out)


def test_status_never_calls_a_linked_run_with_a_missing_link_unlinked(tmp_path):
    run = _write_run(str(tmp_path))
    _link(run)
    os.remove(os.path.join(run, s.CLINICAL_LINK_FILENAME))
    result = st.run_status(run)
    assert (result.group, result.code) == ("INVESTIGATE", "LINK_FILE_MISSING_BUT_RUN_WAS_LINKED")


# ═══ RPT-22 ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════


def _regenerate_manifest_for(run, drop_hash_from_manifest=True):
    path = os.path.join(run, s.MANIFEST_FILENAME)
    manifest = json.load(open(path, encoding="utf-8"))
    manifest["results_json_sha256"] = s._sha256_file(os.path.join(run, s.RESULTS_FILENAME))
    if drop_hash_from_manifest:
        manifest.pop("content_hash", None)
    # RPT-22: this is the attacker who regenerated the manifest AND holds the signing key (re-signed with the test's own key), so the
    # test still exercises the content-hash gates behind the signature; the key-less forgery is the regression test in
    # test_rpt22_manifest_signing.py.
    json.dump(_signed_for_test(manifest, run), open(path, "w", encoding="utf-8"))


def test_a_signed_run_exports(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    lims.export_lims_json(_document_of(run), os.path.join(run, "ok.json"), run_dir=run)


def test_a_reviewed_document_with_its_hash_dropped_and_a_regenerated_manifest_is_refused(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    _write_results(run, lambda d: d.pop("content_hash"))
    _regenerate_manifest_for(run)
    assert "document_lacks_content_hash" in s._publication_problems(run, _document_of(run))
    out = os.path.join(run, "forged.json")
    with pytest.raises(LIMSExportBlockedError, match="document_lacks_content_hash"):
        lims.export_lims_json(_document_of(run), out, run_dir=run)
    with pytest.raises(LIMSExportBlockedError, match="document_lacks_content_hash"):
        lims.export_lims_csv(_document_of(run), os.path.join(run, "forged.csv"), run_dir=run)
    assert not os.path.exists(out)
    with pytest.raises(SignoffError, match="document_lacks_content_hash"):
        s.require_reviewed(_document_of(run), consumer="LIMS export", output_dir=run)


def test_a_manifest_without_the_hash_is_refused_even_with_the_document_hash_present(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    _regenerate_manifest_for(run)  # document keeps its hash; manifest loses it
    assert "manifest_lacks_content_hash" in s._publication_problems(run, _document_of(run))


def test_a_caller_with_no_directory_keeps_the_documented_document_only_behaviour(tmp_path):
    document = copy.deepcopy(_make_document())
    document.update(review_status="reviewed", reviewed_by="Dr. Old", reviewed_at="2026-08-01T00:00:00+00:00")
    s.require_reviewed(document, consumer="library")  # no hash, no directory: the legacy path, unchanged


# ═══ RPT-13 ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════


def _signed_linked_run(tmp_path, name="linked"):
    run = _write_run(str(tmp_path), name)
    _approve(run)
    _link(run)
    return run


def _row(root, **kwargs):
    (row,) = s.list_pending(str(root), show_all=True, **kwargs)
    return row


def test_a_signed_unlinked_run_has_no_retraction_to_report(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    row = _row(tmp_path)
    assert (row["status"], row["linked"], row["retraction"]) == ("REVIEWED", False, "not_applicable")


def test_a_signed_linked_run_is_never_reported_as_not_retracted_without_a_check(tmp_path):
    _signed_linked_run(tmp_path)
    row = _row(tmp_path)
    assert row["status"] == "REVIEWED" and row["linked"] is True
    assert row["retraction"] == "unknown"
    assert "NOT checked" in row["retraction_note"]


def test_a_retraction_recorded_by_the_last_refresh_replaces_reviewed_in_the_list(tmp_path):
    run = _signed_linked_run(tmp_path)
    json.dump(
        {"is_retracted": True, "checked_at": "2026-11-01T00:00:00+00:00"},
        open(os.path.join(run, s.REVISION_STATUS_FILENAME), "w", encoding="utf-8"),
    )
    row = _row(tmp_path)
    assert (row["status"], row["retraction"], row["retraction_source"]) == (
        "RETRACTED",
        "retracted",
        "last_refresh_file",
    )
    assert s.list_pending(str(tmp_path)) == []  # the default listing is still DRAFT-only


def test_a_refresh_record_that_says_not_retracted_is_not_proof_and_stays_unknown(tmp_path):
    run = _signed_linked_run(tmp_path)
    json.dump({"is_retracted": False}, open(os.path.join(run, s.REVISION_STATUS_FILENAME), "w", encoding="utf-8"))
    assert _row(tmp_path)["retraction"] == "unknown"


class _FakeSession:
    org_id = __import__("uuid").UUID(ORG)
    user_id = __import__("uuid").UUID("77777777-7777-4777-8777-777777777777")


class _FakeAccess:
    def login(self, email, org_id, password, totp):
        return _FakeSession()


CREDS = s.ClinicalCredentials(email="dr@example.org", password="pw")


def _status(retracted):
    from review.revision_status import ReportRevisionStatus

    return ReportRevisionStatus(
        org_id=ORG,
        interpretation_id=INTERP,
        report_id=REPORT,
        report_state="approved",
        checked_at="2026-11-28T00:00:00+00:00",
        revision={"is_retracted": retracted},
    )


@pytest.mark.parametrize("retracted, expected", [(True, "retracted"), (False, "not_retracted")])
def test_with_credentials_the_clinical_service_answers_now(tmp_path, monkeypatch, retracted, expected):
    _signed_linked_run(tmp_path)
    monkeypatch.setattr(s, "_linked_revision_status", lambda dao, session, link: _status(retracted))
    row = _row(tmp_path, clinical_credentials=CREDS, clinical_data_access=_FakeAccess())
    assert (row["retraction"], row["retraction_source"]) == (expected, "clinical_service")
    assert row["status"] == ("RETRACTED" if retracted else "REVIEWED")


def test_a_failed_lookup_is_unknown_never_not_retracted(tmp_path, monkeypatch):
    _signed_linked_run(tmp_path)

    def boom(dao, session, link):
        raise SignoffError("clinical service unreachable")

    monkeypatch.setattr(s, "_linked_revision_status", boom)
    row = _row(tmp_path, clinical_credentials=CREDS, clinical_data_access=_FakeAccess())
    assert row["retraction"] == "unknown" and row["status"] == "REVIEWED"


def test_the_list_command_shows_the_retraction_column_and_says_what_unknown_means(tmp_path):
    _signed_linked_run(tmp_path)
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        assert cli.main(["list-pending", "--search-root", str(tmp_path), "--all"]) == 0
    text = buffer.getvalue()
    assert "retraction" in text.splitlines()[0] and "unknown" in text and "--clinical-email" in text


def test_the_list_command_accepts_clinical_credentials_arguments():
    args = cli.build_arg_parser().parse_args(
        ["list-pending", "--search-root", "x", "--clinical-email", "dr@example.org"]
    )
    assert args.clinical_email == "dr@example.org"


def test_a_retraction_recorded_on_disk_makes_the_export_gate_refuse(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    out = os.path.join(run, "ok.json")
    lims.export_lims_json(_document_of(run), out, run_dir=run)
    os.remove(out)
    json.dump({"is_retracted": True}, open(os.path.join(run, s.REVISION_STATUS_FILENAME), "w", encoding="utf-8"))
    assert s.recorded_retraction(run) is True
    with pytest.raises(LIMSExportBlockedError, match="RETRACTED"):
        lims.export_lims_json(_document_of(run), out, run_dir=run)
    with pytest.raises(SignoffError, match="RETRACTED"):
        s.require_reviewed(_document_of(run), consumer="another consumer", output_dir=run)
    assert not os.path.exists(out)


def test_a_missing_or_unreadable_status_record_is_not_a_retraction(tmp_path):
    run = str(tmp_path)
    assert s.recorded_retraction(run) is False
    open(os.path.join(run, s.REVISION_STATUS_FILENAME), "w").write("{not json")
    assert s.recorded_retraction(run) is False
