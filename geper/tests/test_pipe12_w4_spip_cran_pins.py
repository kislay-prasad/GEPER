"""PIPE-12 closure (W4): SPiP's R packages are installed from pinned CRAN tarballs, only when runtime installs are allowed, digest first.

Before: `install.packages(c("foreach","doParallel","randomForest"), repos="https://cloud.r-project.org")` installed whatever CRAN served that day,
with no version, no hash and no `GEPER_AUTO_INSTALL` gate. Now each package (and its pinned dependencies) comes from `cran:<name>_<version>.tar.gz`
in the manifest, its SHA-256 is verified BEFORE `R CMD INSTALL` is run on it, and nothing is installed unless `GEPER_AUTO_INSTALL` allows it.
R is absent in this environment, so `R`, `Rscript` and `requests` are replaced by fakes; the pins, the ordering and the refusals are the real code.
"""

import hashlib
import types


from pipeline.models import checkpoint_integrity as integrity
from pipeline.models.spip import loader


def _payload(name, version):
    return f"pretend CRAN source of {name} {version}".encode() * 10


def _manifest():
    artifacts = {}
    for name, version in loader.CRAN_PACKAGE_PINS:
        data = _payload(name, version)
        artifacts[loader.cran_artifact_id(name, version)] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
        }
    return {"schema_version": 1, "artifacts": artifacts, "bundles": {}, "not_yet_pinned": {}}


class _Response:
    def __init__(self, data, status=200):
        self._data, self.status = data, status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status != 200:
            import requests

            raise requests.HTTPError(f"{self.status}")

    def iter_content(self, chunk_size=1):
        yield self._data


class _World:
    """Fake R + CRAN. `installed` is what R has; `commands` every subprocess the loader ran; `urls` every URL fetched."""

    def __init__(self, monkeypatch, tmp_path, *, installed=(), served=None, auto_install="1", current_404=False):
        import requests

        self.installed = set(installed)
        self.commands, self.urls = [], []
        self.served = served or {}
        monkeypatch.setenv("GEPER_AUTO_INSTALL", auto_install)
        monkeypatch.setattr(integrity, "load_default_manifest", _manifest)
        monkeypatch.setattr(loader, "is_r_package_installed", lambda rscript, package: package in self.installed)
        monkeypatch.setattr(
            loader, "_run_r_expr", lambda *a, **k: types.SimpleNamespace(stdout=str(tmp_path / "Rlib"), returncode=0)
        )
        monkeypatch.setattr(loader, "_find_r_binary", lambda rscript: "/fake/R")

        def fake_get(url, *a, **k):
            self.urls.append(url)
            name_version = url.rsplit("/", 1)[1][: -len(".tar.gz")]
            name, version = name_version.split("_", 1)
            if current_404 and "/Archive/" not in url:
                return _Response(b"", status=404)
            return _Response(self.served.get(name, _payload(name, version)))

        monkeypatch.setattr(requests, "get", fake_get)

        def fake_run(cmd, **kwargs):
            self.commands.append(list(cmd))
            if cmd[1:3] == ["CMD", "INSTALL"]:
                package = cmd[-1].rsplit("/", 1)[1].split("_", 1)[0]
                self.installed.add(package)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(loader.subprocess, "run", fake_run)


def test_every_pinned_version_has_a_manifest_entry_with_a_sha256_and_an_exact_cran_identifier():
    manifest = integrity.load_default_manifest()
    for name, version in loader.CRAN_PACKAGE_PINS:
        entry = integrity.require_pinned(loader.cran_artifact_id(name, version))
        reference = entry["provenance"]["pinned_reference"]
        assert reference["identifier_kind"] == "cran_source_tarball" and reference["identifier"] == f"{name}_{version}"
        assert entry["source_url"].endswith(f"/{name}_{version}.tar.gz")
        assert entry["md5"] and entry["provenance"]["upstream_crosscheck"]["algorithm"] == "md5"
        # four of the five are also served byte-identically by the Debian archive (a different distributor): independently cross-checked;
        # `codetools` is a package that ships inside R itself and has no Debian counterpart of its own: same-origin only.
        expected_class = "same_origin_checksum" if name == "codetools" else "independently_cross_checked"
        assert reference["evidence_class"] == expected_class, name
        if name != "codetools":
            assert entry["provenance"]["second_host_crosscheck"]["value"] == entry["sha256"]
            assert "deb.debian.org" in entry["provenance"]["second_host_crosscheck"]["source"]
    assert {a for a in manifest["artifacts"] if a.startswith("cran:")} == {
        loader.cran_artifact_id(n, v) for n, v in loader.CRAN_PACKAGE_PINS
    }


