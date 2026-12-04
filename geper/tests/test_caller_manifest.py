"""The caller manifest (shared/caller_manifest.py): what it accepts, and every way it is refused.

Real files (reference FASTA + .fai, a BAM-like input, a VCF) on disk; the manifest is built from them and validated against them. No
network, no stand-ins for the checks themselves. Synthetic data; not a clinical validation.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from shared import caller_manifest as cm

SAMPLE = "NA-TEST-01"
RUN = "run-0001"
HDR = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t" + SAMPLE + "\n"
REC = "chr1\t10\t.\tA\tG\t50\tPASS\t.\tGT\t1/1\n"


@pytest.fixture(autouse=True)
def _no_ambient_signing(monkeypatch):
    monkeypatch.delenv(cm.ENV_HMAC_KEY, raising=False)
    monkeypatch.delenv(cm.ENV_REQUIRE_SIGNATURE, raising=False)


@pytest.fixture
def world(tmp_path: Path):
    ref = tmp_path / "ref.fa"
    ref.write_text(">chr1\n" + "ACGT" * 50 + "\n")
    (tmp_path / "ref.fa.fai").write_text("chr1\t200\t6\t200\t201\n")
    bam = tmp_path / "in.bam"
    bam.write_bytes(b"BAM\x01placeholder-alignment-bytes")
    vcf = tmp_path / "out.vcf"
    vcf.write_text(HDR + REC)
    return tmp_path, ref, bam, vcf


def _build(world, **over):
    tmp, ref, bam, vcf = world
    kw = dict(
        run_id=RUN,
        sample_id=SAMPLE,
        caller_name="freebayes",
        caller_version="v1.3.10",
        caller_binary_path=None,
        reference_fasta=str(ref),
        alignment_path=str(bam),
        alignment_header_sha256=hashlib.sha256(b"@HD").hexdigest(),
        command=["freebayes", "-f", str(ref)],
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:00:05Z",
        exit_code=0,
        vcf_path=str(vcf),
    )
    kw.update(over)
    return cm.build_manifest(**kw)


def _check(world, manifest, **over):
    tmp, ref, bam, vcf = world
    kw = dict(vcf_path=str(vcf), expected_sample_id=SAMPLE, expected_run_id=RUN, reference_fasta=str(ref))
    kw.update(over)
    return cm.validate_manifest(manifest, **kw)


def _mutate(manifest, path, value):
    """Change one field and RESEAL (a consistent digest), so the test hits the specific check, not the digest check."""
    m = copy.deepcopy(manifest)
    body = cm._body_of(m)
    node = body
    for key in path[:-1]:
        node = node[key]
    if value is cm._DELETE:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return cm.seal(body)


cm._DELETE = object()  # test-only sentinel


# ── accepted ──────────────────────────────────────────────────────────────────


def test_a_manifest_built_from_the_files_validates_against_them(world):
    m = _build(world)
    v = _check(world, m)
    assert v.valid, v.reasons
    assert v.summary["record_count"] == 1 and v.summary["sample_id"] == SAMPLE and v.summary["unchecked"] == []
    assert m["schema_version"] == "geper-caller-manifest/1"
    assert m["output"]["vcf_sha256"] == hashlib.sha256(world[3].read_bytes()).hexdigest()


def test_a_zero_record_vcf_is_a_valid_completed_run(world):
    tmp, ref, bam, vcf = world
    vcf.write_text(HDR)
    m = _build(world)
    assert m["output"]["record_count"] == 0
    assert _check(world, m).valid


def test_what_the_caller_did_not_state_is_listed_as_unchecked_not_silently_passed(world):
    v = cm.validate_manifest(_build(world), vcf_path=str(world[3]))
    assert v.valid
    assert set(v.summary["unchecked"]) == {"sample_id", "run_id", "reference_fasta"}


# ── missing / malformed ───────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", [None, "yes", 1, True, [], ["a"], {}, {"schema_version": "geper-caller-manifest/99"}])
def test_missing_or_unrecognised_manifest_is_refused_and_never_raises(world, bad):
    v = _check(world, bad)
    assert not v.valid and v.reasons


def test_the_old_boolean_attestation_is_not_a_manifest(world):
    assert _check(world, True).reasons == ["manifest_not_an_object"]


@pytest.mark.parametrize(
    "path",
    [
        ("run_id",),
        ("sample_id",),
        ("caller",),
        ("caller", "version"),
        ("reference", "fasta_sha256"),
        ("input", "alignment_header_sha256"),
        ("execution", "exit_code"),
        ("completion", "completed_at"),
        ("output", "vcf_sha256"),
        ("integrity",),
    ],
)
def test_every_required_field_is_required(world, path):
    m = copy.deepcopy(_build(world))
    node = m
    for key in path[:-1]:
        node = node[key]
    del node[path[-1]]
    v = _check(world, m)
    assert not v.valid


# ── wrong identity ────────────────────────────────────────────────────────────


def test_wrong_sample_wrong_run_and_wrong_reference_are_refused(world, tmp_path):
    m = _build(world)
    assert "sample_mismatch" in _check(world, m, expected_sample_id="SOMEONE-ELSE").reasons
    assert "run_mismatch" in _check(world, m, expected_run_id="run-9999").reasons
    other = tmp_path / "other.fa"
    other.write_text(">chr1\n" + "TTTT" * 50 + "\n")
    assert "reference_mismatch" in _check(world, m, reference_fasta=str(other)).reasons
    assert "reference_file_missing" in _check(world, m, reference_fasta=str(tmp_path / "nope.fa")).reasons


def test_wrong_assembly_is_refused_and_an_unrecorded_assembly_is_reported_unchecked(world):
    tmp, ref, bam, vcf = world
    m = _build(world, assembly="GRCh37")
    assert "assembly_mismatch" in _check(world, m, expected_assembly="GRCh38").reasons
    assert _check(world, m, expected_assembly="GRCh37").valid
    assert "assembly" in _check(world, _build(world), expected_assembly="GRCh38").summary["unchecked"]


def test_the_manifest_sample_must_be_the_sample_in_the_vcf_header(world):
    tmp, ref, bam, vcf = world
    vcf.write_text(HDR.replace(SAMPLE, "A-DIFFERENT-SAMPLE") + REC)
    m = _build(world, sample_id=SAMPLE)
    assert "vcf_sample_mismatch" in _check(world, m).reasons


# ── incomplete execution ──────────────────────────────────────────────────────


def test_an_incomplete_or_failed_execution_is_refused(world):
    m = _build(world)
    assert "execution_not_completed" in _check(world, _mutate(m, ("completion", "status"), "running")).reasons
    assert "execution_not_completed" in _check(world, _mutate(m, ("completion", "status"), "failed")).reasons
    assert "execution_exit_code_nonzero" in _check(world, _mutate(m, ("execution", "exit_code"), 3)).reasons
    assert "execution_exit_code_nonzero" in _check(world, _mutate(m, ("execution", "exit_code"), True)).reasons
    assert "execution_timestamps_invalid" in _check(world, _mutate(m, ("execution", "started_at"), "yesterday")).reasons
    assert "execution_timestamps_out_of_order" in _check(
        world, _mutate(m, ("execution", "finished_at"), "2025-01-01T00:00:00Z")
    ).reasons
    assert "caller_identity_incomplete" in _check(world, _mutate(m, ("caller", "version"), "")).reasons


# ── output identity ───────────────────────────────────────────────────────────


def test_a_changed_missing_or_resized_vcf_is_refused(world):
    tmp, ref, bam, vcf = world
    m = _build(world)
    vcf.write_text(HDR + REC + REC.replace("\t10\t", "\t11\t"))
    reasons = _check(world, m).reasons
    assert "vcf_checksum_mismatch" in reasons and "vcf_size_mismatch" in reasons
    vcf.unlink()
    assert "vcf_missing" in _check(world, m).reasons
    assert "vcf_missing" in cm.validate_manifest(m, vcf_path=None).reasons


def test_a_same_size_edit_is_still_caught_by_the_checksum(world):
    tmp, ref, bam, vcf = world
    m = _build(world)
    vcf.write_text((HDR + REC).replace("A\tG", "A\tC"))
    assert len((HDR + REC).encode()) == vcf.stat().st_size
    assert "vcf_checksum_mismatch" in _check(world, m).reasons


def test_missing_or_malformed_output_checksum_is_refused(world):
    m = _build(world)
    assert not _check(world, _mutate(m, ("output", "vcf_sha256"), "")).valid
    assert "output_checksum_missing_or_malformed" in _check(world, _mutate(m, ("output", "vcf_sha256"), "abc")).reasons
    assert "output_checksum_missing_or_malformed" in _check(world, _mutate(m, ("output", "vcf_sha256"), "G" * 64)).reasons
    wrong = _mutate(m, ("output", "vcf_sha256"), "0" * 64)
    assert "vcf_checksum_mismatch" in _check(world, wrong).reasons


def test_a_wrong_record_count_is_refused(world):
    m = _mutate(_build(world), ("output", "record_count"), 0)
    assert "vcf_record_count_mismatch" in _check(world, m).reasons


# ── tampering ─────────────────────────────────────────────────────────────────


def test_editing_a_sealed_manifest_without_resealing_is_detected(world):
    m = copy.deepcopy(_build(world))
    m["sample_id"] = "EDITED"
    assert "integrity_digest_mismatch" in _check(world, m, expected_sample_id="EDITED").reasons
    m2 = copy.deepcopy(_build(world))
    m2["execution"]["exit_code"] = 0
    m2["completion"]["status"] = "completed"
    m2["caller"]["version"] = "v9.9.9"
    assert "integrity_digest_mismatch" in _check(world, m2).reasons


def test_a_digest_only_manifest_is_self_consistent_but_not_tamper_proof_and_says_so(world):
    forged = _mutate(_build(world), ("caller", "version"), "v9.9.9")
    v = _check(world, forged)
    assert v.valid  # an editor who recomputes the digest passes WITHOUT a signature key: documented limitation
    assert v.summary["signed"] is False


def test_with_a_signing_key_a_recomputed_digest_is_not_enough(world, monkeypatch):
    monkeypatch.setenv(cm.ENV_HMAC_KEY, "k-secret")
    signed = _build(world)
    assert signed["integrity"]["signature_hmac_sha256"]
    assert _check(world, signed).valid and _check(world, signed).summary["signed"] is True
    monkeypatch.delenv(cm.ENV_HMAC_KEY)  # the forger has no key: reseals with a digest only
    forged = _mutate(signed, ("caller", "version"), "v9.9.9")
    monkeypatch.setenv(cm.ENV_HMAC_KEY, "k-secret")
    v = _check(world, forged)
    assert not v.valid and v.reasons == ["signature_required_but_missing"]  # omitting the signature is not a bypass
    assert _check(world, forged, require_signature=True).reasons == ["signature_required_but_missing"]


def test_a_wrong_signature_is_refused(world, monkeypatch):
    monkeypatch.setenv(cm.ENV_HMAC_KEY, "k-secret")
    signed = _build(world)
    monkeypatch.setenv(cm.ENV_HMAC_KEY, "a-different-key")
    assert _check(world, signed).reasons == ["integrity_signature_invalid"]


def test_requiring_a_signature_refuses_an_unsigned_manifest(world, monkeypatch):
    unsigned = _build(world)
    monkeypatch.setenv(cm.ENV_REQUIRE_SIGNATURE, "true")
    assert "signature_required_but_missing" in _check(world, unsigned).reasons
    monkeypatch.delenv(cm.ENV_REQUIRE_SIGNATURE)
    assert _check(world, unsigned).valid  # no key, no requirement: digest-only, self-consistency only
    monkeypatch.setenv(cm.ENV_HMAC_KEY, "k-secret")
    assert "signature_required_but_missing" in _check(world, unsigned).reasons  # a key in use makes signing mandatory


def test_a_signature_that_cannot_be_verified_is_a_warning_unless_a_signature_is_required(world, monkeypatch):
    monkeypatch.setenv(cm.ENV_HMAC_KEY, "k-secret")
    signed = _build(world)
    monkeypatch.delenv(cm.ENV_HMAC_KEY)
    v = _check(world, signed)
    assert v.valid and v.warnings == ["signature_present_but_no_key_configured_to_verify"]
    assert "signature_unverifiable_no_key" in _check(world, signed, require_signature=True).reasons


# ── derived manifests (assembly-normalised VCF) ───────────────────────────────


def _derived(world):
    tmp, ref, bam, vcf = world
    up = _build(world)
    derived_vcf = tmp / "out.assembly.vcf"
    derived_vcf.write_text("##reference=GRCh38\n" + vcf.read_text())
    return up, derived_vcf, cm.derive_manifest(up, str(derived_vcf), derivation="assembly_header", produced_by="bridge", assembly="GRCh38")


def test_a_derived_manifest_binds_the_new_file_to_the_verified_upstream(world):
    up, dvcf, d = _derived(world)
    v = _check(world, d, vcf_path=str(dvcf), expected_assembly="GRCh38")
    assert v.valid, v.reasons
    assert d["upstream"] == up  # embedded unchanged: its own digest still verifies


def test_a_derived_manifest_is_refused_when_the_file_the_link_or_the_upstream_does_not_match(world):
    up, dvcf, d = _derived(world)
    dvcf.write_text(dvcf.read_text() + REC.replace("\t10\t", "\t12\t"))
    assert "vcf_checksum_mismatch" in _check(world, d, vcf_path=str(dvcf)).reasons
    up, dvcf, d = _derived(world)
    relinked = _mutate(d, ("derivation", "derived_from_vcf_sha256"), "1" * 64)
    assert "upstream_link_mismatch" in _check(world, relinked, vcf_path=str(dvcf)).reasons
    tampered_up = copy.deepcopy(d)
    tampered_up["upstream"]["caller"]["version"] = "v0.0.1"
    resealed = cm.seal(cm._body_of(tampered_up))
    assert "upstream:integrity_digest_mismatch" in _check(world, resealed, vcf_path=str(dvcf)).reasons
    other_sample = _mutate(d, ("sample_id",), "OTHER")
    assert "upstream_sample_id_mismatch" in _check(world, other_sample, vcf_path=str(dvcf), expected_sample_id="OTHER").reasons


def test_a_derivation_record_without_an_upstream_is_refused(world):
    m = _build(world)
    assert "derivation_without_upstream" in _check(world, _mutate(m, ("derivation",), {"step": "x"})).reasons


# ── files on disk ─────────────────────────────────────────────────────────────


def test_write_and_load_round_trip_and_garbage_files_load_as_none(world, tmp_path):
    m = _build(world)
    p = cm.write_manifest(m, str(tmp_path / "sub" / cm.MANIFEST_FILENAME))
    assert cm.load_manifest(p) == json.loads(Path(p).read_text())
    assert _check(world, cm.load_manifest(p)).valid
    bad = tmp_path / "bad.json"
    for payload in ("not json", "[1,2]", "", "null"):
        bad.write_text(payload)
        assert cm.load_manifest(str(bad)) is None
    assert cm.load_manifest(str(tmp_path / "absent.json")) is None


def test_building_a_manifest_for_an_unreadable_output_raises_rather_than_describing_nothing(world):
    tmp, ref, bam, vcf = world
    with pytest.raises(OSError):
        _build(world, vcf_path=str(tmp / "nope.vcf"))


def test_a_truncated_or_corrupt_gzip_vcf_is_refused_not_raised(world):
    import gzip

    tmp, ref, bam, vcf = world
    gz = tmp / "out.vcf.gz"
    with gzip.open(gz, "wt") as fh:
        fh.write(HDR + "".join(f"##contig=<ID=c{n},length={n * 7919}>\n" for n in range(4000)) + REC)
    m = _build(world, vcf_path=str(gz))
    blob = gz.read_bytes()
    gz.write_bytes(blob[: int(len(blob) * 0.6)])
    v = _check(world, m, vcf_path=str(gz))
    assert not v.valid and ("vcf_size_mismatch" in v.reasons or "vcf_checksum_mismatch" in v.reasons)
    # the same bytes with a recomputed size/checksum still cannot be read to the end
    broken = _mutate(_mutate(m, ("output", "vcf_sha256"), hashlib.sha256(gz.read_bytes()).hexdigest()), ("output", "vcf_size_bytes"), gz.stat().st_size)
    assert "vcf_unreadable" in _check(world, broken, vcf_path=str(gz)).reasons
