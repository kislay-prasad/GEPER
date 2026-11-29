"""
RPT-22 (FOUNDER DECISION, Option A): DIGITALLY SIGNED LOCAL RUN MANIFESTS.

What this file proves, each against the real tool (`approve`, `require_reviewed`, the LIMS export, `list-pending`, `status`, the
`signing` CLI) and real files:

  * THE REGRESSION. The negative result recorded in the verification sprint ("a full forgery of an UNLINKED run -- edited
    document, recomputed hash, regenerated manifest -- passes every local gate") is now REFUSED, by every gate, because the
    attacker lacks the signing key. A forged manifest signed with a DIFFERENT key is refused too.
  * Signing key kept OUTSIDE the run directory (a key directory inside, containing or under a run is refused; a private key that is
    not 0600 is refused); no key means no sign-off, refused before any file is written and BEFORE any clinical write.
  * Every signature carries a key id; verification happens before any hash in the manifest is believed; an unsigned, wrongly
    signed, unknown-key or key-revoked manifest is refused with ONE fixed message.
  * Rotation (the old key is retired: it still verifies old manifests and never signs) and revocation (before / after the
    revocation time, and --compromised), documented behaviour for runs signed before a revocation.
  * The CLI: generate-key, rotate, revoke, list, verify-run.
  * STRUCTURE: the production policy is a module constant that is ON, no environment variable can switch it off, and the only
    pins (a per-test temporary key directory) live in the conftests.

Residuals documented in review/manifest_signing.py and the register entry, not hidden: someone with write access to the KEY
DIRECTORY (or the environment naming it) can swap the registry; a retired key whose private half leaked can back-date; `signed_at`
is the signer's clock.
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import shutil
import stat
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from report import export_lims as lims
from report.export_lims import LIMSExportBlockedError
from review import cli
from review import manifest_signing as ms
from review import signoff as s
from review import signoff_status as st
from tests.signing_helpers import resign_manifest_file
from tests.test_signoff import _write_run
from utils.exceptions import SignoffError

GEPER_DIR = pathlib.Path(__file__).resolve().parent.parent


def _approve(run):
    return s.approve(run, "Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")


def _document_of(run):
    with open(os.path.join(run, s.RESULTS_FILENAME), encoding="utf-8") as fh:
        return json.load(fh)


def _manifest_of(run):
    with open(os.path.join(run, s.MANIFEST_FILENAME), encoding="utf-8") as fh:
        return json.load(fh)


def _snapshot(run):
    out = {}
    for root, _dirs, files in os.walk(run):
        for name in files:
            full = os.path.join(root, name)
            with open(full, "rb") as fh:
                out[os.path.relpath(full, run)] = fh.read()
    return out


@pytest.fixture()
def key_dir():
    """The suite's own temporary key directory (set by the autouse conftest fixture)."""
    return os.environ[ms.KEY_DIR_ENV]


@pytest.fixture()
def other_key_dir():
    """A SECOND, unrelated key directory: the attacker's own keys."""
    path = tempfile.mkdtemp(prefix="geper-attacker-keys-")
    ms.generate_key(path)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _sign_with(other_dir, manifest, run):
    """Sign `manifest` as the holder of ANOTHER key directory (the attacker's), then restore the real one."""
    saved = os.environ[ms.KEY_DIR_ENV]
    os.environ[ms.KEY_DIR_ENV] = other_dir
    try:
        return ms.sign_manifest({k: v for k, v in manifest.items() if k != "signature"}, run)
    finally:
        os.environ[ms.KEY_DIR_ENV] = saved


