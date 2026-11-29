"""
geper/api/tests/test_ops_n01_engine_environment.py
──────────────────────────────────────────────────
OPS-N01: the clinical-database credential must not reach the engine subprocess, and must not be a plain value in the Compose file.

The engine loads third-party model code at run time and has no use for any database or platform credential. The submission worker
used to start it with the worker's whole environment (`spawn_tracked(cmd, stdout=..., stderr=...)`, no `env=`), so the engine
could read the `clinical_worker` DSN, which reaches every tenant's rows. The worker now passes `engine_environment()`.

THE PROOF IS THE REAL SUBPROCESS: the worker is driven through `process_queued_submission` and the stand-in engine (a real child
process started by the real `spawn_tracked`) records the environment it actually received. No Docker is needed.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

from api import service_health, submission_worker
from api.submission_worker import engine_environment
from api.tests import test_processing_handoff as _h

# fixtures of the processing hand-off tests (same pattern as test_processing_services.py)
api = _h.api
dao = _h.dao
store = _h.store
store_path = _h.store_path
output_root = _h.output_root
engine = _h.engine
worker = _h.worker
org_a = _h.org_a
org_b = _h.org_b
vcf_path = _h.vcf_path
_cleanup_overrides = _h._cleanup_overrides
KEY_A = _h.KEY_A
submit = _h.submit
process = _h.process

REPO = Path(__file__).resolve().parents[3]
CREDENTIALS = {
    "CLINICAL_WORKER_DSN": "postgresql://clinical_worker:n01-worker-pw@db:5432/clinical",
    "CLINICAL_DSN": "postgresql://clinical_app:n01-legacy-pw@db:5432/clinical",
    "CLINICAL_WEB_DSN": "postgresql://clinical_web:n01-web-pw@db:5432/clinical",
    "CLINICAL_BOOTSTRAP_DSN": "postgresql://postgres:n01-admin-pw@db:5432/clinical",
    "CLINICAL_WORKER_PASSWORD": "n01-password",
    "CLINICAL_TOTP_SECRET_KEYS": "n01-totp-key",
    "CLINICAL_WORKER_DSN_FILE": "/run/secrets/clinical_worker_dsn",
    "GEPER_API_KEYS": "n01-api-key:00000000-0000-0000-0000-000000000000",
    "DATABASE_URL": "postgresql://u:n01-url-pw@db/x",
    "PGPASSWORD": "n01-pgpassword",
    "PGSERVICE": "n01-service",
    "SOME_APP_DB_PASSWORD": "n01-generic",
    "THING_SECRET": "n01-generic-secret",
}
NEEDED = {
    "PATH": "/usr/bin",
    "PYTHONPATH": "/app",
    "GEPER_AI_ONLY": "true",
    "GEPER_NCBI_EMAIL": "ops@example.invalid",
    "GEPER_NCBI_API_KEY": "n01-ncbi-key",  # a credential the ENGINE uses for its own NCBI calls: must be kept
    "HF_TOKEN": "n01-hf",  # same: model download
    "HF_HOME": "/root/.cache/huggingface",
    "GEPER_CACHE_DIR": "/app/geper/model_cache",
    "GEPER_PVS1_LOF_AF_MAX": "0.001",  # a clinical tunable: dropping one silently would change a classification
    "GEPER_BLAST_DATABASE": "",
    "STANDIN_MODE": "success",
}


def test_every_credential_is_removed_and_everything_the_engine_may_use_is_kept():
    result = engine_environment({**CREDENTIALS, **NEEDED})
    assert result == NEEDED, sorted(set(result) ^ set(NEEDED))


def test_it_works_on_a_copy_and_leaves_the_workers_own_environment_alone(monkeypatch):
    monkeypatch.setenv("CLINICAL_WORKER_DSN", "postgresql://w:pw@h/d")
    assert "CLINICAL_WORKER_DSN" not in engine_environment()
    assert os.environ["CLINICAL_WORKER_DSN"] == "postgresql://w:pw@h/d"  # the worker itself still needs it


def test_the_marker_match_is_case_insensitive_and_covers_the_tenant_switch():
    result = engine_environment({"clinical_dsn": "x", "Db_Password": "x", "CLINICAL_TENANT_MODE": "legacy", "LANG": "C"})
    assert result == {"LANG": "C"}


def test_the_engine_subprocess_really_receives_no_credential(
    api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, output_root, monkeypatch
):
    """END TO END through the real worker: a real child process, started by the real spawn_tracked, reports its environment."""
    for name, value in {**CREDENTIALS, **NEEDED}.items():
        if name not in ("PATH", "PYTHONPATH", "STANDIN_MODE"):
            monkeypatch.setenv(name, value)
    client = api(org_a["org_id"], KEY_A)
    sub_id = submit(client, org_a, vcf_path)
    done = process(worker, store, sub_id)
    assert done.status == "complete", done.error_message
    (run,) = engine.runs()
    received = run["environ"]
    leaked = {name for name in CREDENTIALS if name in received}
    assert not leaked, f"credentials reached the engine subprocess: {sorted(leaked)}"
    assert not any(value in " ".join(received.values()) for value in ("n01-worker-pw", "n01-legacy-pw", "n01-web-pw"))
    # and what the engine is meant to get did arrive, so this is not an empty environment passing the check by accident
    for name in ("GEPER_AI_ONLY", "GEPER_NCBI_API_KEY", "GEPER_PVS1_LOF_AF_MAX", "HF_TOKEN", "STANDIN_MODE", "STANDIN_LOG"):
        assert name in received, name


def test_the_spawn_call_passes_the_scrubbed_environment():
    """Structural guard: the spawn of the engine names `env=engine_environment()`; a refactor that drops it fails here."""
    text = Path(submission_worker.__file__).read_text(encoding="utf-8")
    call = re.search(r"proc = spawn_tracked\((.*?)\n\s{12,20}\)", text, re.S)
    assert call, "the engine spawn call was not found"
    assert "env=engine_environment()" in call.group(1)


# ── the credential arrives as a file secret ─────────────────────────────────────────────────────────────────────────


@pytest.fixture
def clean_env(monkeypatch):
    for name in ("CLINICAL_WORKER_DSN", "CLINICAL_WORKER_DSN_FILE", "CLINICAL_DSN", "CLINICAL_DSN_FILE", "CLINICAL_TENANT_MODE"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_a_file_secret_becomes_the_variable_and_the_file_variable_is_dropped(clean_env, tmp_path):
    secret = tmp_path / "dsn"
    secret.write_text("postgresql://clinical_worker:file-pw@db:5432/clinical\n", encoding="utf-8")
    clean_env.setenv("CLINICAL_WORKER_DSN_FILE", str(secret))
    assert service_health.load_secret_files() == []
    assert os.environ["CLINICAL_WORKER_DSN"] == "postgresql://clinical_worker:file-pw@db:5432/clinical"  # newline stripped
    assert "CLINICAL_WORKER_DSN_FILE" not in os.environ
    assert service_health.load_secret_files() == []  # idempotent


def test_a_worker_refuses_to_start_on_a_bad_secret_file_without_printing_it(clean_env, tmp_path, capsys):
    clean_env.setenv("GEPER_VCF_ROOT", str(tmp_path))
    secret = tmp_path / "dsn"
    secret.write_text("n01-secret-content", encoding="utf-8")
    for setup, code in (
        (lambda: clean_env.setenv("CLINICAL_WORKER_DSN_FILE", str(tmp_path / "missing")), "secret_file_unreadable"),
        (lambda: (clean_env.setenv("CLINICAL_WORKER_DSN_FILE", str(secret)), clean_env.setenv("CLINICAL_WORKER_DSN", "inline")), "secret_file_conflict"),
    ):
        setup()
        problems = service_health.load_secret_files()
        assert [c for c, _ in problems] == [code]
        assert "n01-secret-content" not in repr(problems) and "inline" not in repr(problems)
        clean_env.delenv("CLINICAL_WORKER_DSN", raising=False)
        clean_env.delenv("CLINICAL_WORKER_DSN_FILE", raising=False)
    empty = tmp_path / "empty"
    empty.write_text("\n", encoding="utf-8")
    clean_env.setenv("CLINICAL_WORKER_DSN_FILE", str(empty))
    assert [c for c, _ in service_health.load_secret_files()] == ["secret_file_empty"]


def test_only_the_listed_variables_are_ever_followed(clean_env, tmp_path):
    secret = tmp_path / "x"
    secret.write_text("v", encoding="utf-8")
    clean_env.setenv("GEPER_API_KEYS_FILE", str(secret))
    clean_env.delenv("GEPER_API_KEYS", raising=False)
    assert service_health.load_secret_files() == []
    assert "GEPER_API_KEYS" not in os.environ


def test_validate_reads_the_file_secret_for_both_workers(clean_env, tmp_path):
    secret = tmp_path / "dsn"
    secret.write_text("postgresql://clinical_worker:pw@db:5432/clinical", encoding="utf-8")
    clean_env.setenv("CLINICAL_WORKER_DSN_FILE", str(secret))
    for role in ("submission_worker", "retry_worker"):
        clean_env.setenv("CLINICAL_WORKER_DSN_FILE", str(secret))
        clean_env.delenv("CLINICAL_WORKER_DSN", raising=False)
        codes = {code for code, _ in service_health.validate(role)}
        assert "clinical_dsn_missing" not in codes, role


# ── the Compose file ────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load((REPO / "docker-compose.processing.yml").read_text(encoding="utf-8"))


def test_no_processing_service_carries_a_database_dsn_by_value(compose):
    for name, service in compose["services"].items():
        env = service.get("environment", {})
        for key in env:
            assert not re.fullmatch(r"CLINICAL_(WORKER_|WEB_|AUTH_|BOOTSTRAP_)?DSN", key), f"{name}: {key} is a by-value DSN"
            assert "PASSWORD" not in key, f"{name}: {key}"


def test_the_two_workers_receive_the_dsn_as_a_mounted_file_secret_and_the_api_does_not(compose):
    services = compose["services"]
    for name in ("processing-worker", "processing-retry-worker"):
        assert services[name]["environment"]["CLINICAL_WORKER_DSN_FILE"] == "/run/secrets/clinical_worker_dsn", name
        assert services[name]["secrets"] == ["clinical_worker_dsn"], name
    assert "secrets" not in services["processing-api"]
    assert not any("DSN" in key for key in services["processing-api"]["environment"])
    assert compose["secrets"] == {"clinical_worker_dsn": {"file": "${CLINICAL_SECRETS_DIR:-./secrets}/clinical_worker_dsn"}}
