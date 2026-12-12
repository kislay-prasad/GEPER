# ruff: noqa: F811  (fixtures are imported from test_w135_patient_report_access and re-used as parameters)
"""Staff UI route 4: the sender (geper/api/analysis_request_sender.py) against a real clinical database and a FAKE Bij AI
service (a transport that records what it was sent and answers as told). Nothing leaves the process. SYNTHETIC DATA ONLY."""

from __future__ import annotations

import uuid

import pytest

from clinical.tests.test_analysis_requests import VCF, _ask, _make_due, _row, _sample
from clinical.tests.test_w135_patient_report_access import (  # noqa: F401  (fixtures are used by name)
    clinical_dsn,
    conn,
    dao,
    world,
)
from geper.api.analysis_request_sender import (
    AnalysisRequestSender,
    SenderConfigError,
    load_config,
    parse_api_keys,
    submission_key,
)

BASE = "https://bij-ai.synthetic.invalid"


class FakeService:
    """Answers POST /interpretations and GET /interpretations/{id} from scripted replies; records every call."""

    def __init__(self):
        self.calls = []
        self.post_reply = (202, {"id": "sub-1", "status": "queued"})
        self.get_reply = (200, {"id": "sub-1", "status": "running"})

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, dict(headers), body))
        reply = self.post_reply if method == "POST" else self.get_reply
        if isinstance(reply, Exception):
            raise reply
        return reply

    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


@pytest.fixture()
def service():
    return FakeService()


def _sender(dao, world, service, orgs=("a",)):
    keys = {world[tag]["org_id"]: f"synthetic-key-{tag}" for tag in orgs}
    return AnalysisRequestSender(dao, BASE, keys, transport=service)


def _exceptions(conn, order_id):
    with conn.cursor() as cur:
        cur.execute("SELECT reason_code FROM exceptions WHERE order_id = %s", (order_id,))
        return [r[0] for r in cur.fetchall()]


class TestSending:
    def test_a_request_is_sent_followed_and_completed(self, dao, conn, world, service):
        org = world["a"]
        order_id, sample_id, consent_id = _sample(dao, org)
        made = _ask(dao, org["staff"], sample_id)
        sender = _sender(dao, world, service)

        assert sender.run_once()["dispatched"] == 1
        [(method, url, headers, body)] = service.posts()
        assert url == f"{BASE}/interpretations" and headers == {"X-Api-Key": "synthetic-key-a"}
        assert body == {
            "submission_key": submission_key(made["request_id"]),
            "vcf_path": VCF,
            "assembly": "GRCh38",
            "sample_ref": "SYNTH-001",
            "consent_ref": str(consent_id),
            "order_id": str(order_id),
            "sample_id": str(sample_id),
        }
        assert _row(conn, made["request_id"])[0] == "dispatched"

        sender.run_once()  # still running on the service: nothing changes, nothing is re-sent
        assert len(service.posts()) == 1 and _row(conn, made["request_id"])[0] == "dispatched"
        assert service.calls[-1][1] == f"{BASE}/interpretations/sub-1"

        interpretation_id = uuid.uuid4()
        service.get_reply = (200, {"id": "sub-1", "status": "complete", "interpretation_id": str(interpretation_id)})
        assert sender.run_once()["completed"] == 1
        assert _row(conn, made["request_id"]) == ("completed", 1, None, "sub-1", interpretation_id)

    def test_an_organisation_without_a_key_sends_nothing(self, dao, conn, world, service):
        _, sample_id, _ = _sample(dao, world["b"])
        made = _ask(dao, world["b"]["staff"], sample_id)
        _sender(dao, world, service, orgs=("a",)).run_once()
        assert service.calls == [] and _row(conn, made["request_id"])[:2] == ("queued", 0)

    def test_a_cancelled_order_is_never_sent(self, dao, conn, world, service):
        org = world["a"]
        order_id, sample_id, _ = _sample(dao, org)
        made = _ask(dao, org["staff"], sample_id)
        dao.cancel_order(org["staff"], order_id)
        _sender(dao, world, service).run_once()
        assert service.calls == [] and _row(conn, made["request_id"])[0] == "cancelled"


