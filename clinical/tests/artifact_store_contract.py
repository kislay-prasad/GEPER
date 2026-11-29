"""
The executable contract for a `FinalArtifactStore` provider (D-07).

A provider is claimed to be supported ONLY after this contract has been run against a real instance of it and passed. The in-memory
provider runs it in every test run; the Amazon S3 provider has a live variant (`test_stab_d07_artifact_store.py`, marker
`live_aws`, skipped unless a bucket is configured) which this repository's CI has NOT run. No other provider (MinIO, another
S3-compatible service, an on-premises appliance) is claimed until its own run of this contract has passed.

Use: subclass `ArtifactStoreContract` in a test module and implement `make_store()` (a fresh, empty, versioned, lock-enabled store).
"""

import datetime as dt
import os

import pytest

from clinical.artifact_store import (
    ArtifactObjectCorrupt,
    ArtifactObjectMissing,
    ArtifactRetentionError,
    sha256_hex,
    verified_put,
    verified_read,
)

FAR = dt.datetime(2040, 1, 1, tzinfo=dt.timezone.utc)
FARTHER = dt.datetime(2045, 1, 1, tzinfo=dt.timezone.utc)
# W6 / B7: a run against a REAL bucket must not lock throw-away objects until 2040 (COMPLIANCE would make that irreversible). The
# real-bucket runner (`scripts/run_artifact_store_contract.py contract --retention-days N`) sets this variable; every other run
# (the in-memory provider, the emulator tests) keeps the dates above.
_DAYS = os.environ.get("CLINICAL_CONTRACT_RETENTION_DAYS", "").strip()
if _DAYS.isdigit() and int(_DAYS) > 0:
    # whole seconds: S3 stores the retain-until date without microseconds, and the contract compares it for equality
    FAR = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=int(_DAYS))).replace(microsecond=0)
    FARTHER = FAR + dt.timedelta(days=int(_DAYS))
BODY = b"%PDF-1.7 contract body \x00\x01\x02"


class ArtifactStoreContract:
    def make_store(self):  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def test_it_has_no_delete_or_overwrite_surface(self):
        store = self.make_store()
        public = {n for n in dir(store) if not n.startswith("_") and callable(getattr(store, n))}
        assert not {n for n in public if "delete" in n.lower() or "remove" in n.lower() or "overwrite" in n.lower()}, (
            public
        )

    def test_a_write_returns_a_version_and_reads_back_exactly(self):
        store = self.make_store()
        stored = store.put_immutable("k/a", BODY, sha256_hex(BODY), FAR)
        assert stored.version_id and stored.size == len(BODY) and stored.sha256 == sha256_hex(BODY)
        assert store.read("k/a", stored.version_id) == BODY

    def test_a_second_write_to_the_same_key_is_a_new_version_and_the_first_is_untouched(self):
        store = self.make_store()
        first = store.put_immutable("k/a", BODY, sha256_hex(BODY), FAR)
        other = BODY + b"x"
        second = store.put_immutable("k/a", other, sha256_hex(other), FAR)
        assert first.version_id != second.version_id
        assert store.read("k/a", first.version_id) == BODY and store.read("k/a", second.version_id) == other

    def test_a_body_that_does_not_match_the_supplied_checksum_is_refused(self):
        store = self.make_store()
        with pytest.raises(ArtifactObjectCorrupt):
            store.put_immutable("k/b", BODY, sha256_hex(b"something else"), FAR)

    def test_a_missing_object_or_version_is_reported_as_missing(self):
        store = self.make_store()
        with pytest.raises(ArtifactObjectMissing):
            store.read("k/none", "v-nope")
        stored = store.put_immutable("k/a", BODY, sha256_hex(BODY), FAR)
        with pytest.raises(ArtifactObjectMissing):
            store.read("k/a", stored.version_id + "-wrong")

    def test_retention_can_be_extended_and_never_shortened(self):
        store = self.make_store()
        stored = store.put_immutable("k/a", BODY, sha256_hex(BODY), FAR)
        store.extend_retention("k/a", stored.version_id, FARTHER)
        assert store.head("k/a", stored.version_id).retain_until == FARTHER
        with pytest.raises(ArtifactRetentionError):
            store.extend_retention("k/a", stored.version_id, FAR)
        assert store.head("k/a", stored.version_id).retain_until == FARTHER

    def test_a_legal_hold_can_be_set_and_cleared_independently_of_retention(self):
        store = self.make_store()
        stored = store.put_immutable("k/a", BODY, sha256_hex(BODY), FAR)
        assert store.head("k/a", stored.version_id).legal_hold is False
        store.set_legal_hold("k/a", stored.version_id, True)
        assert store.head("k/a", stored.version_id).legal_hold is True
        assert store.head("k/a", stored.version_id).retain_until == FAR
        store.set_legal_hold("k/a", stored.version_id, False)
        assert store.head("k/a", stored.version_id).legal_hold is False

    def test_versions_under_a_prefix_are_listed(self):
        store = self.make_store()
        a = store.put_immutable("p/one", BODY, sha256_hex(BODY), FAR)
        store.put_immutable("q/two", BODY, sha256_hex(BODY), FAR)
        listed = list(store.list_versions("p/"))
        assert [(k, v) for k, v, _ in listed] == [("p/one", a.version_id)]

    def test_verified_put_and_verified_read_round_trip_and_refuse_a_wrong_hash_or_size(self):
        store = self.make_store()
        stored = verified_put(store, "k/v", BODY, FAR)
        assert verified_read(store, "k/v", stored.version_id, sha256_hex(BODY), len(BODY)) == BODY
        with pytest.raises(ArtifactObjectCorrupt):
            verified_read(store, "k/v", stored.version_id, sha256_hex(b"other"), len(BODY))
        with pytest.raises(ArtifactObjectCorrupt):
            verified_read(store, "k/v", stored.version_id, sha256_hex(BODY), len(BODY) + 1)
