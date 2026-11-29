"""Guard for the CI treatment of the 18 protected C3 tests (founder decision 2026-11-29).

The 18 protected tests of ``geper/tests/test_c3_grch37_full_engine.py`` error or fail BY DESIGN in the ``geper-tests`` CI job: the
protected harness signs a sites-only VCF and the RPT-10 gate refuses it (``SignoffError ... (sample_identity_missing)``). The founder
decided to PRESERVE them (in the repository, byte-identical, runnable locally, not retired) and to exclude them in CI by EXPLICIT
TEST-ID DESELECTION ONLY, with tracking for resolution (docs/review/C3_PROTECTED_TESTS_CI_EXCLUSIONS.md).

This module pins that decision so it cannot drift silently. It needs no torch, no database and no network, and it imports none of
the protected files (it parses them with ``ast`` and hashes their bytes).

* the 18 ids are written out below as a literal, so editing the workflow AND the id list AND the tracking document together is
  still caught;
* the workflow's ``--deselect`` list == ``c3_ci_deselected_ids.txt`` == the literal == the ids in the tracking document;
* the geper job's pytest command contains no ``-k``, no ``--ignore``, no ``-m`` expression and no other ``--deselect``;
* every deselected id still exists in the protected file, every one has a same-named replacement test in ``geper/api/tests``, and
  the eight protected files still have the recorded SHA-256 (the tests are preserved, not retired and not edited).

The checks are functions of TEXT, so the negative controls at the bottom feed them mutated in-memory copies and require a
complaint (nothing on disk is touched).
"""

from __future__ import annotations

import ast
import hashlib
import re
import shlex
from pathlib import Path

import yaml

GEPER_DIR = Path(__file__).resolve().parent.parent
REPO = GEPER_DIR.parent
WORKFLOW = REPO / ".github" / "workflows" / "pytest.yml"
ID_LIST = GEPER_DIR / "tests" / "c3_ci_deselected_ids.txt"
TRACKING_DOC = REPO / "docs" / "review" / "C3_PROTECTED_TESTS_CI_EXCLUSIONS.md"
PROTECTED_TEST_FILE = "geper/tests/test_c3_grch37_full_engine.py"
REPLACEMENT_FILE = GEPER_DIR / "api" / "tests" / "test_c3_grch37_full_engine_platform_identity.py"
JOB = "geper-tests"
STEP = "Run pytest"

# The 18 baseline ids, repository-root-relative (the form in docs/review/C3_REPLACEMENT_HARNESS.md section 8). The geper job runs from
# geper/, so its ids are these without the leading "geper/".
BASELINE_IDS = [
    "geper/tests/test_c3_grch37_full_engine.py::TestAnUnrecordedRequestStopsTheRealEngine::test_removing_one_recorded_clinvar_search_aborts_the_run_and_names_the_request",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_document_level_facts",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_hgvs_c_is_reported_on_the_ensembl_transcript_not_on_nm_007294",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_lims_json_and_csv",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_pdfs_never_present_the_own_record_as_an_anchor",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_ps1_pm5_status_anchors_and_explicit_own_record_exclusion",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_sign_off_content_hash_and_determinism",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_exclusion_reason_is_recorded_in_the_json_document",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_own_record_is_not_independent_evidence_in_the_structured_result",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_production_geper_report_md_never_presents_the_own_record_as_an_anchor",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_reviewed_markdown_never_presents_the_own_record_as_an_anchor",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_run_completed_on_recorded_data_only",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_ps1_pm5_outcomes_equal_the_predictions_and_the_default_run",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_the_own_record_is_excluded_on_its_grch37_coordinates",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_the_run_completed_on_recorded_data_only",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_reports_do_not_present_the_own_record_as_an_anchor_in_grch38_either",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_same_ps1_pm5_outcomes_as_grch37_and_as_the_predictions",
    "geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_the_control_completed_and_used_only_the_declared_sources",
]

# Protected class -> the replacement class of geper/api/tests/test_c3_grch37_full_engine_platform_identity.py (the same pairing as its
# test_every_protected_driver_test_has_a_replacement_of_the_same_name, which needs torch and a database; this check reads the source).
REPLACEMENT_CLASS = {
    "TestGrch37FullEngine": "TestPlatformIdentityGrch37FullEngine",
    "TestGrch37FullEngineCoordinateIdentityPath": "TestPlatformIdentityGrch37FullEngineCoordinateIdentityPath",
    "TestGrch38Control": "TestPlatformIdentityGrch38Control",
    "TestAnUnrecordedRequestStopsTheRealEngine": "TestAnUnrecordedRequestStopsTheRealEnginePlatformIdentity",
}

