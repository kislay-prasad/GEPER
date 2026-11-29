"""
D-07: the provider-independent final-artefact store.

* The in-memory provider runs the whole contract (`artifact_store_contract.py`) on every run.
* The Amazon S3 provider is checked WITHOUT a network: every request it builds is validated against botocore's own service model
  by the stubber (parameter names, types and required members), and its error mapping is exercised. THIS IS NOT A TEST AGAINST A
  REAL BUCKET and proves nothing about S3's behaviour. The same contract can be run against a real, disposable bucket with
  `scripts/run_artifact_store_contract.py` (it is not part of this suite: this suite turns every skip into a failure).
* Configuration has NO default for the lock mode or the staging retention (both are undecided), and a partial configuration fails
  loudly.
"""

import base64
import datetime as dt

import pytest

from clinical import artifact_store as store_module
from clinical.artifact_store import (
    ArtifactObjectCorrupt,
    ArtifactObjectMissing,
    ArtifactStoreNotConfigured,
    ArtifactStoreUnavailable,
    InMemoryObjectStore,
    S3ObjectStore,
    settings_from_environment,
    sha256_hex,
    verified_put,
)
from clinical.tests.artifact_store_contract import BODY, FAR, ArtifactStoreContract


class TestTheInMemoryProviderMeetsTheContract(ArtifactStoreContract):
    def make_store(self):
        return InMemoryObjectStore()


class TestTamperingIsDetectedByTheVerifiedPaths:
    def test_a_replaced_version_fails_the_read_back_hash(self):
        store = InMemoryObjectStore()
        stored = verified_put(store, "k/a", BODY, FAR)
        store.tamper_for_test("k/a", stored.version_id, BODY + b"!")
        with pytest.raises(ArtifactObjectCorrupt):
            store_module.verified_read(store, "k/a", stored.version_id, sha256_hex(BODY), len(BODY))

    def test_a_removed_version_is_reported_missing(self):
        store = InMemoryObjectStore()
        stored = verified_put(store, "k/a", BODY, FAR)
        store.tamper_for_test("k/a", stored.version_id, None)
        with pytest.raises(ArtifactObjectMissing):
            store_module.verified_read(store, "k/a", stored.version_id, sha256_hex(BODY), len(BODY))

    def test_a_store_that_echoes_different_bytes_after_the_write_fails_verified_put(self):
        class Lying(InMemoryObjectStore):
            def read(self, key, version_id):
                return b"not what was written"

        with pytest.raises(ArtifactObjectCorrupt):
            verified_put(Lying(), "k/a", BODY, FAR)

    def test_a_store_that_returns_no_version_id_is_refused(self):
        class Unversioned(InMemoryObjectStore):
            def put_immutable(self, key, data, sha256, retain_until):
                stored = super().put_immutable(key, data, sha256, retain_until)
                return store_module.StoredObject(
                    key, "", stored.size, sha256, self.store_id, self.lock_mode, retain_until
                )

        with pytest.raises(ArtifactStoreUnavailable):
            verified_put(Unversioned(), "k/a", BODY, FAR)


boto3 = pytest.importorskip("boto3")
from botocore.stub import Stubber  # noqa: E402


def _s3():
    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="stub",
        aws_secret_access_key="stub",  # noqa: S106 -- never used for a call
    )
    return client, Stubber(client)


