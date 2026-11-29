"""
THE PLATFORM PLANE IN COMPOSE (WP2; design 2i): pins of the `clinical-platform` service and the `clinical-platform-bootstrap` job as they are in
`docker-compose.clinical.yml`, the secrets script and `.env.clinical.example`. File-level only: Docker is not run here (the single Docker owner, WP6, runs the
stack). Each pin names the reason it exists; none loosens an existing pin of `test_w171_compose_and_secrets.py` / `test_w170_deployment_files.py` /
`test_ops_n05_n13_n14_deployment_files.py`, which still run on the whole file and now also cover the new services.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.clinical.yml"
SCRIPT = ROOT / "scripts" / "clinical-secrets.sh"
ENV_EXAMPLE = ROOT / ".env.clinical.example"


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def env_of(service):
    env = service.get("environment") or {}
    return dict(env) if isinstance(env, dict) else dict(item.split("=", 1) for item in env)


class TestThePlatformService:
    def test_it_is_a_separate_opt_in_service_with_its_own_listener_and_command(self, compose):
        svc = compose["services"]["clinical-platform"]
        assert svc["profiles"] == ["platform"]  # not started by a plain `up`
        command = svc["command"]
        assert (
            command[:4] == ["python", "-m", "uvicorn", "clinical.platform_app:app"]
            and command[command.index("--port") + 1] == "8001"
        )
        assert command[command.index("--workers") + 1] == "1"  # the login throttle is per process
        assert (
            "--no-server-header" in command
            and command[command.index("--log-config") + 1] == "/app/clinical/log_config.json"
        )
        assert "clinical.app:app" not in command  # the tenant application is not what it serves
        assert svc["image"] == compose["services"]["clinical-api"]["image"]  # the same image, a different process
        assert "clinical-platform" not in {n for n, s in compose["services"].items() if "profiles" not in s}

    def test_it_is_hardened_like_the_tenant_service(self, compose):
        svc, api = compose["services"]["clinical-platform"], compose["services"]["clinical-api"]
        for key in ("user", "read_only", "tmpfs", "cap_drop", "security_opt"):
            assert svc[key] == api[key], key
        assert (
            svc["read_only"] is True
            and svc["cap_drop"] == ["ALL"]
            and svc["security_opt"] == ["no-new-privileges:true"]
        )
        assert not str(svc["user"]).startswith("0") and str(svc["user"]).startswith("${CLINICAL_UID:-10001}")
        assert svc["logging"] == api["logging"]
        assert (
            not svc.get("privileged")
            and not svc.get("volumes")
            and not svc.get("cap_add")
            and "network_mode" not in svc
        )

    def test_it_sets_every_resource_limit(self, compose):
        svc = compose["services"]["clinical-platform"]
        assert (
            svc["mem_limit"] == svc["memswap_limit"] == "${CLINICAL_PLATFORM_MEM_LIMIT:-512m}"
        )  # no swap: killed rather than swapping the host
        assert svc["cpus"] == "${CLINICAL_PLATFORM_CPUS:-0.5}" and svc["pids_limit"] == 128

    def test_the_health_check_probes_its_own_port_and_its_own_readiness(self, compose):
        test = compose["services"]["clinical-platform"]["healthcheck"]["test"]
        assert (
            test[0] == "CMD" and "http://127.0.0.1:8001/readyz" in test[-1] and "8000" not in test[-1]
        )  # the image's own check probes 8000

    def test_it_waits_for_the_init_job_and_restarts_unless_stopped(self, compose):
        svc = compose["services"]["clinical-platform"]
        assert svc["depends_on"]["clinical-init"] == {"condition": "service_completed_successfully"}
        assert svc["restart"] == "unless-stopped"

    def test_it_publishes_only_on_loopback_and_sits_on_the_internal_database_network(self, compose):
        svc = compose["services"]["clinical-platform"]
        assert svc["ports"] == ["127.0.0.1:${CLINICAL_PLATFORM_PORT:-8001}:8001"]
        assert set(svc["networks"]) == {"db", "app"}
        assert compose["networks"]["db"]["internal"] is True

    def test_it_holds_only_the_platform_credential_and_the_key_shares(self, compose):
        svc = compose["services"]["clinical-platform"]
        assert set(svc["secrets"]) == {
            "clinical_platform_dsn",
            "clinical_totp_key_share_a",
            "clinical_totp_key_share_b",
        }
        env = env_of(svc)
        assert env["CLINICAL_PLATFORM_DSN_FILE"] == "/run/secrets/clinical_platform_dsn"
        # no tenant credential of any kind, no shared or owner DSN, no password: a tenant DSN here would be a way for the platform process to read tenants
        forbidden = {
            "CLINICAL_DSN",
            "CLINICAL_DSN_FILE",
            "CLINICAL_WEB_DSN",
            "CLINICAL_WEB_DSN_FILE",
            "CLINICAL_AUTH_DSN",
            "CLINICAL_AUTH_DSN_FILE",
            "CLINICAL_WORKER_DSN",
            "CLINICAL_WORKER_DSN_FILE",
            "CLINICAL_BOOTSTRAP_DSN",
            "CLINICAL_BOOTSTRAP_DSN_FILE",
            "CLINICAL_TENANT_MODE",
        }
        assert not forbidden & set(env), forbidden & set(env)
        assert not [k for k in env if k.endswith("PASSWORD") or k.endswith("PASSWORD_FILE")]
        for key, value in env.items():
            if re.search(r"DSN|PASSWORD|KEY|SECRET|TOKEN", key):
                assert key.endswith("_FILE") and value.startswith("/run/secrets/"), key
        assert (
            env["CLINICAL_TOTP_KEY_SHARE_A_FILE"] == "/run/secrets/clinical_totp_key_share_a"
        )  # the D-09 custody, the same two files as the API
        assert "CLINICAL_ENABLE_DOCS" not in env  # the documentation routes stay off

    def test_the_tenant_service_definition_is_untouched_by_the_platform_plane(self, compose):
        api = compose["services"]["clinical-api"]
        assert not [
            k for k in env_of(api) if k.startswith("CLINICAL_PLATFORM")
        ]  # (CLINICAL_REPORT_PLATFORM_SAMPLE_ID is an unrelated report setting)
        assert set(api["secrets"]) == {
            "clinical_web_dsn",
            "clinical_auth_dsn",
            "clinical_totp_key_share_a",
            "clinical_totp_key_share_b",
        }
        assert api["ports"] == ["127.0.0.1:${CLINICAL_API_PORT:-8000}:8000"] and "profiles" not in api
        assert not [k for k in env_of(compose["services"]["clinical-provision"]) if k.startswith("CLINICAL_PLATFORM")]


class TestTheBootstrapJob:
    def test_it_is_a_one_shot_operator_job_with_no_password_secret(self, compose):
        job = compose["services"]["clinical-platform-bootstrap"]
        assert job["profiles"] == ["ops"] and job["restart"] == "no"
        assert job["entrypoint"] == ["docker-entrypoint.sh", "python", "-m", "clinical.platform_bootstrap"]
        assert job["command"] == ["--help"]  # nothing happens unless the custodian passes their own arguments
        assert set(job["secrets"]) == {
            "clinical_platform_dsn"
        }  # NO password secret: nobody holds a credential for the new operators
        assert env_of(job) == {"CLINICAL_PLATFORM_DSN_FILE": "/run/secrets/clinical_platform_dsn"}
        assert job["networks"] == ["db"]
        for key in ("read_only", "cap_drop", "security_opt", "user"):
            assert job[key] == compose["services"]["clinical-provision"][key], key
        assert job["mem_limit"] == job["memswap_limit"] and job["pids_limit"] and job["cpus"]
        assert job["depends_on"]["clinical-init"] == {"condition": "service_completed_successfully"}

    def test_the_break_glass_recovery_job_is_separate_and_is_the_only_one_with_the_owner_secret_among_the_platform_jobs(self, compose):
        """Final freeze (founder-confirmed bootstrap-code recovery, WP10): `reissue-code` needs the administrative DSN, so it is its OWN one-shot job in
        the `ops` profile; the routine custodian job `clinical-platform-bootstrap` must never hold that secret."""
        job = compose["services"]["clinical-platform-recovery"]
        assert job["profiles"] == ["ops"] and job["restart"] == "no"
        assert job["entrypoint"] == ["docker-entrypoint.sh", "python", "-m", "clinical.platform_bootstrap", "reissue-code"]
        assert job["command"] == ["--help"]  # nothing happens unless the attesting people pass their own arguments
        assert set(job["secrets"]) == {"clinical_bootstrap_dsn"}  # not the platform DSN: the command refuses an application role
        assert env_of(job) == {"CLINICAL_BOOTSTRAP_DSN_FILE": "/run/secrets/clinical_bootstrap_dsn"}
        assert job["networks"] == ["db"] and "ports" not in job
        for key in ("read_only", "cap_drop", "security_opt", "user"):
            assert job[key] == compose["services"]["clinical-provision"][key], key
        assert job["mem_limit"] == job["memswap_limit"] and job["pids_limit"] and job["cpus"]
        assert job["depends_on"]["clinical-init"] == {"condition": "service_completed_successfully"}
        assert "clinical_bootstrap_dsn" not in compose["services"]["clinical-platform-bootstrap"]["secrets"]
        assert "clinical_bootstrap_dsn" not in compose["services"]["clinical-platform"]["secrets"]

    def test_the_repository_holds_no_operator_credential_and_the_secrets_are_declared_as_files(self, compose):
        assert compose["secrets"]["clinical_platform_dsn"] == {
            "file": "${CLINICAL_SECRETS_DIR:-./secrets}/clinical_platform_dsn"
        }
        assert compose["secrets"]["clinical_platform_password"] == {
            "file": "${CLINICAL_SECRETS_DIR:-./secrets}/clinical_platform_password"
        }
        init = compose["services"]["clinical-init"]
        # WP6b (Docker run): the init job that runs in EVERY deployment no longer receives the platform password, so a deployment without the platform
        # profile keeps `clinical_platform` NOLOGIN (decision D12); the job that sets LOGIN exists only in the `platform` profile.
        assert "CLINICAL_PLATFORM_PASSWORD_FILE" not in env_of(init) and "clinical_platform_password" not in init["secrets"]
        pinit = compose["services"]["clinical-platform-init"]
        assert pinit["profiles"] == ["platform"]
        assert env_of(pinit)["CLINICAL_PLATFORM_PASSWORD_FILE"] == "/run/secrets/clinical_platform_password"
        assert compose["services"]["clinical-platform"]["depends_on"]["clinical-platform-init"] == {"condition": "service_completed_successfully"}
        assert compose["services"]["clinical-platform-bootstrap"]["depends_on"]["clinical-platform-init"] == {
            "condition": "service_completed_successfully",
            "required": False,
        }
        for key in ("read_only", "cap_drop", "security_opt", "user"):
            assert pinit[key] == compose["services"]["clinical-init"][key], key
        assert "CLINICAL_WEB_PASSWORD_FILE" not in env_of(pinit)  # it leaves the three application roles exactly as clinical-init set them
        text = COMPOSE.read_text(encoding="utf-8")
        assert not re.search(r"clinical_platform:[^@\s]+@", text), (
            "a connection string with a password is in the compose file"
        )
        for path in (COMPOSE, SCRIPT, ENV_EXAMPLE):
            assert not re.search(r"operator_admin.*password\s*[:=]\s*\S{8,}", path.read_text(encoding="utf-8"), re.I), (
                path.name
            )


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh")
class TestTheSecretsScriptAndTheEnvExample:
    def test_the_script_creates_the_platform_files_consistently_and_check_accepts_them(self, tmp_path):
        d = tmp_path / "sec"
        env = dict(os.environ)
        done = subprocess.run(
            ["sh", str(SCRIPT), "--dir", str(d), "--db-host", "db.internal", "--db-name", "ehr"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env=env,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        password = (d / "clinical_platform_password").read_text().strip()
        assert re.fullmatch(r"[0-9a-f]{48}", password)
        assert (
            d / "clinical_platform_dsn"
        ).read_text().strip() == f"postgresql://clinical_platform:{password}@db.internal:5432/ehr"
        assert (
            oct((d / "clinical_platform_dsn").stat().st_mode & 0o777) == "0o600"
            and oct((d / "clinical_platform_password").stat().st_mode & 0o777) == "0o600"
        )
        assert password not in done.stdout + done.stderr  # never printed
        distinct = {
            (d / n).read_text()
            for n in (
                "clinical_platform_password",
                "clinical_web_password",
                "clinical_auth_password",
                "clinical_worker_password",
            )
        }
        assert len(distinct) == 4  # no shared secret between roles
        # a missing platform file is a FAIL of --check (an old deployment is told to re-run the script)
        (d / "clinical_platform_dsn").unlink()
        failing = subprocess.run(
            ["sh", str(SCRIPT), "--check", "--dir", str(d)], cwd=tmp_path, capture_output=True, text=True, env=env
        )
        assert failing.returncode == 1 and "clinical_platform_dsn is missing" in failing.stdout

    def test_the_no_platform_flag_makes_the_two_platform_files_optional_and_only_those(self, tmp_path):
        """WP6b: a deployment WITHOUT the platform plane (decision D12) neither creates nor requires the platform password and DSN."""
        d = tmp_path / "secnp"
        done = subprocess.run(["sh", str(SCRIPT), "--dir", str(d), "--no-platform"], cwd=tmp_path, capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr
        assert not (d / "clinical_platform_password").exists() and not (d / "clinical_platform_dsn").exists()
        assert len([p for p in d.iterdir() if p.is_file()]) == 12  # the fourteen files of a full set, minus those two
        plain = subprocess.run(["sh", str(SCRIPT), "--check", "--dir", str(d)], cwd=tmp_path, capture_output=True, text=True)
        assert plain.returncode == 1 and "clinical_platform_password is missing" in plain.stdout  # the DEFAULT still requires them
        lenient = subprocess.run(["sh", str(SCRIPT), "--check", "--dir", str(d), "--no-platform"], cwd=tmp_path, capture_output=True, text=True)
        assert lenient.returncode == 0, lenient.stdout
        # a later run WITHOUT the flag creates exactly the two missing files and keeps the rest
        again = subprocess.run(["sh", str(SCRIPT), "--dir", str(d)], cwd=tmp_path, capture_output=True, text=True)
        assert again.returncode == 0 and "created  clinical_platform_password" in again.stdout and "created  clinical_platform_dsn" in again.stdout

    def test_the_env_example_documents_the_platform_variables_commented_out_and_secret_free(self):
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        for name in (
            "CLINICAL_PLATFORM_PORT",
            "CLINICAL_PLATFORM_MEM_LIMIT",
            "CLINICAL_PLATFORM_CPUS",
            "CLINICAL_PLATFORM_FORWARDED_ALLOW_IPS",
            "CLINICAL_PLATFORM_TRUSTED_PROXIES",
            "CLINICAL_PLATFORM_ALLOWED_ORIGINS",
        ):
            assert re.search(rf"^# {name}=", text, re.M), name
        active = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        assert not [line for line in active if "PLATFORM" in line]  # nothing is set by default
        assert not re.search(r"PLATFORM.*(PASSWORD|DSN)\s*=\s*\S", text)  # no secret in the example
        assert not re.search(r"PLATFORM_(TRUSTED_PROXIES|FORWARDED_ALLOW_IPS)\s*=\s*\S*\*", text)

    def test_every_variable_substitution_of_the_new_services_has_a_default(self, compose):
        for name in ("clinical-platform", "clinical-platform-bootstrap"):
            blob = yaml.safe_dump(compose["services"][name])
            for match in re.finditer(r"\$\{([A-Z_]+)([^}]*)\}", blob):
                assert match.group(2).startswith(":-"), (name, match.group(0))