# The eight protected C3 files (recorded in the engineering scratch area as c3_hashes_start.txt, before this work).
PROTECTED_SHA256 = {
    "geper/tests/test_c3_grch37_full_engine.py": "877e865581d0c54665698f0ef1397e3845a964ae7c5cfbe345f292b65f2a1915",
    "geper/tests/c3_grch37_replay.py": "0bd7de87ff920d2cb04eac60dbfd892cb0cf175006bb5a9bd79dea280bc69f87",
    "geper/tests/c3_grch37_full_engine_driver.py": "9d35edcd7a83f1c649c41025f2c21f3f6136c6f541136bb88c9f7d5dd57ed0bf",
    "geper/PS1_PM5_ASSEMBLY_IDENTITY.md": "d062a01e89a613c62fd480b0b1c68e641778e1a7666b3c566949c91b0f01ffcf",
    "geper/tests/fixtures/c3_grch37_brca1_capture/PROVENANCE.md": "2a9fbce2d8719401354b336d6e2680ab067d0c4df80a36284d199b05172fd97d",
    "geper/tests/fixtures/c3_grch37_brca1_capture/capture_minimized.jsonl.gz": "36228def7612fa19458f6262c66832708b0c4aa79a0b9a7280da44453a82e506",
    "geper/tests/fixtures/c3_grch37_brca1_capture/minimize_capture.py": "873d903e189d2b13b147d904f90f3c316a61d784e0b6f82687b53df73d39e2d0",
    "geper/tests/fixtures/c3_grch37_brca1_capture/provenance.json": "24470024b2b1e26ad6c06c2348dfefbdf71e6db3eead238e02eca3ade4cdda5e",
}

# What the geper job's pytest command is made of besides the --deselect options: nothing may be added (no -k, --ignore, -m, ...).
BASE_COMMAND = ["python", "-m", "pytest", "-c", "pytest.ini", "tests/", "api/tests/", "../bridge/tests", "-v", "-rs"]
FORBIDDEN_FRAGMENTS = (
    "-k",
    "--ignore",
    "-m",
    "--deselect",
    "PYTEST_ADDOPTS",
    "--co",
    "--lf",
    "--sw",
    "-x",
    "--maxfail",
)

_ID_IN_DOC = re.compile(r"(?<![\w/])geper/tests/test_c3_grch37_full_engine\.py::\w+::\w+")
_CI_ID_IN_DOC = re.compile(r"--deselect\s+(tests/test_c3_grch37_full_engine\.py::\w+::\w+)")


def _ci_form(repo_id: str) -> str:
    assert repo_id.startswith("geper/"), repo_id
    return repo_id[len("geper/") :]


# ---------------------------------------------------------------------------------------------------------------------------------
# Checks that work on TEXT (so that the negative controls can feed them mutated in-memory copies). Each returns a list of problems.
# ---------------------------------------------------------------------------------------------------------------------------------
def _geper_job(workflow_text: str) -> dict:
    return yaml.safe_load(workflow_text)["jobs"][JOB]


def _pytest_command(workflow_text: str) -> str:
    commands = [s["run"] for s in _geper_job(workflow_text)["steps"] if s.get("name") == STEP]
    assert len(commands) == 1, f"the {JOB} job must have exactly one {STEP!r} step"
    return commands[0].strip()


def workflow_problems(workflow_text: str, expected_repo_ids: list[str]) -> list[str]:
    problems: list[str] = []
    job = _geper_job(workflow_text)
    words = shlex.split(_pytest_command(workflow_text))
    deselected: list[str] = []
    rest: list[str] = []
    i = 0
    while i < len(words):
        if words[i] == "--deselect":
            if i + 1 >= len(words):
                problems.append("--deselect without an id")
                break
            deselected.append(words[i + 1])
            i += 2
            continue
        rest.append(words[i])
        i += 1
    if rest != BASE_COMMAND:
        problems.append(
            f"the geper job's pytest command is not the base command plus --deselect options (-k, --ignore, -m and every other "
            f"option are refused): {rest!r}"
        )
    for word in rest[3:]:  # rest[:3] is `python -m pytest`
        if word in FORBIDDEN_FRAGMENTS or word.startswith(("--ignore", "-k", "--deselect=", "--co", "-m")):
            problems.append(f"forbidden option in the geper job's pytest command: {word!r}")
    if len(deselected) != len(set(deselected)):
        problems.append("a --deselect id is listed twice")
    expected_ci = sorted(_ci_form(i) for i in expected_repo_ids)
    if sorted(deselected) != expected_ci:
        problems.append(
            "workflow --deselect ids differ from the expected 18: missing "
            f"{sorted(set(expected_ci) - set(deselected))}, extra {sorted(set(deselected) - set(expected_ci))}"
        )
    for where, env in [("job env", job.get("env") or {})] + [
        (f"step {s.get('name')!r} env", s.get("env") or {}) for s in job["steps"]
    ]:
        if "PYTEST_ADDOPTS" in env:
            problems.append(
                f"{where} sets PYTEST_ADDOPTS, which could hide tests without appearing in the command line"
            )
    for step in job["steps"]:
        run = step.get("run", "")
        if step.get("name") != STEP and re.search(r"\bpytest\b", run):
            problems.append(f"another step of the geper job runs pytest: {step.get('name')!r}")
    return problems


