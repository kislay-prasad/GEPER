"""
DATA-02 (part): `record_pipeline_result` is the worker's System principal only, and a notification read receipt needs a staff role.
(Stabilisation sprint.)

BEFORE (reproduced by the audit): a session holding NO role called `record_pipeline_result(...)` on a sample whose QC was still
`pending` and it wrote a sequencing run, a VCF, an interpretation carrying arbitrary caller-supplied JSON, and a draft report; a
session with no role could also record read receipts.

NOT DONE HERE, AND WHY: gating `create_interpretation` / `create_report` / `create_reanalysis`. The code records an explicit earlier
human ruling that widening or narrowing who may trigger these "is a separate decision, not this commit's"; it is on the decision
list. Nor does this change whether a receipt may name a user other than the caller (existing tests pin that).
"""

import hashlib

import pytest

from clinical.data_access import AuthorizationError
from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    world,
)


def _vcf(tmp_path):
    p = tmp_path / "t.vcf"
    p.write_text("##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n17\t100\t.\tC\tT\t.\tPASS\t.\n")
    return str(p), hashlib.sha256(p.read_bytes()).hexdigest()


class TestRecordPipelineResultIsSystemOnly:
    @pytest.mark.parametrize("who", ["nobody", "orderer", "auditor", "approver", "interpreter", "admin"])
    def test_every_human_account_is_refused_and_nothing_is_written(self, dao, world, conn, tmp_path, who):
        import uuid

        a = world["a"]
        path, digest = _vcf(tmp_path)
        with pytest.raises(AuthorizationError):
            dao.record_pipeline_result(a[who], uuid.uuid4(), path, digest, {"anything": "attacker supplied"})
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM interpretations WHERE org_id = %s", (a["org_id"],))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM sequencing_runs WHERE org_id = %s", (a["org_id"],))
            assert cur.fetchone()[0] == 0

    def test_the_gate_runs_before_the_sample_lookup(self, dao, world, tmp_path):
        """A role-less caller learns nothing about whether a sample id exists: the refusal is the role gate, not NotFound."""
        import uuid

        a = world["a"]
        path, digest = _vcf(tmp_path)
        with pytest.raises(AuthorizationError):
            dao.record_pipeline_result(a["nobody"], uuid.uuid4(), path, digest, {})


class TestReceiptsNeedAStaffRole:
    def test_a_roleless_session_cannot_record_a_receipt(self, dao, world):
        import uuid

        a = world["a"]
        with pytest.raises(AuthorizationError):
            dao.record_notification_read_receipt(a["nobody"], uuid.uuid4(), a["nobody_id"])

    def test_an_auditor_cannot_record_a_receipt(self, dao, world):
        import uuid

        a = world["a"]
        with pytest.raises(AuthorizationError):
            dao.record_notification_read_receipt(a["auditor"], uuid.uuid4(), a["auditor_id"])


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
