"""
geper/tests/test_b2_secret_scan_allowlist.py
────────────────────────────────────────────
B2 (CI readiness): the secret-scan job's allow-list and image pin.

  * the gitleaks image in the workflow is pinned by DIGEST as well as by tag, and the tag is the version the pre-commit hook uses;
  * `.gitleaksignore` is a REVIEWED allow-list: every entry is one `path:rule-id:line` fingerprint that names an existing file and a
    line that exists, sits under a comment that says why it is not a secret, there is no wildcard and no duplicate, and the reviewer line is
    present (blank until the founder signs: nothing here claims a review that did not happen);
  * an entry cannot hide a real-looking credential on its line: the allow-listed lines of the working tree contain none of the common
    high-confidence credential shapes (private key blocks, AWS access key ids, GitHub/Slack/Stripe tokens).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "pytest.yml"
IGNORE = REPO / ".gitleaksignore"

HIGH_CONFIDENCE = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bsk_live_[A-Za-z0-9]{16,}\b"),
]


def _entries():
    out = []
    for number, raw in enumerate(IGNORE.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append((number, line))
    return out


def test_the_gitleaks_image_is_pinned_by_tag_and_digest():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    run = next(s["run"] for s in workflow["jobs"]["secret-scan"]["steps"] if "gitleaks" in s.get("run", ""))
    match = re.search(r"ghcr\.io/gitleaks/gitleaks:(v[\d.]+)@sha256:([0-9a-f]{64})\b", run)
    assert match, run
    pre_commit = (REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert re.search(r"gitleaks/gitleaks\n\s+rev: " + re.escape(match.group(1)), pre_commit)
    assert "--redact" in run and "--source /repo" in run  # never prints a value; reads /repo/.gitleaksignore


def test_every_entry_is_a_path_rule_line_fingerprint_of_an_existing_line():
    entries = _entries()
    assert entries, "the allow-list is empty: if nothing needs allowing, delete the file instead"
    seen = set()
    for number, line in entries:
        assert "*" not in line and " " not in line, f"line {number}: no wildcard, one fingerprint per line"
        match = re.fullmatch(r"([^:]+):([a-z0-9-]+):(\d+)", line)
        assert match, f"line {number}: not a path:rule-id:line fingerprint: {line!r}"
        path, lineno = match.group(1), int(match.group(3))
        assert line not in seen, f"line {number}: duplicate entry"
        seen.add(line)
        target = REPO / path
        assert target.is_file(), f"line {number}: {path} does not exist (a stale entry hides nothing and must be removed)"
        assert 1 <= lineno <= len(target.read_text(encoding="utf-8", errors="replace").splitlines()), f"line {number}: {path} has no line {lineno}"


def test_every_group_of_entries_carries_a_reason_and_the_reviewer_line_is_present():
    text = IGNORE.read_text(encoding="utf-8")
    assert re.search(r"^# Reviewed by:", text, re.M), "the reviewer line is missing (leave it blank until the founder signs)"
    lines = text.splitlines()
    for number, raw in enumerate(lines):
        if raw.strip() and not raw.startswith("#"):
            j = number - 1
            while j >= 0 and lines[j].strip() and not lines[j].startswith("#"):
                j -= 1  # skip the entries of the same group
            assert j >= 0 and lines[j].startswith("#") and len(lines[j]) > 40, f"entry on line {number + 1} has no reason above it"


def test_the_allow_listed_lines_hold_no_high_confidence_credential_shape():
    for _, line in _entries():
        path, _, lineno = line.rsplit(":", 2)
        content = (REPO / path).read_text(encoding="utf-8", errors="replace").splitlines()[int(lineno) - 1]
        for pattern in HIGH_CONFIDENCE:
            assert not pattern.search(content), f"{line} hides something shaped like a credential ({pattern.pattern})"


@pytest.mark.parametrize("name", ["CI_READINESS_PACKAGE.md"])
def test_the_ci_readiness_package_exists_and_marks_github_verification_pending(name):
    text = (REPO / "docs" / "review" / name).read_text(encoding="utf-8")
    assert "PENDING" in text and "founder" in text.lower()