def id_list_problems(list_text: str, expected_repo_ids: list[str]) -> list[str]:
    lines = [ln for ln in list_text.splitlines() if ln.strip()]
    problems = []
    if len(lines) != len(set(lines)):
        problems.append("c3_ci_deselected_ids.txt lists an id twice")
    if any(ln != ln.strip() or ln.startswith("#") for ln in lines):
        problems.append("c3_ci_deselected_ids.txt must hold one bare id per line (no comments, no spaces)")
    if sorted(lines) != sorted(expected_repo_ids):
        problems.append(
            f"c3_ci_deselected_ids.txt differs from the 18: missing {sorted(set(expected_repo_ids) - set(lines))}, "
            f"extra {sorted(set(lines) - set(expected_repo_ids))}"
        )
    return problems


def tracking_doc_problems(doc_text: str, expected_repo_ids: list[str]) -> list[str]:
    problems = []
    found = _ID_IN_DOC.findall(doc_text)
    if set(found) != set(expected_repo_ids):
        problems.append(
            f"tracking document ids differ from the 18: missing {sorted(set(expected_repo_ids) - set(found))}, "
            f"extra {sorted(set(found) - set(expected_repo_ids))}"
        )
    fragment = _CI_ID_IN_DOC.findall(doc_text)
    if sorted(fragment) != sorted(_ci_form(i) for i in expected_repo_ids):
        problems.append("the CI deselect fragment in the tracking document is not the 18 ids")
    if not re.search(r"Tracking status:\s*OPEN\b", doc_text):
        problems.append("the tracking document does not carry 'Tracking status: OPEN'")
    return problems


def _test_methods_by_class(source: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef):
            out[node.name] = {
                n.name
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
            }
    return out


def existence_and_replacement_problems(
    protected_source: str, replacement_source: str, repo_ids: list[str]
) -> list[str]:
    protected = _test_methods_by_class(protected_source)
    replacement = _test_methods_by_class(replacement_source)
    problems = []
    for repo_id in repo_ids:
        path, cls, method = repo_id.split("::")
        if path != PROTECTED_TEST_FILE:
            problems.append(f"{repo_id}: not in {PROTECTED_TEST_FILE}")
        if method not in protected.get(cls, set()):
            problems.append(f"{repo_id}: no such test in the protected file any more")
        twin = REPLACEMENT_CLASS.get(cls)
        if twin is None or method not in replacement.get(twin, set()):
            problems.append(f"{repo_id}: no same-named replacement test {twin}::{method} in {REPLACEMENT_FILE.name}")
    return problems


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------------------------------------------------------------
def test_the_literal_is_eighteen_distinct_ids_of_the_protected_file():
    assert len(BASELINE_IDS) == 18 and len(set(BASELINE_IDS)) == 18
    assert all(i.startswith(PROTECTED_TEST_FILE + "::") for i in BASELINE_IDS)


def test_the_workflow_deselects_exactly_the_18_ids_and_nothing_else():
    assert workflow_problems(_read(WORKFLOW), BASELINE_IDS) == []


def test_the_machine_readable_id_list_is_exactly_the_18_ids():
    assert id_list_problems(_read(ID_LIST), BASELINE_IDS) == []


def test_the_workflow_list_equals_the_id_list_equals_the_literal():
    deselected = shlex.split(_pytest_command(_read(WORKFLOW)))
    from_workflow = {"geper/" + deselected[i + 1] for i, w in enumerate(deselected) if w == "--deselect"}
    from_file = {ln for ln in _read(ID_LIST).splitlines() if ln.strip()}
    assert from_workflow == from_file == set(BASELINE_IDS)


