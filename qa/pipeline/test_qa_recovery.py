# ruff: noqa: F811, F401, F403, E402, E731, E741, PGH004, B018
"""QA area 12 (logic level): resume / checkpoint guard. Run in py3.12 venv: cd geper && python -m pytest ../qa/pipeline/test_qa_recovery.py -c pytest.ini"""

import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "geper"))
from pipeline import resume_guard as rg  # noqa: E402

VCF = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n1\t100\t.\tA\tG\t50\tPASS\t.\n"


def fp(tmp, text=VCF, asm="GRCh38", samples=("S1",)):
    p = tmp / "x.vcf"
    p.write_text(text)
    return rg.build_fingerprint(str(p), asm, samples)


def doc(f, status="draft"):
    return {"review_status": status, "run_fingerprint": f, "variants": []}


def test_same_input_reuses(tmp_path):
    f = fp(tmp_path)
    assert rg.checkpoint_verdict(doc(f), fp(tmp_path))[0] == "reuse"


def test_changed_vcf_content_supersedes(tmp_path):
    prior = fp(tmp_path)
    new = fp(tmp_path, VCF + "1\t200\t.\tC\tT\t50\tPASS\t.\n")
    assert rg.checkpoint_verdict(doc(prior), new)[0] == "supersede"


def test_one_byte_change_supersedes(tmp_path):
    prior = fp(tmp_path)
    new = fp(tmp_path, VCF.replace("\t50\t", "\t51\t"))
    assert rg.checkpoint_verdict(doc(prior), new)[0] == "supersede"


def test_changed_assembly_supersedes(tmp_path):
    assert rg.checkpoint_verdict(doc(fp(tmp_path, asm="GRCh37")), fp(tmp_path, asm="GRCh38"))[0] == "supersede"


def test_changed_sample_supersedes(tmp_path):
    assert rg.checkpoint_verdict(doc(fp(tmp_path, samples=("A",))), fp(tmp_path, samples=("B",)))[0] == "supersede"


@pytest.mark.parametrize("status", ["in_review", "approved", "final", "released", "returned"])
def test_reviewed_document_is_never_silently_overwritten(tmp_path, status):
    f = fp(tmp_path)
    assert rg.checkpoint_verdict(doc(f, status), f)[0] == "refuse_reviewed"


@pytest.mark.parametrize(
    "bad", [None, [], "str", 5, {}, {"review_status": "draft"}, {"review_status": "draft", "run_fingerprint": "x"}]
)
def test_corrupt_or_foreign_checkpoint_never_reused(tmp_path, bad):
    assert rg.checkpoint_verdict(bad, fp(tmp_path))[0] in ("supersede", "refuse_reviewed")


def test_supersede_moves_aside_never_deletes(tmp_path):
    p = tmp_path / "geper_results.json"
    p.write_text("{}")
    new = rg.supersede(str(p))
    assert not p.exists() and os.path.exists(new) and open(new).read() == "{}"


def test_prior_results_for_other_variants_are_left_behind(tmp_path):
    prior = {
        "variants": [
            {"variant": {"chrom": "1", "pos": 100, "ref": "A", "alt": "G"}},
            {"variant": {"chrom": "9", "pos": 5, "ref": "C", "alt": "T"}},
        ]
    }
    keep, dropped = rg.reusable_results(prior, {("1", 100, "A", "G")})
    assert len(keep) == 1 and dropped == 1
