"""
geper/api/tests/test_vf16_processing_container_hardening.py
───────────────────────────────────────────────────────────
VF-16 / B9 part 4 (founder-approved Option A): the processing containers run as an UNPRIVILEGED user, on a READ-ONLY root filesystem, with
NO capability, no privilege gain, and a writable surface made only of EXPLICIT mounts.

THESE ARE THE FILE-LEVEL GUARDS. They fail the day someone adds `privileged: true`, a `cap_add`, a host namespace, a writable mount that is not
on the list below, or drops `read_only`. What they cannot show is that the containers actually start and work in that configuration: that
was proved by running the real image (docs/review/VF16_NONROOT_PROCESSING_VERIFICATION.md, `docker inspect`, write attempts, a synthetic job
through the real worker with the stand-in engine).

Earlier text pinned here: OPS-N01's "non-root half" was recorded as NOT DONE (the containers were root with `cap_drop: ALL`); the founder's
VF-16 decision replaced that, and `test_the_containers_no_longer_run_as_root` is the row that used to be "documented as open".
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
COMPOSE = REPO / "docker-compose.processing.yml"
DOCKERFILE = REPO / "Dockerfile"
SERVICES = ("processing-api", "processing-worker", "processing-retry-worker")

# THE WHOLE WRITABLE SURFACE, per service: the named volumes that are mounted read-write, and the tmpfs paths that are writable.
WRITABLE_VOLUMES = {
    "processing-api": {"/data/state", "/data/logs"},
    "processing-worker": {"/data/state", "/data/output", "/app/geper/model_cache", "/data/hf_cache", "/data/logs"},
    "processing-retry-worker": {"/data/state", "/data/logs"},
}
WRITABLE_TMPFS = {"/tmp"}


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def merged(compose):
    """The services as Compose merges them (the file uses the `<<` anchor, which PyYAML merges the same way)."""
    return compose["services"]


def _volume_specs(service):
    out = []
    for entry in service.get("volumes", []):
        # the host-directory variable carries a `:?message` of its own, so split from the RIGHT
        mode = "ro" if entry.endswith(":ro") else "rw"
        body = entry[: -len(":ro")] if mode == "ro" else entry
        source, target = body.rsplit(":", 1)
        out.append((source, target, mode))
    return out


def _tmpfs_targets(service):
    return {entry.split(":", 1)[0] for entry in service.get("tmpfs", [])}


def test_the_containers_no_longer_run_as_root(merged):
    for name in SERVICES:
        user = merged[name]["user"]
        assert user == "${GEPER_UID:-10002}:${GEPER_GID:-10002}", (name, user)
        default_uid = re.search(r":-(\d+)\}", user).group(1)
        assert int(default_uid) >= 1000, "the default container user must be an unprivileged id"


def test_the_root_filesystem_is_read_only_and_no_capability_is_added_or_kept(merged):
    for name in SERVICES:
        service = merged[name]
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert "cap_add" not in service, f"{name}: a capability was re-added; each one needs a documented, proven reason"
        assert service["security_opt"] == ["no-new-privileges:true"], name


def test_nothing_gives_a_container_host_level_power(compose):
    text = COMPOSE.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    for forbidden in ("privileged", "cap_add", "pid: host", "pid: \"host\"", "network_mode: host", "ipc: host", "userns_mode", "devices:", "docker.sock", "/var/run", "sysctls", "/proc", "/sys"):
        assert forbidden not in code, forbidden
    for name, service in compose["services"].items():
        for key in ("privileged", "cap_add", "pid", "ipc", "network_mode", "devices", "userns_mode", "group_add", "sysctls"):
            assert key not in service, f"{name}: {key}"


def test_the_writable_surface_is_exactly_the_listed_mounts(merged):
    for name in SERVICES:
        service = merged[name]
        writable = {target for _, target, mode in _volume_specs(service) if mode != "ro"}
        assert writable == WRITABLE_VOLUMES[name], (name, sorted(writable ^ WRITABLE_VOLUMES[name]))
        # every writable mount is a NAMED volume (never a bind of a host directory)
        for source, target, mode in _volume_specs(service):
            if mode != "ro":
                assert not source.startswith(("/", ".", "$", "~")), f"{name}: {target} is a host bind, not a named volume"
        # the VCF root is read-only everywhere
        vcf = [(s, t, m) for s, t, m in _volume_specs(service) if t == "/data/vcf"]
        assert len(vcf) == 1 and vcf[0][2] == "ro", name
        # /tmp is a tmpfs with an explicit size; the other tmpfs entries only mask image VOLUME paths and are not writable (mode 0555)
        assert "/tmp" in _tmpfs_targets(service), name
        for entry in service["tmpfs"]:
            target = entry.split(":", 1)[0]
            if target == "/tmp":
                assert "size=" in entry and "mode=1777" in entry, entry
            else:
                assert "mode=0555" in entry and "size=1m" in entry, f"{name}: {entry} would be a writable path"


def test_every_volume_the_image_declares_is_mounted_explicitly_or_masked(merged):
    """An image VOLUME with no mount becomes an anonymous, WRITABLE volume at run time: an unlisted writable path."""
    declared = set(re.findall(r'^VOLUME \["([^"]+)"\]', DOCKERFILE.read_text(encoding="utf-8"), re.M))
    assert declared, "the Dockerfile declares no VOLUME any more: revisit this guard"
    for name in SERVICES:
        service = merged[name]
        covered = {target for _, target, _ in _volume_specs(service)} | _tmpfs_targets(service)
        assert declared <= covered, (name, sorted(declared - covered))


def test_the_dsn_is_still_a_file_secret_readable_by_the_container_user_by_ownership(compose, merged):
    for name in ("processing-worker", "processing-retry-worker"):
        assert merged[name]["secrets"] == ["clinical_worker_dsn"], name
    assert "secrets" not in merged["processing-api"]
    # Compose ignores uid/gid/mode of a file secret, so the mechanism is OWNERSHIP of the host file: it must be documented where the operator looks
    deployment = (REPO / "docs" / "PROCESSING_DEPLOYMENT.md").read_text(encoding="utf-8")
    for needle in ("Container user, filesystem and mounts", "GEPER_UID", "clinical_worker_dsn", "chown"):
        assert needle in deployment, needle


def test_the_environment_points_every_default_write_location_at_a_mount_or_the_tmpfs(merged):
    for name in SERVICES:
        env = merged[name]["environment"]
        assert env["PYTHONDONTWRITEBYTECODE"] == "1", name
        assert env["HOME"] == "/tmp", name
        log_dir = env["GEPER_LOG_DIR"]
        assert log_dir.startswith("/data/logs/"), (name, log_dir)
    assert len({merged[n]["environment"]["GEPER_LOG_DIR"] for n in SERVICES}) == 3  # one directory each: no shared rotating file
    assert merged["processing-worker"]["environment"]["HF_HOME"] == "/data/hf_cache"


def test_the_dockerfile_creates_the_user_with_the_ids_compose_defaults_to_and_chowns_only_the_mount_points():
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(r"^ARG GEPER_UID=10002$", text, re.M) and re.search(r"^ARG GEPER_GID=10002$", text, re.M)
    block = text[text.index("RUN groupadd --system --gid"):]
    block = block[: block.index("\n\n")]
    assert "useradd --system" in block and "/usr/sbin/nologin" in block
    chown = re.search(r'chown "\$\{GEPER_UID\}:\$\{GEPER_GID\}" ([^\\\n]+)', block).group(1).split()
    assert set(chown) == {"/data/state", "/data/output", "/data/hf_cache", "/data/logs", "/app/geper/model_cache", "/app/geper/geper_output"}
    # the application tree, the virtualenv and the tools are never handed to the user
    assert not re.search(r"chown[^\n]*(/app\b(?!/geper/(model_cache|geper_output))|/opt|/usr)", block)
    assert "chmod -R" not in block and "777" not in block and "666" not in block


def test_the_env_example_documents_the_user_override():
    text = (REPO / ".env.processing.example").read_text(encoding="utf-8")
    assert "GEPER_UID" in text and "GEPER_GID" in text


def test_the_logger_degrades_to_console_when_the_log_directory_cannot_be_created(tmp_path):
    """The read-only root made `os.makedirs` of the default log directory crash the import (found by the real container run)."""
    unwritable = tmp_path / "file-not-a-dir"
    unwritable.write_text("x", encoding="utf-8")
    code = (
        "import sys; sys.path.insert(0, %r); from utils.logger import get_logger; get_logger('geper.x').info('still logging'); print('IMPORT_OK')"
        % str(REPO / "geper")
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        env={"PATH": "/usr/bin:/bin", "GEPER_LOG_DIR": str(unwritable / "logs")},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr[-500:]
    assert "IMPORT_OK" in done.stdout and "still logging" in done.stdout


def test_a_permission_error_on_the_secret_names_the_uid_and_never_the_content(tmp_path):
    """Runs as an unprivileged uid even when the suite runs as root (CI does): a skip here would fail the job (GEPER_REQUIRE_DEPS=1)."""
    import os

    secret = tmp_path / "dsn"
    secret.write_text("postgresql://clinical_worker:SECRET-PW@db/x", encoding="utf-8")
    secret.chmod(0o600)
    code = (
        "import json, os, sys; sys.path.insert(0, %r)\n"
        "from api import service_health\n"
        "env = {'CLINICAL_WORKER_DSN_FILE': %r}\n"
        "print(json.dumps({'uid': os.getuid(), 'problems': service_health.load_secret_files(env)}))\n"
    ) % (str(REPO / "geper"), str(secret))
    kwargs = {}
    if os.geteuid() == 0:
        # an unprivileged user that does not own the 0600 file (what uid 10002 is to a root-owned or 10001-owned secret)
        kwargs = {"user": 10002, "group": 10002, "extra_groups": []}
        for parent in (tmp_path, *tmp_path.parents):
            if parent == Path("/"):
                break
            parent.chmod(parent.stat().st_mode | 0o755)  # let the unprivileged user reach the file: the refusal must be the FILE's mode
    interpreters = [sys.executable, "/usr/bin/python3", "/usr/local/bin/python3"]
    done = None
    for interpreter in interpreters:
        if not Path(interpreter).exists():
            continue
        try:
            done = subprocess.run(
                [interpreter, "-I", "-c", code],
                capture_output=True,
                text=True,
                timeout=60,
                env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
                **kwargs,
            )
            break
        except PermissionError:
            continue  # this interpreter lives in a directory the unprivileged user cannot enter (a developer's private venv): try the next
    assert done is not None, "no interpreter reachable by the unprivileged user"
    assert done.returncode == 0, done.stderr[-500:]
    import json

    reported = json.loads(done.stdout)
    ((problem_code, message),) = reported["problems"]
    assert problem_code == "secret_file_unreadable"
    assert f"uid {reported['uid']}" in message and "SECRET-PW" not in message and "chown" in message
    if os.geteuid() == 0:
        assert reported["uid"] == 10002
