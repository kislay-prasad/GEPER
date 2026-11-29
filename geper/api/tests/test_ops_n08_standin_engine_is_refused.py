"""OPS-N08: the test stand-in engine cannot be the production engine by accident."""

from pathlib import Path

import pytest

from api import service_health
from api.tests import standin_engine

STANDIN = str(Path(standin_engine.__file__))


def _codes(monkeypatch, engine, allow=None):
    monkeypatch.setenv("BIJ_AI_CLI_PATH", engine)
    if allow is None:
        monkeypatch.delenv("GEPER_ALLOW_STANDIN_ENGINE", raising=False)
    else:
        monkeypatch.setenv("GEPER_ALLOW_STANDIN_ENGINE", allow)
    return [code for code, _ in service_health._check_engine_and_output()]


def test_the_standin_engine_is_refused_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("GEPER_SUBMISSION_OUTPUT_ROOT", str(tmp_path))
    assert "standin_engine_refused" in _codes(monkeypatch, STANDIN)


@pytest.mark.parametrize("flag", ["1", "true", "YES"])
def test_the_explicit_smoke_test_flag_allows_it(monkeypatch, tmp_path, flag):
    monkeypatch.setenv("GEPER_SUBMISSION_OUTPUT_ROOT", str(tmp_path))
    assert "standin_engine_refused" not in _codes(monkeypatch, STANDIN, allow=flag)


@pytest.mark.parametrize("flag", ["0", "", "nope"])
def test_other_flag_values_do_not_allow_it(monkeypatch, tmp_path, flag):
    monkeypatch.setenv("GEPER_SUBMISSION_OUTPUT_ROOT", str(tmp_path))
    assert "standin_engine_refused" in _codes(monkeypatch, STANDIN, allow=flag)


def test_an_ordinary_engine_path_is_not_affected(monkeypatch, tmp_path):
    engine = tmp_path / "main.py"
    engine.write_text("print('x')\n")
    monkeypatch.setenv("GEPER_SUBMISSION_OUTPUT_ROOT", str(tmp_path / "out"))
    assert "standin_engine_refused" not in _codes(monkeypatch, str(engine))