class TestTheS3ProviderBuildsValidRequests:
    """Against botocore's service model only (no network, no bucket)."""

    def test_put_sends_the_checksum_the_lock_mode_and_the_retain_until_and_requires_a_version_id(self):
        client, stub = _s3()
        store = S3ObjectStore("bkt", "COMPLIANCE", prefix="signed", client=client)
        digest = sha256_hex(BODY)
        stub.add_response(
            "put_object",
            {"VersionId": "ver-1"},
            {
                "Bucket": "bkt",
                "Key": "signed/final/a",
                "Body": BODY,
                "ContentType": "application/octet-stream",
                "ChecksumAlgorithm": "SHA256",
                "ChecksumSHA256": base64.b64encode(bytes.fromhex(digest)).decode(),
                "ObjectLockMode": "COMPLIANCE",
                "ObjectLockRetainUntilDate": FAR,
            },
        )
        with stub:
            stored = store.put_immutable("final/a", BODY, digest, FAR)
        assert stored.version_id == "ver-1" and stored.key == "final/a" and stored.store_id == "s3:bkt/signed"

    def test_a_put_that_returns_no_version_is_refused_because_versioning_is_off(self):
        client, stub = _s3()
        store = S3ObjectStore("bkt", "GOVERNANCE", client=client)
        stub.add_response("put_object", {}, None)
        with stub, pytest.raises(ArtifactStoreUnavailable):
            store.put_immutable("k", BODY, sha256_hex(BODY), FAR)

    def test_read_and_head_pin_the_version(self):
        client, stub = _s3()
        store = S3ObjectStore("bkt", "GOVERNANCE", client=client)

        class _Body:
            def read(self):
                return BODY

        stub.add_response("get_object", {"Body": _Body()}, {"Bucket": "bkt", "Key": "k", "VersionId": "v9"})
        stub.add_response(
            "head_object",
            {
                "ContentLength": len(BODY),
                "ObjectLockMode": "GOVERNANCE",
                "ObjectLockRetainUntilDate": FAR,
                "ObjectLockLegalHoldStatus": "ON",
            },
            {"Bucket": "bkt", "Key": "k", "VersionId": "v9"},
        )
        with stub:
            assert store.read("k", "v9") == BODY
            head = store.head("k", "v9")
        assert head.legal_hold is True and head.lock_mode == "GOVERNANCE" and head.retain_until == FAR

    def test_extending_retention_reads_the_current_one_first_and_refuses_to_shorten(self):
        client, stub = _s3()
        store = S3ObjectStore("bkt", "COMPLIANCE", client=client)
        later = FAR + dt.timedelta(days=30)
        stub.add_response(
            "head_object",
            {"ContentLength": 3, "ObjectLockMode": "COMPLIANCE", "ObjectLockRetainUntilDate": FAR},
            ANY_PARAMS,
        )
        stub.add_response(
            "put_object_retention",
            {},
            {
                "Bucket": "bkt",
                "Key": "k",
                "VersionId": "v1",
                "Retention": {"Mode": "COMPLIANCE", "RetainUntilDate": later},
            },
        )
        stub.add_response(
            "head_object",
            {"ContentLength": 3, "ObjectLockMode": "COMPLIANCE", "ObjectLockRetainUntilDate": later},
            ANY_PARAMS,
        )
        with stub:
            store.extend_retention("k", "v1", later)
            with pytest.raises(store_module.ArtifactRetentionError):
                store.extend_retention("k", "v1", FAR)

    def test_legal_hold_on_and_off(self):
        client, stub = _s3()
        store = S3ObjectStore("bkt", "COMPLIANCE", client=client)
        stub.add_response(
            "put_object_legal_hold", {}, {"Bucket": "bkt", "Key": "k", "VersionId": "v1", "LegalHold": {"Status": "ON"}}
        )
        stub.add_response(
            "put_object_legal_hold",
            {},
            {"Bucket": "bkt", "Key": "k", "VersionId": "v1", "LegalHold": {"Status": "OFF"}},
        )
        with stub:
            store.set_legal_hold("k", "v1", True)
            store.set_legal_hold("k", "v1", False)

    def test_listing_follows_truncation_and_strips_the_prefix(self):
        client, stub = _s3()
        store = S3ObjectStore("bkt", "COMPLIANCE", prefix="signed", client=client)
        stub.add_response(
            "list_object_versions",
            {
                "IsTruncated": True,
                "NextKeyMarker": "signed/p/a",
                "NextVersionIdMarker": "v1",
                "Versions": [{"Key": "signed/p/a", "VersionId": "v1", "Size": 3}],
            },
            {"Bucket": "bkt", "Prefix": "signed/p/"},
        )
        stub.add_response(
            "list_object_versions",
            {"IsTruncated": False, "Versions": [{"Key": "signed/p/b", "VersionId": "v2", "Size": 4}]},
            {"Bucket": "bkt", "Prefix": "signed/p/", "KeyMarker": "signed/p/a", "VersionIdMarker": "v1"},
        )
        with stub:
            assert list(store.list_versions("p/")) == [("p/a", "v1", 3), ("p/b", "v2", 4)]

    def test_a_missing_key_maps_to_missing_and_other_errors_to_unavailable_without_leaking_details(self):
        client, stub = _s3()
        store = S3ObjectStore("bkt", "COMPLIANCE", client=client)
        stub.add_client_error("get_object", service_error_code="NoSuchVersion", http_status_code=404)
        stub.add_client_error(
            "get_object", service_error_code="AccessDenied", service_message="secret-detail", http_status_code=403
        )
        with stub:
            with pytest.raises(ArtifactObjectMissing):
                store.read("k", "v1")
            with pytest.raises(ArtifactStoreUnavailable) as caught:
                store.read("k", "v1")
        assert "secret-detail" not in str(caught.value)

    def test_the_class_exposes_no_endpoint_override_and_no_delete(self):
        import inspect

        assert "endpoint_url" not in inspect.signature(S3ObjectStore.__init__).parameters
        assert not [n for n in dir(S3ObjectStore) if "delete" in n.lower() or "remove" in n.lower()]