def _forge_unlinked_run(run):
    """The EXACT forgery recorded in the verification sprint: edit the signed document, recompute its content hash, regenerate the
    manifest's hashes, WITHOUT the signing key (the manifest is rewritten as plain JSON, its old signature left or dropped)."""
    from report.models import compute_content_hash

    document = _document_of(run)
    document["variants"][0].setdefault("tampered", True)
    document["content_hash"] = compute_content_hash(document)
    with open(os.path.join(run, s.RESULTS_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(document, fh)
    manifest = _manifest_of(run)
    manifest["results_json_sha256"] = s._sha256_file(os.path.join(run, s.RESULTS_FILENAME))
    manifest["content_hash"] = document["content_hash"]
    return manifest


# ═══ the signed manifest ═══════════════════════════════════════════════════════════════════════════════════════════════════


def test_approve_writes_a_signed_manifest_naming_its_key(tmp_path, key_dir):
    run = _write_run(str(tmp_path))
    manifest = _approve(run)
    sig = manifest["signature"]
    assert sig["algorithm"] == "Ed25519" and sig["key_id"].startswith("ed25519-") and sig["signed_at"] and sig["signature"]
    assert _manifest_of(run) == manifest
    check = ms.verify_manifest_file(run)
    assert check.key_id == sig["key_id"] and check.key_status == "active"
    active = [k for k in ms.load_registry(key_dir)["keys"] if k["status"] == "active"]
    assert [k["key_id"] for k in active] == [sig["key_id"]]


def test_a_manifest_with_non_ascii_names_signs_and_verifies_after_the_file_round_trip(tmp_path):
    """The signed bytes are a canonical, ASCII-escaped form of the parsed JSON, so what is written and re-read verifies whatever the
    clinician's name contains."""
    run = _write_run(str(tmp_path))
    s.approve(run, "Dr. Renée Müller-Łukasz 李", "MCI-é12", "Hôpital Saint-Étienne")
    assert _manifest_of(run)["clinician_name"] == "Dr. Renée Müller-Łukasz 李"
    assert ms.verify_manifest_file(run).key_status == "active"
    assert s._publication_problems(run, _document_of(run)) == []


def test_a_signed_run_passes_every_gate(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    assert s._publication_problems(run, _document_of(run)) == []
    s.require_reviewed(_document_of(run), consumer="LIMS export", output_dir=run)
    lims.export_lims_json(_document_of(run), os.path.join(run, "ok.json"), run_dir=run)
    lims.export_lims_csv(_document_of(run), os.path.join(run, "ok.csv"), run_dir=run)
    rows = s.list_pending(str(tmp_path), show_all=True)
    assert [(r["status"], r["manifest_problems"]) for r in rows] == [("REVIEWED", [])]
    result = st.run_status(run)
    assert (result.group, result.code) == ("CONSISTENT", "UNLINKED_SIGNED_OFF")
    assert result.local["manifest_signature"] == "verified"


# ═══ THE REGRESSION: the forgery that used to pass every local gate ═══════════════════════════════════════════════════════


def _assert_every_gate_refuses(run, tmp_path, code):
    document = _document_of(run)
    problems = s._publication_problems(run, document)
    assert problems == [f"manifest_signature_{code}"], problems
    for call in (
        lambda: s.require_complete_publication(document, run, "LIMS export"),
        lambda: s.require_reviewed(document, consumer="LIMS export", output_dir=run),
        lambda: lims.export_lims_json(document, os.path.join(run, "forged.json"), run_dir=run),
        lambda: lims.export_lims_csv(document, os.path.join(run, "forged.csv"), run_dir=run),
    ):
        with pytest.raises((SignoffError, LIMSExportBlockedError)) as caught:
            call()
        assert "digital signature could not be verified" in str(caught.value) and code in str(caught.value)
    assert not os.path.exists(os.path.join(run, "forged.json")) and not os.path.exists(os.path.join(run, "forged.csv"))
    rows = s.list_pending(str(tmp_path), show_all=True)
    assert [(r["status"], r["manifest_problems"]) for r in rows] == [("DRAFT", [f"manifest_signature_{code}"])]
    result = st.run_status(run)
    assert result.group == "INVESTIGATE" and result.code == "UNLINKED_REVIEWED_WITHOUT_VALID_MANIFEST"
    assert f"manifest_signature_{code}" in result.local["manifest_problems"]


def test_REGRESSION_the_full_forgery_of_an_unlinked_run_is_refused_when_the_manifest_is_left_signed_by_the_old_signature(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    # a hand-edit that rewrites the hashes inside the signed manifest but cannot produce a valid signature
    forged = _forge_unlinked_run(run)
    with open(os.path.join(run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(forged, fh)  # still carries the OLD signature block
    _link_free = s.read_clinical_link(run)
    assert _link_free is None  # unlinked: only the local gates protect it, which is exactly the recorded exposure
    _assert_every_gate_refuses(run, tmp_path, "signature_invalid")


def test_REGRESSION_the_full_forgery_with_the_signature_block_removed_is_refused_as_unsigned(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    forged = _forge_unlinked_run(run)
    forged.pop("signature")
    with open(os.path.join(run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(forged, fh)
    _assert_every_gate_refuses(run, tmp_path, "unsigned")


def test_REGRESSION_a_forged_manifest_signed_with_a_DIFFERENT_key_is_refused(tmp_path, other_key_dir):
    run = _write_run(str(tmp_path))
    _approve(run)
    forged = _forge_unlinked_run(run)
    signed_by_attacker = _sign_with(other_key_dir, forged, run)
    assert signed_by_attacker["signature"]["key_id"] != _manifest_of(run)["signature"]["key_id"]
    with open(os.path.join(run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(signed_by_attacker, fh)
    _assert_every_gate_refuses(run, tmp_path, "unknown_key")


def test_REGRESSION_the_attacker_cannot_supply_their_own_registry_from_inside_the_run_directory(tmp_path, other_key_dir):
    """The registry that decides who is trusted is the one in the KEY DIRECTORY the environment names. Copying the attacker's
    registry and public key INTO the run directory changes nothing: it is never read. (Swapping the registry in the key directory
    itself needs write access outside the run directory: the documented residual.)"""
    run = _write_run(str(tmp_path))
    _approve(run)
    forged = _forge_unlinked_run(run)
    with open(os.path.join(run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(_sign_with(other_key_dir, forged, run), fh)
    shutil.copy(os.path.join(other_key_dir, ms.REGISTRY_FILENAME), os.path.join(run, ms.REGISTRY_FILENAME))
    _assert_every_gate_refuses(run, tmp_path, "unknown_key")


def test_a_manifest_whose_single_field_was_edited_after_signing_is_refused(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    manifest = _manifest_of(run)
    manifest["clinician_name"] = "Dr. Someone Else"
    with open(os.path.join(run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    assert s._publication_problems(run, _document_of(run)) == ["manifest_signature_signature_invalid"]


def test_with_no_key_directory_there_is_no_signoff_and_nothing_is_written(tmp_path, monkeypatch):
    run = _write_run(str(tmp_path))
    before = _snapshot(run)
    monkeypatch.delenv(ms.KEY_DIR_ENV)
    with pytest.raises(SignoffError, match="signing_key_dir_not_configured"):
        _approve(run)
    assert _snapshot(run) == before


def test_with_no_key_directory_a_signed_run_cannot_be_trusted_either(tmp_path, monkeypatch):
    run = _write_run(str(tmp_path))
    _approve(run)
    monkeypatch.delenv(ms.KEY_DIR_ENV)
    assert s._publication_problems(run, _document_of(run)) == ["manifest_signature_signing_key_dir_not_configured"]


def test_a_linked_approve_refuses_before_the_clinical_service_is_touched_when_it_cannot_sign(tmp_path, monkeypatch):
    """The preflight runs BEFORE any clinical write: otherwise the server would approve a report whose local files can never be
    published (the half-finished state the sign-off recovery design exists to name)."""
    run = _write_run(str(tmp_path))
    with open(os.path.join(run, s.CLINICAL_LINK_FILENAME), "w", encoding="utf-8") as fh:
        json.dump({"org_id": "o", "interpretation_id": "i", "report_id": "r"}, fh)
    monkeypatch.delenv(ms.KEY_DIR_ENV)

    class Untouchable:
        def __getattr__(self, name):  # any use at all is a failure
            raise AssertionError(f"the clinical service was touched ({name}) before the signing preflight refused")

    with pytest.raises(SignoffError, match="signing_key_dir_not_configured"):
        s.approve(
            run,
            clinical_credentials=s.ClinicalCredentials(email="a@b", password="x"),
            clinical_reason="r",
            clinical_data_access=Untouchable(),
        )


# ═══ key placement and file modes ══════════════════════════════════════════════════════════════════════════════════════════


def test_a_key_directory_inside_the_run_directory_is_refused_to_sign_and_to_trust(tmp_path, monkeypatch):
    run = _write_run(str(tmp_path))
    inside = os.path.join(run, "keys")
    ms.generate_key(inside) if False else None  # generation inside a run is refused too (below); build it elsewhere and move it
    elsewhere = tempfile.mkdtemp(prefix="geper-move-keys-")
    ms.generate_key(elsewhere)
    shutil.copytree(elsewhere, inside)
    shutil.rmtree(elsewhere)
    monkeypatch.setenv(ms.KEY_DIR_ENV, inside)
    with pytest.raises(SignoffError, match="key_dir_inside_run_directory"):
        _approve(run)
    assert not os.path.exists(os.path.join(run, s.MANIFEST_FILENAME))


def test_a_manifest_is_not_trusted_when_the_key_directory_has_been_put_inside_the_run(tmp_path, monkeypatch, key_dir):
    run = _write_run(str(tmp_path))
    _approve(run)
    inside = os.path.join(run, "keys")
    shutil.copytree(key_dir, inside)
    monkeypatch.setenv(ms.KEY_DIR_ENV, inside)
    assert s._publication_problems(run, _document_of(run)) == ["manifest_signature_key_dir_inside_run_directory"]


def test_a_key_directory_that_contains_the_run_directory_is_refused(tmp_path, monkeypatch):
    base = tmp_path / "keys-and-runs"
    base.mkdir()
    ms.generate_key(str(base))
    run = _write_run(str(base))  # the run is INSIDE the key directory
    monkeypatch.setenv(ms.KEY_DIR_ENV, str(base))
    with pytest.raises(SignoffError, match="run_directory_inside_key_dir"):
        _approve(run)


def test_a_key_directory_under_any_directory_that_holds_a_run_is_refused(tmp_path, monkeypatch):
    run = _write_run(str(tmp_path))
    nested = os.path.join(run, "deeper", "keys")
    with pytest.raises(SignoffError, match="key_dir_inside_a_run_directory"):
        ms.generate_key(nested)
    other_run = _write_run(str(tmp_path), name="run2")
    elsewhere = tempfile.mkdtemp(prefix="geper-nest-keys-")
    ms.generate_key(elsewhere)
    nest = os.path.join(run, "nest")
    shutil.copytree(elsewhere, nest)
    shutil.rmtree(elsewhere)
    monkeypatch.setenv(ms.KEY_DIR_ENV, nest)
    with pytest.raises(SignoffError, match="key_dir_inside_a_run_directory"):
        _approve(other_run)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_private_key_that_is_not_mode_0600_is_refused(tmp_path, key_dir):
    run = _write_run(str(tmp_path))
    (private,) = [p for p in os.listdir(key_dir) if p.endswith(ms.PRIVATE_KEY_SUFFIX)]
    path = os.path.join(key_dir, private)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600  # generated owner-only
    for mode in (0o640, 0o644, 0o604, 0o660):
        os.chmod(path, mode)
        with pytest.raises(SignoffError, match="private_key_mode_not_0600"):
            _approve(run)
    os.chmod(path, 0o600)
    _approve(run)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_registry_that_others_can_write_is_not_trusted(tmp_path, key_dir):
    run = _write_run(str(tmp_path))
    _approve(run)
    registry = os.path.join(key_dir, ms.REGISTRY_FILENAME)
    os.chmod(registry, 0o666)
    assert s._publication_problems(run, _document_of(run)) == ["manifest_signature_registry_writable_by_others"]
    os.chmod(registry, 0o644)
    assert s._publication_problems(run, _document_of(run)) == []


# ═══ rotation ══════════════════════════════════════════════════════════════════════════════════════════════════════════════


def test_rotation_retires_the_old_key_which_still_verifies_what_it_signed_and_never_signs_again(tmp_path, key_dir):
    old_run = _write_run(str(tmp_path), "old")
    old_manifest = _approve(old_run)
    old_id = old_manifest["signature"]["key_id"]

    new_id, retired = ms.rotate_key(key_dir)
    assert retired == old_id and new_id != old_id
    status = {k["key_id"]: k["status"] for k in ms.load_registry(key_dir)["keys"]}
    assert status == {old_id: "retired", new_id: "active"}

    assert ms.verify_manifest_file(old_run).key_status == "retired"  # old manifests still verify
    assert s._publication_problems(old_run, _document_of(old_run)) == []

    new_run = _write_run(str(tmp_path), "new")
    new_manifest = _approve(new_run)
    assert new_manifest["signature"]["key_id"] == new_id  # only the active key signs

    # a manifest that CLAIMS to be signed by the retired key after its retirement is refused
    forged = {k: v for k, v in new_manifest.items() if k != "signature"}
    priv = ms._load_private(ms._private_path(key_dir, old_id))
    signed_at = (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat()
    import base64

    sig = priv.sign(ms._payload(ms.PURPOSE_MANIFEST, forged, old_id, signed_at))
    forged["signature"] = {
        "algorithm": "Ed25519",
        "key_id": old_id,
        "signed_at": signed_at,
        "signature": base64.b64encode(sig).decode(),
    }
    with open(os.path.join(new_run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(forged, fh)
    assert s._publication_problems(new_run, _document_of(new_run)) == ["manifest_signature_signed_after_key_retired"]


def test_there_is_exactly_one_active_key_and_a_second_generate_is_refused(key_dir):
    with pytest.raises(SignoffError, match="active_key_exists_use_rotate"):
        ms.generate_key(key_dir)


# ═══ revocation ════════════════════════════════════════════════════════════════════════════════════════════════════════════


def test_a_revoked_key_is_refused_for_everything_signed_after_the_revocation(tmp_path, key_dir):
    run = _write_run(str(tmp_path), "before")
    signed_id = _approve(run)["signature"]["key_id"]
    ms.revoke_key(key_dir, signed_id, reason="suspected exposure of the signing host")
    # the manifest was signed BEFORE the revocation time: it still verifies, with a recorded warning (documented behaviour)
    check = ms.verify_manifest_file(run)
    assert check.key_status == "revoked" and any("revoked at" in w for w in check.warnings)
    assert s._publication_problems(run, _document_of(run)) == []
    # no active key remains: nothing can be signed until a new key exists
    after = _write_run(str(tmp_path), "after")
    with pytest.raises(SignoffError, match="no_single_active_key"):
        _approve(after)
    ms.rotate_key(key_dir)
    # the revoked key's later signatures are refused: back-date nothing, sign AFTER the revocation time with the revoked key
    manifest = _approve(after)
    assert manifest["signature"]["key_id"] != signed_id
    forged = {k: v for k, v in manifest.items() if k != "signature"}
    priv = ms._load_private(ms._private_path(key_dir, signed_id))
    import base64

    signed_at = datetime.now(timezone.utc).isoformat()
    sig = priv.sign(ms._payload(ms.PURPOSE_MANIFEST, forged, signed_id, signed_at))
    forged["signature"] = {"algorithm": "Ed25519", "key_id": signed_id, "signed_at": signed_at, "signature": base64.b64encode(sig).decode()}
    with open(os.path.join(after, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(forged, fh)
    assert s._publication_problems(after, _document_of(after)) == ["manifest_signature_key_revoked"]


def test_a_key_revoked_as_compromised_trusts_nothing_it_ever_signed(tmp_path, key_dir):
    run = _write_run(str(tmp_path))
    key_id = _approve(run)["signature"]["key_id"]
    assert s._publication_problems(run, _document_of(run)) == []
    ms.revoke_key(key_dir, key_id, reason="private key file copied off the host", compromised=True)
    assert s._publication_problems(run, _document_of(run)) == ["manifest_signature_key_revoked_as_compromised"]
    with pytest.raises(SignoffError, match="key_revoked_as_compromised"):
        s.require_reviewed(_document_of(run), consumer="LIMS export", output_dir=run)
    result = st.run_status(run)
    assert result.group == "INVESTIGATE" and "manifest_signature_key_revoked_as_compromised" in result.local["manifest_problems"]
    # the run is re-approved under a NEW key: the remedy for every run signed by a compromised key
    ms.rotate_key(key_dir)
    _approve(run)
    assert s._publication_problems(run, _document_of(run)) == []


def test_revocation_needs_a_reason_and_a_known_unrevoked_key(key_dir):
    key_id = ms.load_registry(key_dir)["keys"][0]["key_id"]
    with pytest.raises(SignoffError, match="revocation_reason_required"):
        ms.revoke_key(key_dir, key_id, reason="  ")
    with pytest.raises(SignoffError, match="unknown_key"):
        ms.revoke_key(key_dir, "ed25519-0000000000000000", reason="x")
    ms.revoke_key(key_dir, key_id, reason="x")
    with pytest.raises(SignoffError, match="already_revoked"):
        ms.revoke_key(key_dir, key_id, reason="x")


# ═══ the CLI ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════


def test_the_cli_generates_rotates_revokes_lists_and_verifies(tmp_path, capsys, monkeypatch):
    fresh = tempfile.mkdtemp(prefix="geper-cli-keys-")
    shutil.rmtree(fresh)  # the CLI creates it
    try:
        assert cli.main(["signing", "generate-key", "--key-dir", fresh]) == 0
        monkeypatch.setenv(ms.KEY_DIR_ENV, fresh)
        run = _write_run(str(tmp_path))
        _approve(run)
        capsys.readouterr()
        assert cli.main(["signing", "verify-run", run]) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["result"] == "OK" and report["manifest_signature"]["verified"] is True

        assert cli.main(["signing", "rotate", "--key-dir", fresh]) == 0
        assert cli.main(["signing", "list", "--key-dir", fresh]) == 0
        listing = capsys.readouterr().out
        assert "active" in listing and "retired" in listing and "PRIVATE" not in listing.upper()
        assert cli.main(["signing", "verify-run", run]) == 0  # the retired key still verifies the old run

        old_id = _manifest_of(run)["signature"]["key_id"]
        assert cli.main(["signing", "revoke", old_id, "--reason", "lost laptop", "--compromised", "--key-dir", fresh]) == 0
        capsys.readouterr()
        assert cli.main(["signing", "verify-run", run]) == 20
        report = json.loads(capsys.readouterr().out)
        assert report["result"] == "REFUSED" and report["manifest_signature"]["reason_code"] == "key_revoked_as_compromised"
        assert cli.main(["signing", "revoke", old_id, "--reason", "again", "--key-dir", fresh]) == 1  # already revoked: refused
    finally:
        shutil.rmtree(fresh, ignore_errors=True)


def test_the_cli_needs_a_key_directory(monkeypatch):
    monkeypatch.delenv(ms.KEY_DIR_ENV)
    assert cli.main(["signing", "list"]) == 1


def test_verify_run_refuses_a_forged_run(tmp_path, capsys):
    run = _write_run(str(tmp_path))
    _approve(run)
    forged = _forge_unlinked_run(run)
    with open(os.path.join(run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(forged, fh)
    capsys.readouterr()
    assert cli.main(["signing", "verify-run", run]) == 20
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "REFUSED" and report["manifest_signature"]["reason_code"] in ("signature_invalid", "unsigned")


# ═══ STRUCTURE: the policy is on, cannot be switched off, and the pin lives only in the conftests ══════════════════════════


def _module_source(path):
    return pathlib.Path(path).read_text(encoding="utf-8")


def test_the_production_default_is_on_and_is_a_plain_module_constant():
    assert ms.MANIFEST_SIGNING_REQUIRED is True
    tree = ast.parse(_module_source(ms.__file__))
    assigns = [
        n for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "MANIFEST_SIGNING_REQUIRED" for t in n.targets)
    ]
    assert len(assigns) == 1 and isinstance(assigns[0].value, ast.Constant) and assigns[0].value.value is True


def test_no_environment_variable_can_turn_signing_or_verification_off():
    """The signing module reads exactly ONE environment variable (the key directory's location), no function of its is conditional
    on `MANIFEST_SIGNING_REQUIRED`, and the sign-off code never reads another variable that mentions signing."""
    tree = ast.parse(_module_source(ms.__file__))
    env_reads = {
        ast.unparse(n.args[0])
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr in ("get", "getenv")
        and ast.unparse(n.func.value) in ("os", "os.environ")
        and n.args
    }
    assert env_reads == {"KEY_DIR_ENV"}  # the one name, defined as the key directory's location
    uses_of_constant = [
        n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "MANIFEST_SIGNING_REQUIRED" and isinstance(n.ctx, ast.Load)
    ]
    assert uses_of_constant == []  # nothing branches on it: there is no off position to select
    for name in ("signoff.py", "signoff_status.py", "revocation.py", "cli.py"):
        source = _module_source(GEPER_DIR / "review" / name)
        assert "GEPER_SIGNING" not in source.replace(ms.KEY_DIR_ENV, "")
        assert "SIGNING_REQUIRED" not in source


def test_setting_the_obvious_off_switches_changes_nothing(tmp_path, monkeypatch):
    run = _write_run(str(tmp_path))
    _approve(run)
    forged = _forge_unlinked_run(run)
    with open(os.path.join(run, s.MANIFEST_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(forged, fh)
    for name in (
        "GEPER_MANIFEST_SIGNING",
        "GEPER_MANIFEST_SIGNING_REQUIRED",
        "GEPER_SIGNING_REQUIRED",
        "GEPER_SIGNING_DISABLED",
        "GEPER_DISABLE_SIGNING",
        "GEPER_VERIFY_MANIFEST",
        "GEPER_DEV_INSECURE",
        "SIGNOFF_SIGNING_REQUIRED",
        "SIGNOFF_SIGNING_DISABLED",
        "SIGNOFF_NO_SIGNING",
    ):
        for value in ("0", "false", "off", "1"):
            monkeypatch.setenv(name, value)
            assert s._publication_problems(run, _document_of(run))[0].startswith("manifest_signature_")
        monkeypatch.delenv(name)


def test_the_key_directory_pin_lives_only_in_the_conftests_and_the_signing_tests():
    """Every place under geper/ that sets SIGNOFF_SIGNING_KEY_DIR (as opposed to documenting it) is a conftest, a signing-specific
    test, or a test helper that is only ever called with the conftest's directory."""
    allowed = {
        "tests/conftest.py",
        "api/tests/conftest.py",
        "tests/test_rpt22_manifest_signing.py",
        "tests/test_rpt13_local_revocation.py",
        "tests/signing_helpers.py",
        "review/manifest_signing.py",  # defines the name
        "review/cli.py",  # help text
    }
    setters = []
    for path in GEPER_DIR.rglob("*.py"):
        rel = path.relative_to(GEPER_DIR).as_posix()
        if rel.startswith(("venv", ".")) or "/node_modules/" in rel:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "KEY_DIR_ENV" in text or "SIGNOFF_SIGNING_KEY_DIR" in text:
            setters.append(rel)
    unexpected = sorted(set(setters) - allowed - {"review/revocation.py"})
    assert unexpected == [], unexpected
    for conftest in ("tests/conftest.py", "api/tests/conftest.py"):
        text = (GEPER_DIR / conftest).read_text(encoding="utf-8")
        assert "KEY_DIR_ENV" in text and "generate_key" in text and "pytest.MonkeyPatch()" in text


def test_the_signature_is_over_the_manifest_the_key_id_and_the_signing_time(tmp_path):
    """A signature copied onto a different manifest body, or re-labelled with another key id or time, does not verify."""
    run_a = _write_run(str(tmp_path), "a")
    run_b = _write_run(str(tmp_path), "b")
    manifest_a, manifest_b = _approve(run_a), _approve(run_b)
    for tampered in (
        {**manifest_b, "signature": manifest_a["signature"]},
        {**manifest_a, "signature": {**manifest_a["signature"], "signed_at": "2020-01-01T00:00:00+00:00"}},
        {**manifest_a, "signature": {**manifest_a["signature"], "key_id": "ed25519-0000000000000000"}},
    ):
        with pytest.raises(SignoffError):
            ms.verify_manifest(tampered, run_a)


def test_a_manifest_edited_and_resigned_by_the_key_holder_is_caught_by_the_content_hash_gates_behind_it(tmp_path):
    """Defence in depth: the signature does not replace the hash gates (a key holder who signs a manifest that no longer matches the
    files is still refused by them)."""
    run = _write_run(str(tmp_path))
    _approve(run)
    pdf = os.path.join(run, s.FULL_PDF_FILENAME)
    with open(pdf, "ab") as fh:
        fh.write(b"tamper")
    resign_manifest_file(run)  # the signature is valid; the file no longer matches the hash the manifest names
    assert f"{s.FULL_PDF_FILENAME}_differs_from_manifest" in s._publication_problems(run, _document_of(run))