def test_independently_stated_versions_and_digests():
    expected = {
        "iterators_1.0.14": "cef3075a0930e1408c764e4da56bbadd4f7d14315809df8f38dd51f80ccc677b",
        "codetools_0.2-20": "3be6f375ec178723ddfd559d1e8e85bfeee04a5fbaf9f53f2f844e1669fea863",
        "foreach_1.5.2": "56338d8753f9f68f262cf532fd8a6d0fe25a71a2ff0107f3ce378feb926bafe4",
        "doParallel_1.0.17": "b96a25ad105a654d70c7b4ca27290dc9967bc47f4668b2763927a886b178abd7",
        "randomForest_4.7-1.2": "aad33227b648bad50412849d7e0fed00fd07f1d1d4a14fa015b4b9f939b04a11",
    }
    assert {f"{n}_{v}" for n, v in loader.CRAN_PACKAGE_PINS} == set(expected)
    for ident, digest in expected.items():
        assert integrity.require_pinned(f"cran:{ident}.tar.gz")["sha256"] == digest


def test_nothing_is_installed_unless_runtime_installs_are_allowed(monkeypatch, tmp_path):
    world = _World(monkeypatch, tmp_path, auto_install="0")
    assert loader.ensure_r_packages("/fake/Rscript") is False
    assert world.urls == [] and world.commands == []


def test_with_runtime_installs_allowed_each_package_is_verified_then_installed_in_dependency_order(
    monkeypatch, tmp_path
):
    world = _World(monkeypatch, tmp_path)
    assert loader.ensure_r_packages("/fake/Rscript") is True
    installs = [c[-1].rsplit("/", 1)[1].split("_", 1)[0] for c in world.commands if c[1:3] == ["CMD", "INSTALL"]]
    assert sorted(installs) == sorted(["iterators", "codetools", "foreach", "doParallel", "randomForest"])
    for package, dependencies in loader._CRAN_DEPENDENCIES.items():  # every package comes after what it needs
        for dependency in dependencies:
            assert installs.index(dependency) < installs.index(package), (package, dependency)
    assert all(url.startswith("https://cran.r-project.org/src/contrib/") for url in world.urls)
    assert all("--library=" in " ".join(c) for c in world.commands)


def test_a_package_r_already_has_is_not_downloaded_again(monkeypatch, tmp_path):
    world = _World(monkeypatch, tmp_path, installed={"iterators", "codetools"})
    assert loader.ensure_r_packages("/fake/Rscript") is True
    assert [u.rsplit("/", 1)[1] for u in world.urls] == [
        "foreach_1.5.2.tar.gz",
        "doParallel_1.0.17.tar.gz",
        "randomForest_4.7-1.2.tar.gz",
    ]


def test_a_tampered_tarball_is_refused_before_R_CMD_INSTALL_ever_runs_on_it(monkeypatch, tmp_path):
    evil = _payload("foreach", "1.5.2")[:-1] + b"X"  # same length, one byte different
    world = _World(monkeypatch, tmp_path, served={"foreach": evil})
    assert loader.ensure_r_packages("/fake/Rscript") is False
    installed_commands = [c for c in world.commands if c[1:3] == ["CMD", "INSTALL"]]
    assert all(
        "foreach_" not in c[-1] for c in installed_commands
    )  # foreach's tarball was never given to R CMD INSTALL
    assert (
        "foreach" not in world.installed
        and "doParallel" not in world.installed
        and "randomForest" not in world.installed
    )


def test_a_package_with_no_pin_is_refused_and_nothing_is_downloaded(monkeypatch, tmp_path):
    world = _World(monkeypatch, tmp_path)
    assert loader.ensure_r_packages("/fake/Rscript", ["foreach", "ggplot2"]) is False
    assert world.urls == [] and world.commands == []


def test_the_archive_location_of_the_same_file_name_is_used_when_the_current_one_404s(monkeypatch, tmp_path):
    world = _World(monkeypatch, tmp_path, current_404=True)
    assert loader.ensure_r_packages("/fake/Rscript") is True
    assert any("/Archive/foreach/foreach_1.5.2.tar.gz" in u for u in world.urls)


def test_the_loader_no_longer_builds_an_install_packages_expression_with_a_floating_repository():
    import ast

    tree = ast.parse(loader.Path(loader.__file__).read_text())
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    # docstrings and the module's own explanatory text may MENTION the old call; no executable string may build one
    executable = [t for t in strings if len(t) < 400]
    assert not [t for t in executable if "install.packages(" in t], (
        "an R install.packages(...) expression is back in the loader"
    )
    assert not [t for t in executable if t.startswith("https://cloud.r-project.org")]
