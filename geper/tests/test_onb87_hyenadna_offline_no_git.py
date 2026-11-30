"""ONB-87: with HF_HUB_OFFLINE=1 (or TRANSFORMERS_OFFLINE=1) the HyenaDNA loader must never start git or open a connection.

The REAL loader functions run (`install_hyenadna_colab`, `_load_hyenadna_checkpoint`, `HyenaDNA` path helpers); `git` is a PLANTED executable
that records every invocation in a marker file, so a call made through `subprocess` is detected whatever the code does; sockets are guarded as well.
Nothing is downloaded. Real-model inference is NOT exercised here (no weights): this proves the network/git behaviour only.
"""

import os
import socket
import stat
import subprocess
import sys
import types

import pytest

from models import hyenadna
from utils.exceptions import ModelLoadError

MODEL = "hyenadna-medium-450k-seqlen"


@pytest.fixture
def planted_git(tmp_path, monkeypatch):
    """A `git` that records its arguments and fails; first on PATH. Also forbids any socket connection."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    marker = tmp_path / "git_was_called"
    script = bindir / "git"
    script.write_text(f'#!/bin/sh\necho "$@" >> "{marker}"\nexit 1\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")

    def _no_connect(self, *args, **kwargs):  # pragma: no cover - only runs if the code misbehaves
        raise AssertionError(f"a network connection was attempted: {args}")

    monkeypatch.setattr(socket.socket, "connect", _no_connect)
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.delenv(name, raising=False)
    # `_load_hyenadna_checkpoint` imports the vendored SOURCE module first; the git-ignored vendored checkout is absent in CI, so a placeholder
    # module stands in for THAT import only. Everything after it (the offline decision, the git subprocess, the file checks) is the real code.
    placeholder = types.ModuleType("standalone_hyenadna")
    placeholder.HyenaDNAModel = object
    monkeypatch.setitem(sys.modules, "standalone_hyenadna", placeholder)
    return marker


class TestOfflineModeNeverStartsGitOrTheNetwork:
    @pytest.mark.parametrize("name", ["HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"])
    @pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on"])
    def test_an_absent_checkpoint_fails_clearly_without_git(self, planted_git, tmp_path, monkeypatch, name, value):
        monkeypatch.setenv(name, value)
        with pytest.raises(ModelLoadError) as err:
            hyenadna._load_hyenadna_checkpoint(str(tmp_path / "ckpt"), MODEL, "cpu")
        message = str(err.value)
        assert "offline" in message.lower() and "Pre-seed" in message and MODEL in message
        assert not planted_git.exists(), "git was started in offline mode"
        assert not (tmp_path / "ckpt").exists(), "offline mode must not even create the download directory"

    def test_an_absent_source_checkout_is_not_cloned(self, planted_git, tmp_path, monkeypatch):
        monkeypatch.setenv("HF_HUB_OFFLINE", "1")
        monkeypatch.setattr(hyenadna, "_VENDORED_REPO_DIR", str(tmp_path / "hyena-dna"))
        monkeypatch.setattr(hyenadna, "is_hyenadna_installed", lambda: False)
        assert hyenadna.install_hyenadna_colab(str(tmp_path / "ckpt")) is False
        assert not planted_git.exists(), "git was started in offline mode"
        assert not (tmp_path / "hyena-dna").exists()

    def test_ensure_available_in_offline_mode_reports_unavailable_without_git(self, planted_git, tmp_path, monkeypatch):
        monkeypatch.setenv("HF_HUB_OFFLINE", "1")
        monkeypatch.setattr(hyenadna, "_VENDORED_REPO_DIR", str(tmp_path / "hyena-dna"))
        monkeypatch.setattr(hyenadna, "is_hyenadna_installed", lambda: False)
        monkeypatch.setattr(hyenadna, "_AUTO_INSTALL_RESULT", None)
        assert hyenadna.ensure_hyenadna_available(str(tmp_path / "ckpt")) is False
        assert not planted_git.exists()

    def test_a_preseeded_directory_is_used_not_downloaded(self, planted_git, tmp_path, monkeypatch):
        """Pre-seeded but incomplete: the loader goes on to its own file checks (clear error), still without git."""
        monkeypatch.setenv("HF_HUB_OFFLINE", "1")
        (tmp_path / "ckpt" / MODEL).mkdir(parents=True)
        with pytest.raises(ModelLoadError) as err:
            hyenadna._load_hyenadna_checkpoint(str(tmp_path / "ckpt"), MODEL, "cpu")
        assert "config.json" in str(err.value) and "offline" not in str(err.value).lower()
        assert not planted_git.exists()


class TestTheSwitchOnlyGovernsOfflineAndOnlineBehaviourIsUnchanged:
    @pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "2"])
    def test_non_true_values_do_not_mean_offline(self, planted_git, tmp_path, monkeypatch, value):
        monkeypatch.setenv("HF_HUB_OFFLINE", value)
        assert hyenadna._offline_requested() is False

    def test_without_the_switch_the_pinned_download_is_still_attempted(self, planted_git, tmp_path):
        """Online behaviour preserved: git IS started (the planted git fails, which becomes the documented ModelLoadError)."""
        with pytest.raises(ModelLoadError) as err:
            hyenadna._load_hyenadna_checkpoint(str(tmp_path / "ckpt"), MODEL, "cpu")
        assert "git-lfs clone" in str(err.value) or "Failed to download" in str(err.value)
        assert planted_git.exists(), "online mode must still attempt the pinned download"

    def test_without_the_switch_the_source_clone_is_still_attempted(self, planted_git, tmp_path, monkeypatch):
        monkeypatch.setattr(hyenadna, "_VENDORED_REPO_DIR", str(tmp_path / "hyena-dna"))
        monkeypatch.setattr(hyenadna, "is_hyenadna_installed", lambda: False)
        assert hyenadna.install_hyenadna_colab(str(tmp_path / "ckpt")) is False  # the planted git fails: CalledProcessError is handled
        assert planted_git.exists()
        assert "clone" in planted_git.read_text()


def test_the_planted_git_really_records_calls(tmp_path, planted_git):
    """Control: the detector is not vacuous."""
    subprocess.run(["git", "status"], check=False)
    assert planted_git.exists() and "status" in planted_git.read_text()
