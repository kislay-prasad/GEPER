"""
JOB-15: the bridge stages have a timeout (a hung child no longer blocks the caller for ever) and a zero exit that produced no
`geper_results.json` is a failure, not a success.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bridge.combined_pipeline import BridgeError, run_geper_vcf_to_report  # noqa: E402


def _geper_root(tmp_path, body):
    root = tmp_path / "geper"
    root.mkdir()
    (root / "main.py").write_text(body, encoding="utf-8")
    vcf = tmp_path / "in.vcf"
    vcf.write_text("##fileformat=VCFv4.2\n", encoding="utf-8")
    return root, vcf


def test_a_zero_exit_with_no_results_file_is_a_bridge_error(tmp_path):
    root, vcf = _geper_root(tmp_path, "import sys\nsys.exit(0)\n")
    with pytest.raises(BridgeError, match="produced no geper_results.json"):
        run_geper_vcf_to_report(vcf_path=str(vcf), output_dir=str(tmp_path / "out"), geper_root=root)


def test_a_hung_stage_is_stopped_by_the_timeout(tmp_path, monkeypatch):
    root, vcf = _geper_root(tmp_path, "import time\ntime.sleep(60)\n")
    monkeypatch.setenv("GEPER_BRIDGE_STAGE_TIMEOUT_SECONDS", "1")
    with pytest.raises(BridgeError, match="timed out after 1s"):
        run_geper_vcf_to_report(vcf_path=str(vcf), output_dir=str(tmp_path / "out"), geper_root=root)


@pytest.mark.parametrize("bad", ["abc", "0", "-5"])
def test_a_malformed_timeout_is_refused_not_defaulted(tmp_path, monkeypatch, bad):
    root, vcf = _geper_root(tmp_path, "pass\n")
    monkeypatch.setenv("GEPER_BRIDGE_STAGE_TIMEOUT_SECONDS", bad)
    with pytest.raises(BridgeError, match="positive number"):
        run_geper_vcf_to_report(vcf_path=str(vcf), output_dir=str(tmp_path / "out"), geper_root=root)


def test_the_default_timeout_is_generous_and_a_normal_run_is_unaffected(tmp_path, monkeypatch):
    monkeypatch.delenv("GEPER_BRIDGE_STAGE_TIMEOUT_SECONDS", raising=False)
    root, vcf = _geper_root(
        tmp_path,
        "import argparse, os, json\n"
        "p = argparse.ArgumentParser(); p.add_argument('--output-dir'); a, _ = p.parse_known_args()\n"
        "os.makedirs(a.output_dir, exist_ok=True)\n"
        "open(os.path.join(a.output_dir, 'geper_results.json'), 'w').write(json.dumps({}))\n",
    )
    out = run_geper_vcf_to_report(vcf_path=str(vcf), output_dir=str(tmp_path / "out"), geper_root=root)
    assert out["geper_results_json"] is not None and subprocess and os