ANY_PARAMS = {"Bucket": "bkt", "Key": "k", "VersionId": "v1"}


class TestConfigurationHasNoDefaultsForUndecidedValues:
    BASE = {"CLINICAL_ARTIFACT_STORE": "s3", "CLINICAL_ARTIFACT_S3_BUCKET": "b"}

    def test_nothing_configured_is_none(self):
        assert settings_from_environment({}) is None

    def test_a_partial_configuration_fails_loudly_naming_what_is_missing(self):
        with pytest.raises(ArtifactStoreNotConfigured) as caught:
            settings_from_environment(self.BASE)
        assert "CLINICAL_ARTIFACT_LOCK_MODE" in str(caught.value) and "CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS" in str(
            caught.value
        )

    @pytest.mark.parametrize("mode", ["", "governance-ish", "NONE"])
    def test_an_invalid_lock_mode_is_refused(self, mode):
        env = {**self.BASE, "CLINICAL_ARTIFACT_LOCK_MODE": mode or "x", "CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS": "7"}
        with pytest.raises(ArtifactStoreNotConfigured):
            settings_from_environment(env)

    @pytest.mark.parametrize("days", ["0", "-3", "abc", "1.5"])
    def test_an_invalid_staging_retention_is_refused(self, days):
        env = {
            **self.BASE,
            "CLINICAL_ARTIFACT_LOCK_MODE": "COMPLIANCE",
            "CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS": days,
        }
        with pytest.raises(ArtifactStoreNotConfigured):
            settings_from_environment(env)

    def test_an_unsupported_provider_is_refused_and_nothing_else_is_claimed(self):
        with pytest.raises(ArtifactStoreNotConfigured):
            settings_from_environment({"CLINICAL_ARTIFACT_STORE": "minio"})

    def test_a_complete_configuration_builds_the_s3_store_with_the_stated_mode_and_days(self):
        env = {
            **self.BASE,
            "CLINICAL_ARTIFACT_LOCK_MODE": "governance",
            "CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS": "14",
        }
        settings = settings_from_environment(env)
        assert settings.store.lock_mode == "GOVERNANCE" and settings.staging_retention_days == 14
