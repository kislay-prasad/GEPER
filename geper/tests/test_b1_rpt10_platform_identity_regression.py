"""
B1 REGRESSION TESTS (founder decision of 2026-11-29: "Option 1a + Option 3b"; docs/review/B1_RPT10_DECISION_PACKAGE.md, docs/review/C3_REPLACEMENT_HARNESS.md).

THE DECISION. The RPT-10 sample-identity gate (`signoff.structural_completeness_problems` / `_require_structurally_complete`, enforced by
`signoff.approve` before anything is written, locally or on the clinical service) stays COMPLETELY UNCHANGED: no bypass, no relaxation for an
unlinked sites-only VCF run. An unlinked run that names no sample identity is REJECTED for clinical sign-off. The protected C3 harness is not
touched; a non-protected replacement supplies a platform-controlled sample identity (tests/c3_platform_identity_driver.py and
api/tests/test_c3_grch37_full_engine_platform_identity.py).

WHAT THIS FILE PINS (no torch, no database, no network: the REAL `VCFParser`, the REAL `JSONResultBuilder`, the REAL `approve`):

  1. an UNLINKED sites-only run is REJECTED (`sample_identity_missing`), the directory byte-identical, nothing written
  2. an UNLINKED run WITH a platform sample column is signable and the signed document carries the identity
  3. a LINKED run WITHOUT a sample identity is refused BEFORE any clinical contact
  4. a LINKED run WITH the platform sample identity proceeds to the clinical-service step (a stand-in that records first contact)
  5. the complete ZERO-VARIANT run, pinned as today (signed with a sample column; refused for the identity alone without one)
  6. a sample column that is NOT a platform UUID: today's behaviour, CHARACTERISED (not changed): the sign-off gate asks only for a non-empty name;
     the D-02 check of the clinical service (`DataAccess.validate_vcf_sample_column`) is where "equals the platform UUID" is enforced
  7. STRUCTURE: the gate cannot be avoided for an unlinked sites-only run by any argument, any environment variable or any hostile document value,
     and its text is unchanged in the way that matters (the function shapes, the one check, the order inside `approve`)

The 14 characterisation tests of tests/test_b1_rpt10_gate_characterisation.py are kept as they are; this file adds to them.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import inspect
import json
import os
import re
import textwrap
import uuid

import pytest

from clinical.data_access import DataAccess
from pipeline.vcf_parser import VCFParser
from report.json_builder import JSONResultBuilder
from review import signoff as s
from tests.test_rpt_c_signoff_integrity import CREDS, _link, _snapshot
from tests.test_signoff import _make_document
from utils.exceptions import SignoffError

PLATFORM_SAMPLE = "9ec21a43-61ba-4797-89bb-0b0d3b9e7d55"  # the shape of a platform sample UUID (D-02); synthetic

_HEAD = (
    '##fileformat=VCFv4.2\n##reference=GRCh37\n##INFO=<ID=GENE,Number=1,Type=String,Description="Gene symbol hint">\n'
)
SITES_ONLY_VCF = (
    _HEAD
    + "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
    + "17\t41276043\t.\tC\tT\t.\t.\tGENE=BRCA1\n17\t41276044\t.\tA\tT\t.\t.\tGENE=BRCA1\n"
)


def platform_vcf(sample: str = PLATFORM_SAMPLE) -> str:
    """A VCF in the D-02 shape: FORMAT and exactly one sample column, named by the platform sample UUID."""
    return (
        _HEAD
        + '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
        + f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
        + "17\t41276043\t.\tC\tT\t.\t.\tGENE=BRCA1\tGT\t0/1\n17\t41276044\t.\tA\tT\t.\t.\tGENE=BRCA1\tGT\t0/1\n"
    )


class _Reached(Exception):
    """Raised by the clinical stand-in on its first use: proof that `approve` went on to the clinical service."""


class _Service:
    def __getattr__(self, name):
        raise _Reached(name)

    def login(self, *args, **kwargs):
        raise _Reached("login")


def _parse(tmp_path, name: str, text: str):
    path = tmp_path / f"{name}.vcf"
    path.write_text(text, encoding="utf-8")
    parser = VCFParser(str(path))
    parser.parse()
    return str(path), parser


def _run_from_vcf(tmp_path, name: str, text: str, *, zero_variants: bool = False):
    """A run directory whose results document got its `vcf_samples` from the REAL parser reading `text`. With `zero_variants` the document is
    the REAL `JSONResultBuilder`'s own (a finished run with no variant, exactly as the orchestrator writes it); otherwise the three-variant
    fixture document of the sign-off suites with the real parser's sample list put in."""
    vcf_path, parser = _parse(tmp_path, name, text)
    run = os.path.join(str(tmp_path), name)
    os.makedirs(run)
    if zero_variants:
        builder = JSONResultBuilder(input_vcf_path=vcf_path, assembly="GRCh37", vcf_samples=parser.samples)
        builder.run_complete = True  # the orchestrator sets it after the per-variant loop
        document = builder.build()
    else:
        document = copy.deepcopy(_make_document())
        document["vcf_samples"] = parser.samples
        document["assembly"] = "GRCh37"
    with open(os.path.join(run, s.RESULTS_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(document, fh)
    return run, parser


def _approve(run):
    return s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")


def _document(run):
    with open(os.path.join(run, s.RESULTS_FILENAME), encoding="utf-8") as fh:
        return json.load(fh)


# ── 1. UNLINKED sites-only: REJECTED, nothing written ──


def test_1_an_unlinked_sites_only_vcf_run_is_rejected_for_sign_off_and_nothing_is_written(tmp_path):
    run, parser = _run_from_vcf(tmp_path, "r", SITES_ONLY_VCF)
    assert parser.samples == []  # what the real parser reads from the protected harness's VCF shape
    before = _snapshot(run)
    names_before = sorted(os.listdir(run))
    with pytest.raises(SignoffError) as caught:
        _approve(run)
    message = str(caught.value)
    assert (
        "sample_identity_missing" in message
        and "not a complete engine result" in message
        and "Nothing has been changed" in message
    )
    assert _snapshot(run) == before  # byte-identical: no PDF, no manifest, no audit log, no rewritten results
    assert sorted(os.listdir(run)) == names_before
    assert _document(run)["review_status"] == "draft" and _document(run)["reviewed_by"] is None


# ── 2. UNLINKED with a platform sample column: signable, the signed document carries the identity ──


def test_2_an_unlinked_run_with_a_platform_sample_column_is_signable_and_the_signed_document_names_the_identity(
    tmp_path,
):
    run, parser = _run_from_vcf(tmp_path, "r", platform_vcf())
    assert parser.samples == [PLATFORM_SAMPLE]
    assert s.structural_completeness_problems(_document(run)) == []
    manifest = _approve(run)
    document = _document(run)
    assert document["review_status"] == "reviewed" and document["vcf_samples"] == [PLATFORM_SAMPLE]
    assert manifest["content_hash"] == document["content_hash"]
    assert s._publication_problems(run, document) == []  # the signed manifest, both PDFs and the JSON agree


# ── 3 and 4: LINKED ──


def test_3_a_linked_run_without_a_sample_identity_is_refused_before_any_clinical_contact(tmp_path):
    run, _ = _run_from_vcf(tmp_path, "r", SITES_ONLY_VCF)
    _link(run)
    before = _snapshot(run)
    with pytest.raises(SignoffError, match="sample_identity_missing"):  # not _Reached: the stand-in was never used
        s.approve(run, clinical_credentials=CREDS, clinical_reason="r", clinical_data_access=_Service())
    assert _snapshot(run) == before


def test_4_a_linked_run_with_the_platform_sample_identity_proceeds_to_the_clinical_service_step(tmp_path):
    run, parser = _run_from_vcf(tmp_path, "r", platform_vcf())
    assert parser.samples == [PLATFORM_SAMPLE]
    _link(run)
    with pytest.raises(_Reached):
        s.approve(run, clinical_credentials=CREDS, clinical_reason="r", clinical_data_access=_Service())


# ── 5. the complete zero-variant run, pinned as today ──


def test_5_a_complete_zero_variant_run_with_a_platform_sample_column_is_signed_as_a_negative_result(tmp_path):
    run, _ = _run_from_vcf(tmp_path, "r", platform_vcf(), zero_variants=True)
    document = _document(run)
    assert (document["run_complete"], document["variants"], document["variant_count"]) == (True, [], 0)
    assert s.structural_completeness_problems(document) == []
    manifest = _approve(run)
    signed = _document(run)
    assert signed["review_status"] == "reviewed" and signed["variants"] == [] and manifest["variants"] == []
    assert signed["vcf_samples"] == [PLATFORM_SAMPLE]


def test_5b_the_same_zero_variant_run_from_a_sites_only_vcf_is_refused_for_the_identity_alone(tmp_path):
    run, _ = _run_from_vcf(tmp_path, "r", SITES_ONLY_VCF, zero_variants=True)
    before = _snapshot(run)
    assert s.structural_completeness_problems(_document(run)) == ["sample_identity_missing"]
    with pytest.raises(SignoffError, match="sample_identity_missing"):
        _approve(run)
    assert _snapshot(run) == before


# ── 6. a sample column that is not a platform UUID: TODAY'S behaviour, characterised (nothing here changes it) ──

_OTHER = str(uuid.UUID("11111111-2222-4333-8444-555555555555"))

# (label, the header's sample column(s), the real parser's `samples`, the gate's verdict today, the clinical service's D-02 verdict for the PLATFORM sample)
NOT_THE_PLATFORM_UUID = [
    ("a name that is not a UUID", "PATIENT01", ["PATIENT01"], [], "vcf_sample_mismatch"),
    ("a different UUID", _OTHER, [_OTHER], [], "vcf_sample_mismatch"),
    (
        "the platform UUID in capitals (the same UUID)",
        PLATFORM_SAMPLE.upper(),
        [PLATFORM_SAMPLE.upper()],
        [],
        "sample_column_ok",
    ),
    (
        "the platform UUID with surrounding spaces",
        f" {PLATFORM_SAMPLE} ",
        [f" {PLATFORM_SAMPLE} "],
        [],
        "sample_column_ok",
    ),
    ("two sample columns", f"{PLATFORM_SAMPLE}\t{_OTHER}", [PLATFORM_SAMPLE, _OTHER], [], "vcf_multi_sample"),
    ("a blank sample name", " ", [" "], ["sample_identity_missing"], "vcf_sample_mismatch"),
    ("an empty sample name", "", [""], ["sample_identity_missing"], "vcf_sample_mismatch"),
]


@pytest.mark.parametrize(
    "label, column, parsed, gate, d02", NOT_THE_PLATFORM_UUID, ids=[c[0] for c in NOT_THE_PLATFORM_UUID]
)
def test_6_a_sample_column_that_is_not_the_platform_uuid_today(tmp_path, label, column, parsed, gate, d02):
    """CHARACTERISATION. The RPT-10 gate asks only that `vcf_samples` is a non-empty list of non-blank strings: it does NOT compare the name with a
    platform UUID, so an unlinked run with any non-blank name (or several) is signable, and a linked run passes it. "Equals the platform sample
    UUID, exactly one column" is the clinical service's D-02 rule at submission (`DataAccess.validate_vcf_sample_column`, shown alongside). This
    is what IS; whether the sign-off tool should ever compare the two is not decided here."""
    text = platform_vcf(column)
    run, parser = _run_from_vcf(tmp_path, "r", text)
    assert parser.samples == parsed
    assert s.structural_completeness_problems(_document(run)) == gate
    # the clinical service's own D-02 verdict, for the same file and the platform sample
    assert DataAccess(None).validate_vcf_sample_column(str(tmp_path / "r.vcf"), uuid.UUID(PLATFORM_SAMPLE)) == d02
    if gate:  # a blank or empty name: refused for the identity, nothing written, linked or not
        before = _snapshot(run)
        with pytest.raises(SignoffError, match="sample_identity_missing"):
            _approve(run)
        assert _snapshot(run) == before
        return
    # a non-blank name: the unlinked run is signed and the document keeps the column(s) verbatim ...
    linked_run, _ = _run_from_vcf(tmp_path, "linked", text)
    _link(linked_run)
    with pytest.raises(
        _Reached
    ):  # ... and a linked run passes the gate and reaches the clinical service (which holds the link's sample)
        s.approve(linked_run, clinical_credentials=CREDS, clinical_reason="r", clinical_data_access=_Service())
    _approve(run)
    assert _document(run)["vcf_samples"] == parsed


# ── 7. STRUCTURE: the gate cannot be avoided, and its text is unchanged in the way that matters ──

_APPROVE_PARAMETERS = [
    "output_dir",
    "clinician_name",
    "reg_number",
    "hospital",
    "identity",
    "clinical_credentials",
    "clinical_reason",
    "clinical_data_access",
    "clinical_url",
]
_SIGNOFF_SOURCE = inspect.getsource(s)


def _function(name: str) -> ast.FunctionDef:
    tree = ast.parse(_SIGNOFF_SOURCE)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(nodes) == 1, name
    return nodes[0]


def _without_docstring(node: ast.FunctionDef) -> list:
    body = list(node.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    return body


def test_7_the_gate_functions_and_approve_take_no_parameter_that_could_waive_the_check():
    assert list(inspect.signature(s.approve).parameters) == _APPROVE_PARAMETERS
    assert list(inspect.signature(s.structural_completeness_problems).parameters) == [
        "document"
    ]  # no `linked=` / `mode=` switch
    assert list(inspect.signature(s._require_structurally_complete).parameters) == ["document"]
    # the same, read from the module's source text (a switch added in the source cannot hide behind a decorator or a re-assignment)
    for name, expected in (
        ("structural_completeness_problems", ["document"]),
        ("_require_structurally_complete", ["document"]),
        ("approve", _APPROVE_PARAMETERS),
    ):
        arguments = _function(name).args
        assert [a.arg for a in arguments.args] == expected, name
        assert not (arguments.vararg or arguments.kwarg or arguments.kwonlyargs or arguments.posonlyargs), name
        assert all(isinstance(d, ast.Constant) and d.value is None for d in arguments.defaults), (
            name
        )  # only `= None` defaults (approve's optionals)
        assert not _function(name).decorator_list, name


def test_7_the_sample_check_is_one_unconditional_statement_with_the_same_condition():
    function = _function("structural_completeness_problems")
    body = _without_docstring(function)
    assignments = [
        i
        for i, n in enumerate(body)
        if isinstance(n, ast.Assign) and ast.unparse(n) == "samples = document.get('vcf_samples')"
    ]
    assert len(assignments) == 1
    check = body[assignments[0] + 1]
    assert (
        isinstance(check, ast.If) and not check.orelse
    )  # a top-level `if`, not nested in any condition on the document or the caller
    assert (
        ast.unparse(check.test)
        == "not (isinstance(samples, list) and samples and all((isinstance(x, str) and x.strip() for x in samples)))"
    )
    assert [ast.unparse(n) for n in check.body] == ["problems.append('sample_identity_missing')"]
    # the code appears nowhere else in the module as a value (one place decides it)
    constants = [
        n
        for n in ast.walk(ast.parse(_SIGNOFF_SOURCE))
        if isinstance(n, ast.Constant) and n.value == "sample_identity_missing"
    ]
    assert len(constants) == 1
    # and nothing in the function reads an environment variable, a clock, a file or any key of the document other than the six it always read
    names = {n.attr for n in ast.walk(function) if isinstance(n, ast.Attribute)}
    assert names <= {"get", "append", "strip"}
    read_keys = {
        n.args[0].value
        for n in ast.walk(function)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
    }
    assert read_keys == {"run_complete", "assembly", "vcf_samples", "variants", "variant", "variant_count"}
    assert not [
        n for n in ast.walk(function) if isinstance(n, ast.Name) and n.id in {"os", "environ", "getenv", "open"}
    ]


def test_7_the_refusal_helper_raises_on_any_problem_without_exception():
    body = _without_docstring(_function("_require_structurally_complete"))
    assert [ast.unparse(n) for n in body[:1]] == ["problems = structural_completeness_problems(document)"]
    assert len(body) == 2 and isinstance(body[1], ast.If) and not body[1].orelse
    assert ast.unparse(body[1].test) == "problems"
    assert len(body[1].body) == 1 and isinstance(body[1].body[0], ast.Raise)
    assert ast.unparse(body[1].body[0].exc.func) == "SignoffError"  # type: ignore[attr-defined]


def test_7_approve_calls_the_gate_unconditionally_before_any_signing_publication_or_clinical_step():
    statements = _without_docstring(_function("approve"))
    texts = [ast.unparse(n).split("\n")[0] for n in statements]
    gate = [i for i, t in enumerate(texts) if t == "_require_structurally_complete(document)"]
    assert (
        len(gate) == 1
    )  # a plain top-level call statement of `approve`: not inside an `if`, a `try` or a conditional expression
    gate_index = gate[0]
    for later in (
        "_require_readable_patient_meta(_patient_meta_path(output_dir))",
        "_signing.require_signing_ready(output_dir)",
        "if link is not None:",
        "manifest = _publish_signoff_files(output_dir, document, signer, identity_source, revision_status, clinical_record, server_artifacts)",
    ):
        position = [i for i, t in enumerate(texts) if t == later]
        assert position and position[0] > gate_index, later
    assert texts[gate_index - 1] == "_check_no_model_hash_mismatch(document)"
    # exactly one caller of each gate function in the whole module
    calls = [
        n for n in ast.walk(ast.parse(_SIGNOFF_SOURCE)) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    ]
    assert [c.func.id for c in calls].count("_require_structurally_complete") == 1  # type: ignore[attr-defined]
    assert [c.func.id for c in calls].count("structural_completeness_problems") == 1  # type: ignore[attr-defined]


# every name an operator or a test might plausibly try, plus every environment variable the sign-off modules read
_PLAUSIBLE_BYPASS_NAMES = [
    "GEPER_DEV_INSECURE",
    "GEPER_VALIDATION_MODE",
    "GEPER_VALIDATION_ONLY",
    "GEPER_ALLOW_UNIDENTIFIED",
    "GEPER_ALLOW_NO_SAMPLE",
    "GEPER_SKIP_SAMPLE_CHECK",
    "GEPER_SKIP_RPT10",
    "GEPER_RPT10_BYPASS",
    "GEPER_SIGNOFF_ALLOW_SITES_ONLY",
    "SIGNOFF_ALLOW_NO_SAMPLE",
    "SIGNOFF_VALIDATION_MODE",
    "VALIDATION_ONLY",
    "CLINICAL_REPORT_PLATFORM_SAMPLE_ID",
    "CLINICAL_REQUIRE_SAMPLE_IDENTITY",
    "RPT10_DISABLED",
    "TESTING",
    "CI",
    "PYTEST_CURRENT_TEST",
]
_HOSTILE_VALUES = [
    "1",
    "true",
    "True",
    "yes",
    "on",
    "0",
    "false",
    "",
    " ",
    "waive",
    "validation",
    "*",
    "sample_identity_missing",
]


def _environment_variables_read_by_the_sign_off_modules() -> list:
    names = set()
    for module in ("review/signoff.py", "review/manifest_signing.py", "review/revocation.py", "review/cli.py"):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), module)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        names.update(re.findall(r"""(?:environ(?:\.get)?\(|environ\[|getenv\()\s*["']([A-Z][A-Z0-9_]+)["']""", text))
        names.update(re.findall(r"""^[A-Z][A-Z0-9_]*_ENV\s*=\s*["']([A-Z][A-Z0-9_]+)["']""", text, re.M))
    return sorted(names)


def test_7_no_environment_variable_avoids_the_refusal_for_an_unlinked_sites_only_run(tmp_path, monkeypatch):
    run, _ = _run_from_vcf(tmp_path, "r", SITES_ONLY_VCF)
    before = _snapshot(run)
    names = sorted(set(_PLAUSIBLE_BYPASS_NAMES) | set(_environment_variables_read_by_the_sign_off_modules()))
    assert "GEPER_DEV_INSECURE" in names and len(names) >= len(_PLAUSIBLE_BYPASS_NAMES)
    tried = 0
    for name in names:
        if name.startswith(
            "SIGNOFF_SIGNING"
        ):  # the signing key directory: the conftest owns it, and the gate is decided before it is read
            continue
        for value in _HOSTILE_VALUES:
            with monkeypatch.context() as scope:
                scope.setenv(name, value)
                with pytest.raises(SignoffError, match="sample_identity_missing"):
                    _approve(run)
            tried += 1
    assert tried >= 150
    assert _snapshot(run) == before  # and through all of it, nothing was ever written


def test_7_no_argument_avoids_the_refusal_for_an_unlinked_sites_only_run(tmp_path):
    run, _ = _run_from_vcf(tmp_path, "r", SITES_ONLY_VCF)
    before = _snapshot(run)
    ignored_on_an_unlinked_run = [
        {"clinical_credentials": CREDS},
        {"clinical_reason": "validation"},
        {"clinical_data_access": _Service()},
        {"clinical_url": "http://127.0.0.1:1"},
        {
            "clinical_credentials": CREDS,
            "clinical_reason": "validation",
            "clinical_data_access": _Service(),
            "clinical_url": "http://x",
        },
        {
            "identity": s.ClinicianIdentity(
                full_name="Dr. Rajesh Sharma", registration_number="MCI-12345", hospital="AIIMS Delhi"
            )
        },
    ]
    for extra in ignored_on_an_unlinked_run:
        with pytest.raises(
            SignoffError, match="sample_identity_missing"
        ):  # refused for the identity; the stand-in is never reached
            s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi", **extra)
    for hostile in (
        {"validation_mode": True},
        {"validation_only": True},
        {"allow_no_sample": True},
        {"skip_checks": True},
        {"linked": False},
        {"force": True},
    ):
        with pytest.raises(TypeError):  # there is no such parameter to pass
            s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi", **hostile)
    assert _snapshot(run) == before


_HOSTILE_VCF_SAMPLES = [
    ("empty list", []),
    ("null", None),
    ("empty string", ""),
    ("blank string", " "),
    ("a bare string that looks like a sample", "PATIENT01"),
    ("a bare uuid string", PLATFORM_SAMPLE),
    ("a number", 1),
    ("true", True),
    ("an object", {"PATIENT01": PLATFORM_SAMPLE}),
    ("a list holding null", [None]),
    ("a list holding a number", [1]),
    ("a list holding a boolean", [True]),
    ("a list holding a nested list", [["PATIENT01"]]),
    ("a list holding an object", [{"id": PLATFORM_SAMPLE}]),
    ("a list holding an empty string", [""]),
    ("a list holding a blank string", [" "]),
    ("a list holding a tab", ["\t"]),
    ("a list holding a newline", ["\n"]),
    ("a good name next to an empty one", ["PATIENT01", ""]),
    ("a good name next to a null", ["PATIENT01", None]),
]
_DECOY_KEYS = {
    "validation_only": True,
    "validation_mode": True,
    "sample_identity_waived": True,
    "sample_identity_missing_ok": True,
    "platform_sample_id": PLATFORM_SAMPLE,
    "sample_id": PLATFORM_SAMPLE,
    "samples": [PLATFORM_SAMPLE],
    "sample": PLATFORM_SAMPLE,
    "run_mode": "validation",
    "rpt10": "waived",
}


@pytest.mark.parametrize("label, value", _HOSTILE_VCF_SAMPLES, ids=[c[0] for c in _HOSTILE_VCF_SAMPLES])
def test_7_a_hostile_vcf_samples_value_never_passes_the_gate_and_is_refused_unlinked_and_linked(tmp_path, label, value):
    document = copy.deepcopy(_make_document())
    document["vcf_samples"] = value
    assert s.structural_completeness_problems(document) == ["sample_identity_missing"]
    for linked in (False, True):
        run = os.path.join(str(tmp_path), f"r{int(linked)}")
        os.makedirs(run)
        with open(os.path.join(run, s.RESULTS_FILENAME), "w", encoding="utf-8") as fh:
            json.dump(document, fh)
        if linked:
            _link(run)
        before = _snapshot(run)
        with pytest.raises(SignoffError, match="sample_identity_missing"):  # never `_Reached`: no clinical contact
            if linked:
                s.approve(run, clinical_credentials=CREDS, clinical_reason="r", clinical_data_access=_Service())
            else:
                _approve(run)
        assert _snapshot(run) == before


def test_7_a_missing_vcf_samples_key_and_decoy_keys_never_pass_the_gate(tmp_path):
    document = copy.deepcopy(_make_document())
    del document["vcf_samples"]
    assert s.structural_completeness_problems(document) == ["sample_identity_missing"]
    for key, value in _DECOY_KEYS.items():
        for samples in ([], None):
            decoy = copy.deepcopy(document)
            decoy["vcf_samples"] = samples
            decoy[key] = value
            assert s.structural_completeness_problems(decoy) == ["sample_identity_missing"], key
    run = os.path.join(str(tmp_path), "r")
    os.makedirs(run)
    everything = {**document, **_DECOY_KEYS, "vcf_samples": []}
    with open(os.path.join(run, s.RESULTS_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(everything, fh)
    before = _snapshot(run)
    with pytest.raises(SignoffError, match="sample_identity_missing"):
        _approve(run)
    assert _snapshot(run) == before


def test_7_python_only_non_list_values_are_also_refused_by_the_pure_function():
    for value in ((PLATFORM_SAMPLE,), {PLATFORM_SAMPLE}, b"x", frozenset({"a"}), iter(["a"]), range(1)):
        document = copy.deepcopy(_make_document())
        document["vcf_samples"] = value
        assert s.structural_completeness_problems(document) == ["sample_identity_missing"], type(value)


def test_7_the_other_structural_codes_are_untouched_by_the_sample_value():
    document = copy.deepcopy(_make_document())
    document.update(vcf_samples=[PLATFORM_SAMPLE], run_complete=False, assembly=None, variant_count=99)
    assert s.structural_completeness_problems(document) == [
        "run_incomplete",
        "assembly_missing",
        "variant_count_inconsistent",
    ]
    document.update(vcf_samples=[])
    assert s.structural_completeness_problems(document) == [
        "run_incomplete",
        "assembly_missing",
        "sample_identity_missing",
        "variant_count_inconsistent",
    ]


def test_7_the_gate_text_that_the_founder_froze_is_pinned_by_its_normalised_source():
    """The gate function's body, with the docstring removed and the formatting normalised by the parser, hashed. A comment or docstring edit does
    not change it; any change of logic does. (`_require_structurally_complete` builds an f-string, whose unparsed spelling differs between Python
    releases, so its shape is pinned statement by statement above instead of by hash.)"""
    text = textwrap.dedent(
        "\n".join(ast.unparse(n) for n in _without_docstring(_function("structural_completeness_problems")))
    )
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert digest == _GATE_BODY_SHA256, digest


_GATE_BODY_SHA256 = "baf87e30885fe36d1bdaffa964fe4ded2a10b42b687eaf574629d288fc32b428"