def test_the_tracking_document_lists_exactly_these_ids_and_is_open():
    assert tracking_doc_problems(_read(TRACKING_DOC), BASELINE_IDS) == []


def test_every_deselected_id_exists_in_the_protected_file_and_has_a_same_named_replacement():
    problems = existence_and_replacement_problems(
        _read(REPO / PROTECTED_TEST_FILE), _read(REPLACEMENT_FILE), BASELINE_IDS
    )
    assert problems == []


def test_the_pytest_ini_adds_no_selection_option_that_could_hide_tests():
    ini = _read(GEPER_DIR / "pytest.ini")
    addopts = re.search(r"^addopts\s*=\s*(.*)$", ini, re.M)
    assert addopts is not None
    for forbidden in ("--deselect", "--ignore", " -k", "--lf", "--sw"):
        assert forbidden not in " " + addopts.group(1), addopts.group(1)


def test_the_eight_protected_c3_files_are_preserved_byte_for_byte():
    for relative, digest in PROTECTED_SHA256.items():
        actual = hashlib.sha256((REPO / relative).read_bytes()).hexdigest()
        assert actual == digest, f"{relative} is not the preserved protected file"


# ---------------------------------------------------------------------------------------------------------------------------------
# Negative controls (in memory): the same checks must go red on a mutated copy.
# ---------------------------------------------------------------------------------------------------------------------------------
def _first_deselect_line(workflow_text: str) -> str:
    return next(ln for ln in workflow_text.splitlines() if ln.strip().startswith("--deselect tests/test_c3_"))


def test_negative_control_a_dropped_deselect_line_is_noticed():
    text = _read(WORKFLOW)
    mutated = text.replace(_first_deselect_line(text) + "\n", "", 1)
    assert mutated != text
    assert any("missing" in p for p in workflow_problems(mutated, BASELINE_IDS))


def test_negative_control_a_pattern_or_ignore_or_marker_or_extra_deselect_is_noticed():
    text = _read(WORKFLOW)
    anchor = "python -m pytest -c pytest.ini tests/ api/tests/ ../bridge/tests -v -rs\n"
    assert anchor in text
    for extra in (
        "-k 'not c3'",
        "--ignore=tests/test_c3_grch37_full_engine.py",
        "--ignore tests",
        '-m "not slow"',
        "--deselect tests/test_cli.py::test_anything",
        "--deselect=tests/test_c3_grch37_full_engine.py",
    ):
        mutated = text.replace(anchor, anchor.rstrip("\n") + f" {extra}\n", 1)
        assert workflow_problems(mutated, BASELINE_IDS), extra


def test_negative_control_a_swapped_id_and_a_pytest_addopts_variable_are_noticed():
    text = _read(WORKFLOW)
    victim = _first_deselect_line(text).strip().split()[1]
    assert workflow_problems(text.replace(victim, victim + "x", 1), BASELINE_IDS)
    mutated = text.replace(
        "GEPER_NETWORK_ALLOWED_HOSTS: postgres",
        "GEPER_NETWORK_ALLOWED_HOSTS: postgres\n      PYTEST_ADDOPTS: -k nothing",
        1,
    )
    assert mutated != text and workflow_problems(mutated, BASELINE_IDS)


def test_negative_control_the_id_list_and_the_tracking_document_and_the_replacement_pairing_are_checked():
    listing = _read(ID_LIST)
    assert id_list_problems("\n".join(listing.splitlines()[1:]) + "\n", BASELINE_IDS)
    assert id_list_problems(listing + BASELINE_IDS[0] + "\n", BASELINE_IDS)
    doc = _read(TRACKING_DOC)
    victim = BASELINE_IDS[3]
    assert tracking_doc_problems(doc.replace(victim, victim + "_gone"), BASELINE_IDS)
    assert tracking_doc_problems(doc.replace("Tracking status: OPEN", "Tracking status: CLOSED"), BASELINE_IDS)
    protected = _read(REPO / PROTECTED_TEST_FILE)
    replacement = _read(REPLACEMENT_FILE)
    method = BASELINE_IDS[1].split("::")[2]
    assert existence_and_replacement_problems(
        protected, replacement.replace(f"def {method}(", "def renamed_away("), BASELINE_IDS
    )
    assert existence_and_replacement_problems(
        protected.replace(f"def {method}(", "def renamed_away("), replacement, BASELINE_IDS
    )
