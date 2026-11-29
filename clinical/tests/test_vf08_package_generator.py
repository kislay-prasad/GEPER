"""
clinical/tests/test_vf08_package_generator.py
─────────────────────────────────────────────
B4 / VF-08: the staged migration package generator (scripts/build_staged_migration_package.py). It never opens a database; these rows prove the
package it writes is exactly the working tree's migrations, that a tampered or stale package FAILS verification, and that the document block it
refreshes carries the digests. The package must be regenerated after the last edit of any migration (docs/review/B4_STAGED_MIGRATION_PACKAGE.md).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_staged_migration_package.py"


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("build_staged_migration_package", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def test_the_package_holds_exactly_the_trees_migrations_and_rollbacks_with_their_digests(gen, tmp_path):
    out = tmp_path / "pkg"
    assert gen.main(["--out", str(out)]) == 0
    manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
    assert [s["version"] for s in manifest["stages"]] == list(range(14, 25))  # 0024 added by the onboarding workstream (the default range moved with it)
    for stage in manifest["stages"]:
        source = ROOT / "clinical" / stage["file"]
        assert (out / stage["file"]).read_bytes() == source.read_bytes()
        assert stage["sha256_file"] == _sha(source)
        assert stage["rollback_sha256"] == _sha(ROOT / "clinical" / stage["rollback_file"])
        assert len(stage["runner_checksum"]) == 64 and stage["post_conditions"] >= 1
    assert manifest["runner"]["sha256"] == _sha(ROOT / "clinical" / "migrate.py")
    assert gen.main(["--verify", str(out)]) == 0


def test_the_sha256sums_file_is_in_sha256sum_format_and_covers_every_file(gen, tmp_path):
    out = tmp_path / "pkg"
    gen.main(["--out", str(out)])
    lines = (out / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    named = {line.split("  ", 1)[1] for line in lines}
    on_disk = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file() and p.name != "SHA256SUMS"}
    assert named == on_disk
    for line in lines:
        digest, name = line.split("  ", 1)
        assert _sha(out / name) == digest


def test_a_tampered_file_fails_verification(gen, tmp_path, capsys):
    out = tmp_path / "pkg"
    gen.main(["--out", str(out)])
    victim = next((out / "migrations").glob("0017_*.sql"))
    victim.write_text(victim.read_text(encoding="utf-8") + "\n-- edited after packaging\n", encoding="utf-8")
    assert gen.main(["--verify", str(out)]) == 1
    assert "does not match SHA256SUMS" in capsys.readouterr().out


def test_a_package_older_than_the_tree_fails_verification(gen, tmp_path, capsys):
    """Simulates 'a migration was edited after the package was built' by editing the RECORDED digest inside a self-consistent package."""
    out = tmp_path / "pkg"
    gen.main(["--out", str(out)])
    manifest = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
    manifest["stages"][-1]["sha256_file"] = "0" * 64
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sums = [
        f"{_sha(p)}  {p.relative_to(out).as_posix()}"
        for p in sorted(out.rglob("*"))
        if p.is_file() and p.name != "SHA256SUMS"
    ]
    (out / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    assert gen.main(["--verify", str(out)]) == 1
    assert "the migration changed after this package was built" in capsys.readouterr().out


def test_it_refuses_a_non_empty_directory_without_force_and_never_needs_a_database(gen, tmp_path):
    out = tmp_path / "pkg"
    gen.main(["--out", str(out)])
    with pytest.raises(SystemExit):
        gen.main(["--out", str(out)])
    assert gen.main(["--out", str(out), "--force"]) == 0
    text = SCRIPT.read_text(encoding="utf-8")
    assert "psycopg" not in text and "connect(" not in text


def test_update_doc_rewrites_only_the_generated_block(gen, tmp_path):
    doc = tmp_path / "doc.md"
    doc.write_text("before\n" + gen.DOC_BEGIN + "\nSTALE-BLOCK-CONTENT\n" + gen.DOC_END + "\nafter\n", encoding="utf-8")
    gen.main(["--update-doc", str(doc)])
    text = doc.read_text(encoding="utf-8")
    assert text.startswith("before\n") and text.endswith("after\n") and "STALE-BLOCK-CONTENT" not in text
    for stage in gen.stages(14, 24):
        assert stage["sha256_file"] in text and stage["runner_checksum"] in text
    assert _sha(ROOT / "clinical" / "migrate.py") in text


def test_the_b4_document_has_the_generated_block_and_the_regeneration_warning():
    text = (ROOT / "docs" / "review" / "B4_STAGED_MIGRATION_PACKAGE.md").read_text(encoding="utf-8")
    assert gen_markers_present(text)
    assert "REGENERATED AFTER THE LAST EDIT" in text and "DBA approval has NOT been obtained" in text


def gen_markers_present(text):
    return "<!-- BEGIN GENERATED PACKAGE TABLE -->" in text and "<!-- END GENERATED PACKAGE TABLE -->" in text
