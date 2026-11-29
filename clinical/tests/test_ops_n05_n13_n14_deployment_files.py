"""
clinical/tests/test_ops_n05_n13_n14_deployment_files.py
───────────────────────────────────────────────────────
Static (no Docker, no database) checks of three deployment findings:

OPS-N05  no resource limit on any container in any Compose file. Every service of docker-compose.yml, docker-compose.clinical.yml and
         docker-compose.processing.yml now sets mem_limit, memswap_limit (equal: no swap), cpus and pids_limit.
OPS-N13  the clinical test runner bind-mounts the WHOLE checkout, which in the documented default layout contains ./secrets. A
         one-shot `clinical-test-guard` job refuses to let the runner start while a secret-named file is under the checkout.
OPS-N14  the legacy clinical/Dockerfile (root, no file secrets, no log redaction, includes the tests) refuses to build unless the
         superseded status is acknowledged.

WHAT THIS CANNOT SHOW: that a container honours a limit, that the numbers suit a real host (they are unmeasured starting points),
that the guard job runs under Docker, or that the legacy build fails under a real `docker build`. The shell/Python snippets that the
YAML and the Dockerfile carry are EXECUTED here, so the logic is tested; the daemon is not.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
FILES = {
    "docker-compose.yml": REPO / "docker-compose.yml",
    "docker-compose.clinical.yml": REPO / "docker-compose.clinical.yml",
    "docker-compose.processing.yml": REPO / "docker-compose.processing.yml",
}
LIMIT_KEYS = ("mem_limit", "memswap_limit", "cpus", "pids_limit")


def _load(name):
    return yaml.safe_load(FILES[name].read_text(encoding="utf-8"))


def _default(value):
    """`${VAR:-default}` -> default; a literal stays itself."""
    match = re.fullmatch(r"\$\{[A-Z_]+:-([^}]*)\}", str(value))
    return match.group(1) if match else str(value)


def _bytes(text):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([bkmg]?)", str(text).lower())
    assert match, f"not a memory size: {text!r}"
    return float(match.group(1)) * {"": 1, "b": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[match.group(2)]


# ── OPS-N05 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(FILES))
def test_every_service_sets_memory_swap_cpu_and_process_limits(name):
    services = _load(name)["services"]
    assert services
    for service, spec in services.items():
        for key in LIMIT_KEYS:
            assert spec.get(key) not in (None, "", 0), f"{name}: {service} has no {key}"


@pytest.mark.parametrize("name", sorted(FILES))
def test_the_limits_are_sane_numbers_and_swap_is_not_extra_memory(name):
    for service, spec in _load(name)["services"].items():
        where = f"{name}: {service}"
        memory = _bytes(_default(spec["mem_limit"]))
        assert 32 * 1024**2 <= memory <= 256 * 1024**3, where
        # memory + swap equal to memory: an over-limit container is killed, it does not swap the host
        assert _default(spec["memswap_limit"]) == _default(spec["mem_limit"]), where
        assert 0.1 <= float(_default(spec["cpus"])) <= 64, where
        assert 16 <= int(_default(spec["pids_limit"])) <= 8192, where


@pytest.mark.parametrize("name", sorted(FILES))
def test_a_variable_driven_limit_is_the_same_variable_for_memory_and_swap(name):
    for service, spec in _load(name)["services"].items():
        if str(spec["mem_limit"]).startswith("${"):
            assert spec["memswap_limit"] == spec["mem_limit"], f"{name}: {service}"


def test_the_model_worker_gets_more_headroom_than_the_services_that_run_no_model():
    services = _load("docker-compose.processing.yml")["services"]
    memory = {n: _bytes(_default(s["mem_limit"])) for n, s in services.items()}
    pids = {n: int(_default(s["pids_limit"])) for n, s in services.items()}
    assert memory["processing-worker"] > memory["processing-api"] > memory["processing-retry-worker"]
    assert pids["processing-worker"] > pids["processing-api"] > pids["processing-retry-worker"]


def test_the_bundled_databases_get_a_shared_memory_segment_larger_than_dockers_default():
    services = _load("docker-compose.clinical.yml")["services"]
    for name in ("clinical-db", "clinical-test-db"):
        assert _bytes(services[name]["shm_size"]) >= 128 * 1024**2, name


def test_the_limits_are_documented_as_unmeasured_starting_points_in_each_file():
    for name, path in FILES.items():
        text = path.read_text(encoding="utf-8")
        assert "OPS-N05" in text and "UNMEASURED" in text.upper(), name


# ── OPS-N13 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────


def _guard_code():
    compose = _load("docker-compose.clinical.yml")
    guard = compose["services"]["clinical-test-guard"]
    assert guard["entrypoint"] == ["python", "-c"] and len(guard["command"]) == 1
    return guard["command"][0]


def _run_guard(tmp_path):
    code = _guard_code().replace('root = "/repo"', f"root = {str(tmp_path)!r}")
    assert str(tmp_path) in code
    return subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)


def test_the_runner_waits_for_the_guard_and_both_see_the_same_checkout_read_only():
    services = _load("docker-compose.clinical.yml")["services"]
    runner, guard = services["clinical-test"], services["clinical-test-guard"]
    assert runner["depends_on"]["clinical-test-guard"] == {"condition": "service_completed_successfully"}
    assert guard["profiles"] == runner["profiles"] == ["test"]
    assert guard["volumes"] == runner["volumes"]  # the same bind of the same checkout, read-only
    assert guard["volumes"][0]["read_only"] is True and guard["volumes"][0]["target"] == "/repo"
    assert guard["network_mode"] == "none" and guard["restart"] == "no"
    assert guard["read_only"] is True and guard["cap_drop"] == ["ALL"]


def test_the_guard_passes_a_checkout_with_no_secret_in_it(tmp_path):
    (tmp_path / "clinical").mkdir()
    (tmp_path / "clinical" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "clinical_dsn_notes.md").write_text("not a secret file\n", encoding="utf-8")
    result = _run_guard(tmp_path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "relative",
    [
        "secrets/clinical_web_dsn",
        "secrets/postgres_password",
        "secrets/clinical_worker_password",
        "secrets/clinical_totp_secret_keys",  # (the retired single-key file name is still a secret the guard refuses)
        "secrets/clinical_totp_key_share_a",  # D-09: the two custodian-held key shares
        "secrets/clinical_totp_key_share_b",
        "deploy/prod-secrets/clinical_auth_dsn",
        "clinical_dsn",
    ],
)
def test_the_guard_refuses_a_checkout_that_contains_a_secret_file_and_prints_only_its_path(tmp_path, relative):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("postgresql://clinical_web:THE-SECRET-CONTENT@db/clinical\n", encoding="utf-8")
    result = _run_guard(tmp_path)
    assert result.returncode == 1
    assert str(path) in result.stderr
    assert "THE-SECRET-CONTENT" not in result.stdout + result.stderr  # a path, never a content


def test_the_guard_does_not_walk_into_git_and_stops_at_depth_three(tmp_path):
    (tmp_path / ".git" / "objects").mkdir(parents=True)
    (tmp_path / ".git" / "postgres_password").write_text("x", encoding="utf-8")
    deep = tmp_path / "a" / "b" / "c" / "d"
    deep.mkdir(parents=True)
    (deep / "postgres_password").write_text("x", encoding="utf-8")
    assert _run_guard(tmp_path).returncode == 0


def test_the_deployment_document_says_what_the_guard_refuses_and_how_to_fix_it():
    text = (REPO / "docs" / "CLINICAL_DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "clinical-test-guard" in text and "CLINICAL_SECRETS_DIR" in text


# ── OPS-N14 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────


LEGACY = REPO / "clinical" / "Dockerfile"


def _instructions(path):
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    text = re.sub(r"\\\n", " ", text)
    return [line.strip() for line in text.split("\n") if line.strip() and not line.strip().startswith("#")]


def test_the_legacy_dockerfile_declares_itself_superseded_at_the_top():
    head = "\n".join(LEGACY.read_text(encoding="utf-8").splitlines()[:6])
    assert "SUPERSEDED" in head.upper() and "DO NOT DEPLOY" in head.upper()
    assert "Dockerfile.slim" in LEGACY.read_text(encoding="utf-8")


def test_the_acknowledgement_defaults_to_refusal_and_is_the_first_thing_after_from():
    lines = _instructions(LEGACY)
    from_index = next(i for i, line in enumerate(lines) if line.upper().startswith("FROM "))
    assert lines[from_index + 1] == "ARG I_UNDERSTAND_THIS_IS_SUPERSEDED=0"
    assert lines[from_index + 2].upper().startswith("RUN ")
    # nothing that does work (COPY / pip) precedes the guard
    assert not any(line.upper().startswith(("COPY ", "ADD ")) for line in lines[: from_index + 3])


def _guard_command():
    lines = _instructions(LEGACY)
    run = next(line for line in lines if line.startswith("RUN ") and "I_UNDERSTAND_THIS_IS_SUPERSEDED" in line)
    return run[len("RUN ") :]


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX sh")
@pytest.mark.parametrize("value, exit_code", [("0", 1), ("", 1), ("yes", 1), ("true", 1), ("1", 0)])
def test_the_guard_command_refuses_unless_exactly_one_is_passed(value, exit_code):
    result = subprocess.run(
        ["sh", "-c", _guard_command()],
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "I_UNDERSTAND_THIS_IS_SUPERSEDED": value},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == exit_code, result.stderr
    if exit_code:
        assert "SUPERSEDED" in result.stderr and "Dockerfile.slim" in result.stderr


def test_the_legacy_image_is_still_the_file_the_older_pins_describe():
    """test_w139 (no TLS arguments) and test_w170 (still the pipeline-based image) read this file; the guard changes neither."""
    text = LEGACY.read_text(encoding="utf-8")
    assert "FROM ${BASE_IMAGE}" in text and "clinical.app:app" in text and "uvicorn" in text
    for tls in ("--ssl-certfile", "--ssl-keyfile", "--ssl-ca-certs"):
        assert tls not in text


def test_no_compose_file_builds_the_legacy_dockerfile():
    for name in FILES:
        text = FILES[name].read_text(encoding="utf-8")
        assert not re.search(r"dockerfile:\s*clinical/Dockerfile\s*$", text, re.M), name
