"""
VF-15: the local UNLINKED sign-off path can print the patient's name, date of birth and gender. This file does NOT change what a report
prints (that is the pending patient-identifier decision, owned by the B5/B6 decision package); it PINS exactly what prints WHERE today,
so any change is deliberate and visible, and records what does not.

THE FACTS (measured here, against the real `approve`, the real renderers and the real exports):

  SOURCE. The identity comes from `geper_patient_meta.json` in the run directory (a lab attaches it; `--patient-meta` at run time feeds
  the draft PDFs the same way). `approve` MERGES its own `physician` into that file and prints what it holds.

  PRINTS the patient name, date of birth, gender and referring physician:
    * the FULL PDF's patient header table ("Patient Name", "Date of Birth", "Gender", "Referring Physician") and its page header
      ("Summary Report -- <patient name>");
    * the SHORT PDF's identity block, and its page header.
    Without a usable `patient_name` BOTH PDFs print the fixed label "De-identified" (the sample id in the page header) and no DOB, gender
    or physician row.

  STORED IN PLAIN TEXT:  `geper_patient_meta.json` (name, DOB, gender, physician, consent) stays in the run directory.

  DOES NOT PRINT OR CONTAIN the name, DOB or gender:  `geper_results.json`, the Markdown report, the sign-off manifest, the audit log, the
    LIMS JSON and CSV exports, `status` (text and JSON), `list-pending`, and what `approve` returns / the CLI prints.

  ONE FINDING TO DECIDE (documented, not changed): the manifest AND the results JSON carry `patient_meta_sha256`, an UNSALTED SHA-256 of
    the printed block (name, DOB, gender, physician). It is not the identifiers, but anyone holding the exported results JSON can CONFIRM
    a guessed name+DOB(+gender, physician) offline (the last test shows it). Whether the binding should be salted, or keyed, or move
    into the manifest only, belongs with the patient-identifier decision.

  A LINKED run's published PDFs are the server's (rendered from what the server holds; the local file contributes only `physician`):
    not assessed beyond reading; the server never receives the local patient-meta file.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from contextlib import redirect_stdout

from pypdf import PdfReader

from report import export_lims as lims
from report.patient_binding import patient_meta_sha256
from report.report_generator import ReportGenerator
from review import cli
from review import signoff as s
from review import signoff_status as st
from tests.test_signoff import _write_run

NAME, DOB, GENDER = "Anita Rao-Vf15Marker", "1984-07-21", "Female"
META = {"patient_name": NAME, "dob": DOB, "gender": GENDER}
IDENTIFIERS = (NAME, DOB, GENDER)


def _text(path):
    return " ".join((page.extract_text() or "") for page in PdfReader(path).pages)


def _flat(text):
    return "".join(text.split())


def _run(tmp_path, meta):
    run = _write_run(str(tmp_path))
    if meta is not None:
        with open(os.path.join(run, s.PATIENT_META_FILENAME), "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
    return run


def _read(run, name):
    with open(os.path.join(run, name), "r", encoding="utf-8") as fh:
        return fh.read()


def _absent(text):
    flat = _flat(text)
    return not any(_flat(i) in flat for i in IDENTIFIERS)


def test_both_signed_pdfs_print_name_dob_gender_and_physician_and_the_page_header_names_the_patient(tmp_path):
    run = _run(tmp_path, META)
    s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    for name in (s.FULL_PDF_FILENAME, s.SHORT_PDF_FILENAME):
        flat = _flat(_text(os.path.join(run, name)))
        for identifier in IDENTIFIERS:
            assert _flat(identifier) in flat, (name, identifier)
        assert _flat("Dr. Rajesh Sharma") in flat  # the referring-physician row carries the SIGNER's attribution string
        assert flat.count(_flat(NAME)) >= 2, f"{name}: the name is in the block AND the page header band"
    full = _text(os.path.join(run, s.FULL_PDF_FILENAME))
    for label in ("Patient Name", "Date of Birth", "Gender", "Referring Physician"):
        assert label in full


def test_without_a_patient_name_both_pdfs_print_the_fixed_label_and_no_dob_gender_or_physician_row(tmp_path):
    run = _run(tmp_path, {"dob": DOB, "gender": GENDER})  # DOB and gender present, NO name: they are not printed
    s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    for name in (s.FULL_PDF_FILENAME, s.SHORT_PDF_FILENAME):
        text = _text(os.path.join(run, name))
        assert "De-identified" in text and _absent(text), name
        assert "Date of Birth" not in text and "Referring Physician" not in text, name


def test_the_run_with_no_metadata_at_all_is_the_de_identified_default(tmp_path):
    run = _run(tmp_path, None)
    s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    for name in (s.FULL_PDF_FILENAME, s.SHORT_PDF_FILENAME):
        text = _text(os.path.join(run, name))
        assert "De-identified" in text and "Patient Name" not in text, name


def test_the_identifiers_are_stored_in_plain_text_in_the_patient_meta_file_and_only_there(tmp_path):
    run = _run(tmp_path, META)
    manifest = s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    stored = json.loads(_read(run, s.PATIENT_META_FILENAME))
    assert (stored["patient_name"], stored["dob"], stored["gender"]) == (NAME, DOB, GENDER) and "physician" in stored
    # nothing else the tool writes or returns carries them
    for name in (s.RESULTS_FILENAME, s.MANIFEST_FILENAME, s.AUDIT_LOG_FILENAME):
        assert _absent(_read(run, name)), name
    assert _absent(json.dumps(manifest, default=str))


def test_the_markdown_report_the_lims_exports_status_list_and_the_cli_output_never_carry_them(tmp_path, capsys):
    run = _run(tmp_path, META)
    s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    document = json.loads(_read(run, s.RESULTS_FILENAME))
    markdown = os.path.join(run, "report.md")
    ReportGenerator().write(document, markdown)
    assert _absent(_read(run, "report.md"))
    json_out, csv_out = os.path.join(run, "lims.json"), os.path.join(run, "lims.csv")
    lims.export_lims_json(document, json_out, run_dir=run)
    lims.export_lims_csv(document, csv_out, run_dir=run)
    assert _absent(_read(run, "lims.json")) and _absent(_read(run, "lims.csv"))
    with open(csv_out, encoding="utf-8", newline="") as fh:
        assert _absent(" ".join(" ".join(row.values()) for row in csv.DictReader(fh)))
    result = st.run_status(run)
    assert _absent(st.format_text(result)) and _absent(json.dumps(result.to_dict(), default=str))
    rows = s.list_pending(str(tmp_path), show_all=True)
    assert _absent(json.dumps(rows, default=str))
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        assert cli.main(["list-pending", "--search-root", str(tmp_path), "--all"]) == 0
    assert _absent(buffer.getvalue())
    capsys.readouterr()
    assert cli.main(["status", run]) in (0, 10, 20, 30)
    assert _absent(capsys.readouterr().out)


def test_FINDING_the_unsalted_binding_digest_in_the_results_json_confirms_a_guessed_name_and_dob_offline(tmp_path):
    """Documented, NOT changed here. `patient_meta_sha256` is in the (exported) results JSON and the manifest. Anyone holding it who
    can guess the printed block can verify the guess; the identifiers themselves are not in it."""
    run = _run(tmp_path, META)
    manifest = s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    document = json.loads(_read(run, s.RESULTS_FILENAME))
    assert document["patient_meta_sha256"] == manifest["patient_meta_sha256"]
    guess = {"patient_name": NAME, "dob": DOB, "gender": GENDER, "physician": manifest_physician(run)}
    assert patient_meta_sha256(guess) == document["patient_meta_sha256"]
    wrong = dict(guess, dob="1984-07-22")
    assert patient_meta_sha256(wrong) != document["patient_meta_sha256"]
    assert hashlib.sha256(b"").hexdigest() != document["patient_meta_sha256"]


def manifest_physician(run):
    return json.loads(_read(run, s.PATIENT_META_FILENAME))["physician"]
