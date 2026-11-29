"""RPT-09: a patient-meta file that exists but cannot be read stops the sign-off and is left byte-for-byte as it was."""

import json
import os

import pytest

from review import signoff as s
from tests.test_signoff import _write_run
from utils.exceptions import SignoffError


def _meta_path(output_dir):
    return s._patient_meta_path(output_dir)


@pytest.mark.parametrize("content", ['{"patient_name": "Jane", "consent', "not json at all", "[1, 2, 3]", ""])
def test_an_unreadable_patient_meta_refuses_the_signoff_and_is_not_touched(tmp_path, content):
    out = _write_run(str(tmp_path))
    path = _meta_path(out)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    before_results = open(os.path.join(out, s.RESULTS_FILENAME), "rb").read()

    with pytest.raises(SignoffError) as exc:
        s.approve(out, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")

    assert os.path.basename(path) in str(exc.value) and "Nothing has been changed" in str(exc.value)
    assert open(path, encoding="utf-8").read() == content, "the unreadable file must not be replaced"
    assert open(os.path.join(out, s.RESULTS_FILENAME), "rb").read() == before_results
    assert json.load(open(os.path.join(out, s.RESULTS_FILENAME)))["review_status"] == "draft"


def test_an_absent_patient_meta_is_created_as_before(tmp_path):
    out = _write_run(str(tmp_path))
    s.approve(out, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    assert json.load(open(_meta_path(out)))["physician"]


def test_a_valid_patient_meta_is_merged_and_kept(tmp_path):
    out = _write_run(str(tmp_path))
    with open(_meta_path(out), "w", encoding="utf-8") as fh:
        json.dump({"patient_name": "Jane Roe", "consent": "yes"}, fh)
    s.approve(out, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")
    meta = json.load(open(_meta_path(out)))
    assert meta["patient_name"] == "Jane Roe" and meta["physician"]
