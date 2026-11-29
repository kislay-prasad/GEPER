"""scripts/deployment_package_manifest.py: the integrity manifest is deterministic and its verify mode catches tampering.

This is an integrity check of a working tree, not a signed release (see the script's docstring). The tests build a small
fake package in a temporary directory; the real tree is only read.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "deployment_package_manifest.py"
_spec = importlib.util.spec_from_file_location("deployment_package_manifest", SCRIPT)
assert _spec is not None and _spec.loader is not None
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


@pytest.fixture
def package(tmp_path: Path) -> Path:
    (tmp_path / "clinical" / "migrations").mkdir(parents=True)
    (tmp_path / "clinical" / "migrations_rollback").mkdir()
    (tmp_path / "clinical" / "tests").mkdir()
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / "clinical" / "migrations" / "0001_a.sql").write_text("select 1;\n")
    (tmp_path / "clinical" / "migrations_rollback" / "0001_a.rollback.sql").write_text("select 2;\n")
    (tmp_path / "clinical" / "schema.sql").write_text("-- schema\n")
    (tmp_path / "clinical" / "app.py").write_text("x = 1\n")
    (tmp_path / "clinical" / "tests" / "test_app.py").write_text("# tests are not part of the package\n")
    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("name: ci\n")
    return tmp_path


def test_manifest_is_deterministic_and_excludes_tests(package: Path) -> None:
    first = m.build_manifest(package)
    assert first == m.build_manifest(package)
    assert "clinical/migrations/0001_a.sql" in first
    assert "clinical/migrations_rollback/0001_a.rollback.sql" in first
    assert ".github/workflows/ci.yml" in first
    assert "clinical/tests/test_app.py" not in first


def test_untouched_tree_verifies(package: Path) -> None:
    assert m.verify(package, m.build_manifest(package)) == ([], [], [])


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda p: (p / "clinical" / "migrations" / "0001_a.sql").write_text("select 1; \n"), "changed"),
        (lambda p: (p / "Dockerfile").write_text("FROM scratch\nUSER 0\n"), "changed"),
        (lambda p: (p / "clinical" / "migrations_rollback" / "0001_a.rollback.sql").unlink(), "missing"),
        (lambda p: (p / "clinical" / "migrations" / "0002_new.sql").write_text("drop table x;\n"), "unlisted"),
    ],
)
def test_any_tamper_is_reported(package: Path, mutate, expected: str) -> None:
    manifest = m.build_manifest(package)
    mutate(package)
    changed, missing, unlisted = m.verify(package, manifest)
    assert {"changed": changed, "missing": missing, "unlisted": unlisted}[expected], (changed, missing, unlisted)


def test_cli_exit_codes(package: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    out = tmp_path_factory.mktemp("out") / "manifest.txt"
    assert m.main(["generate", "--root", str(package), "--out", str(out)]) == 0
    assert m.main(["verify", "--root", str(package), "--manifest", str(out)]) == 0
    (package / "Dockerfile").write_text("FROM other\n")
    assert m.main(["verify", "--root", str(package), "--manifest", str(out)]) == 1
    out.write_text("not a manifest\n")
    assert m.main(["verify", "--root", str(package), "--manifest", str(out)]) == 2