class TestFailures:
    def test_a_refused_request_fails_with_a_clinical_exception(self, dao, conn, world, service):
        org = world["a"]
        order_id, sample_id, _ = _sample(dao, org)
        made = _ask(dao, org["staff"], sample_id)
        service.post_reply = (400, {"detail": "vcf_path is outside the approved directory"})
        assert _sender(dao, world, service).run_once()["failed"] == 1
        assert _row(conn, made["request_id"])[:3] == ("failed", 1, "bij_ai_refused_400")
        assert _exceptions(conn, order_id) == ["vcf_path_invalid"]

    @pytest.mark.parametrize(
        "reply, code",
        [(OSError("no route"), "bij_ai_unreachable"), ((503, None), "bij_ai_http_503"), ((401, None), "bij_ai_key_refused")],
    )
    def test_a_transient_answer_is_retried_later(self, dao, conn, world, service, reply, code):
        org = world["a"]
        _, sample_id, _ = _sample(dao, org)
        made = _ask(dao, org["staff"], sample_id)
        service.post_reply = reply
        assert _sender(dao, world, service).run_once()["retry"] == 1
        assert _row(conn, made["request_id"])[:3] == ("queued", 1, code)

    def test_a_resend_after_a_crash_is_a_replay_with_the_same_key(self, dao, conn, world, service):
        org = world["a"]
        _, sample_id, _ = _sample(dao, org)
        made = _ask(dao, org["staff"], sample_id)
        dao.claim_due_analysis_requests(dao._create_system_session(org["org_id"]))  # a sender claimed it, then died
        _make_due(conn, made["request_id"])
        service.post_reply = (200, {"id": "sub-1", "status": "running"})  # the service already had it
        _sender(dao, world, service).run_once()
        assert [c[3]["submission_key"] for c in service.posts()] == [submission_key(made["request_id"])]
        assert _row(conn, made["request_id"])[:2] == ("dispatched", 2)

    def test_a_failed_run_is_recorded_without_a_second_exception(self, dao, conn, world, service):
        org = world["a"]
        order_id, sample_id, _ = _sample(dao, org)
        made = _ask(dao, org["staff"], sample_id)
        sender = _sender(dao, world, service)
        sender.run_once()
        service.get_reply = (200, {"id": "sub-1", "status": "failed", "error_message": "synthetic"})
        assert sender.run_once()["failed"] == 1
        assert _row(conn, made["request_id"])[:3] == ("failed", 1, "bij_ai_run_failed")
        assert _exceptions(conn, order_id) == []  # the service's own worker records a failed run


class TestConfiguration:
    ORG = "11111111-1111-4111-8111-111111111111"

    def _env(self, **extra):
        env = {
            "GEPER_ANALYSIS_SENDER_DATA_CLASS": "synthetic",
            "BIJ_AI_API_URL": BASE,
            "ANALYSIS_SENDER_API_KEYS": f"{self.ORG}:not-a-real-key",
        }
        env.update(extra)
        return {k: v for k, v in env.items() if v is not None}

    def test_a_valid_configuration(self):
        assert load_config(self._env()) == (BASE, {uuid.UUID(self.ORG): "not-a-real-key"})

    def test_it_refuses_to_start_without_the_synthetic_data_acknowledgement(self):
        for value in (None, "", "real", "SYNTHETIC "):
            with pytest.raises(SenderConfigError, match="DPDP"):
                load_config(self._env(GEPER_ANALYSIS_SENDER_DATA_CLASS=value))

    def test_plain_http_needs_an_explicit_local_flag(self):
        with pytest.raises(SenderConfigError):
            load_config(self._env(BIJ_AI_API_URL="http://bij-ai.local:8000"))
        assert load_config(self._env(BIJ_AI_API_URL="http://bij-ai.local:8000", ANALYSIS_SENDER_ALLOW_HTTP="1"))[0] == "http://bij-ai.local:8000"
        for bad in (None, "ftp://x", "https://x/?q=1", "bij-ai"):
            with pytest.raises(SenderConfigError):
                load_config(self._env(BIJ_AI_API_URL=bad))

    def test_malformed_keys_are_refused_without_echoing_them(self):
        for value in ("", "not-a-uuid:secret-value-1", f"{self.ORG}:", f"{self.ORG}:a,{self.ORG}:b"):
            with pytest.raises(SenderConfigError) as caught:
                parse_api_keys(value)
            assert "secret-value-1" not in str(caught.value)
