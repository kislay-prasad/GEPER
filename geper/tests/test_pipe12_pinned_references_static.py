"""PIPE-12 follow-up: a static guard that no `master` / `main` / bare-tag fetch remains in the four formerly mutable loaders.

The behavioural tests (test_pipe12_pinned_references_{spliceformer,rna_fm,spip,mmsplice}.py) show each loader refusing an unexpected
reference. This file is the cheap tripwire against a regression that reintroduces one: it reads the source of the four loaders (plus the
SpliceFormer plugin, the config default and the Dockerfile) and fails if any URL constant names a branch or a tag as its ref, if
`hf_hub_download` is called without an explicit non-branch `revision`, or if a pip install of mmsplice lacks version and hash.
The scanner is itself shown to fire on synthetic bad input, so a passing run cannot be a scanner that matches nothing.
"""

import ast
import re
from pathlib import Path

import pytest

GEPER_ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = GEPER_ROOT.parent / "Dockerfile"

LOADERS = {
    "spliceformer": GEPER_ROOT / "pipeline/models/spliceformer/loader.py",
    "spliceformer_plugin": GEPER_ROOT / "pipeline/models/spliceformer_plugin.py",
    "rna_fm": GEPER_ROOT / "models/rna_fm.py",
    "spip": GEPER_ROOT / "pipeline/models/spip/loader.py",
    "mmsplice": GEPER_ROOT / "pipeline/models/mmsplice/loader.py",
}

# A GitHub / raw.githubusercontent / HuggingFace URL whose ref segment is a branch, HEAD, or a tag-looking name.
_MOVABLE_REF = r"(?:master|main|HEAD|latest|v?\d+(?:\.\d+)+[\w.\-]*)"
_URL_WITH_MOVABLE_REF = re.compile(
    r"(?:raw\.githubusercontent\.com/[^/\s'\"]+/[^/\s'\"]+/(?P<raw>" + _MOVABLE_REF + r")(?:/|$|['\"\s])"
    r"|github\.com/[^/\s'\"]+/[^/\s'\"]+/(?:blob|raw|tree|archive/refs/(?:heads|tags))/(?P<web>"
    + _MOVABLE_REF
    + r")(?:/|$|\.zip|\.tar|['\"\s])"
    r"|huggingface\.co/[^/\s'\"]+/[^/\s'\"]+/(?:resolve|blob|raw|tree)/(?P<hf>" + _MOVABLE_REF + r")(?:/|$|['\"\s]))"
)


def _string_constants(source: str):
    """Every string literal in the source (docstrings, f-string parts and implicit concatenations included)."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def movable_url_refs(source: str):
    """URL fragments in string literals that fetch from a branch/tag/HEAD rather than a commit."""
    found = []
    for text in _string_constants(source):
        for match in _URL_WITH_MOVABLE_REF.finditer(text):
            found.append(match.group(0))
    return found


def unpinned_hf_downloads(source: str):
    """`hf_hub_download(...)` calls with no `revision=` keyword, or a revision that is a literal branch/tag name."""
    problems = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name != "hf_hub_download":
            continue
        revision = next((kw for kw in node.keywords if kw.arg == "revision"), None)
        if revision is None:
            problems.append(f"line {node.lineno}: hf_hub_download without revision=")
        elif isinstance(revision.value, ast.Constant) and not re.fullmatch(r"[0-9a-f]{40}", str(revision.value.value)):
            problems.append(f"line {node.lineno}: revision={revision.value.value!r} is not a commit")
    return problems


# ------------------------------------------------------------------------------------------------------- the scanner can fail


@pytest.mark.parametrize(
    "bad",
    [
        '"https://raw.githubusercontent.com/LBGC-CFB/SPiP/master/RefFiles/model.RData"',
        '"https://raw.githubusercontent.com/benniatli/Spliceformer/v1.0.0/Results/x"',
        '"https://raw.githubusercontent.com/benniatli/Spliceformer/main/Results/x"',
        '"https://github.com/gagneurlab/mmsplice/blob/master/mmsplice/layers.py"',
        '"https://github.com/benniatli/Spliceformer/archive/refs/tags/v1.0.0.zip"',
        '"https://huggingface.co/cuhkaih/rnafm/resolve/main/RNA-FM_pretrained.pth"',
    ],
)
def test_the_scanner_flags_a_branch_or_tag_url(bad):
    assert movable_url_refs(f"URL = {bad}\n"), bad


@pytest.mark.parametrize(
    "good",
    [
        '"https://raw.githubusercontent.com/LBGC-CFB/SPiP/cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0/RefFiles/model.RData"',
        '"https://raw.githubusercontent.com/benniatli/Spliceformer/{ref}/Results/PyTorch_Models/{checkpoint}"',
        '"https://huggingface.co/cuhkaih/rnafm/resolve/91d4a46d28d8054a7b429955e8fc0c253ba0afd6/RNA-FM_pretrained.pth"',
    ],
)
def test_the_scanner_accepts_a_commit_pinned_or_placeholder_url(good):
    assert movable_url_refs(f"URL = {good}\n") == []


def test_the_hf_scanner_flags_a_missing_or_branch_revision_and_accepts_a_commit():
    assert unpinned_hf_downloads("hf_hub_download(repo_id='a', filename='b')\n")
    assert unpinned_hf_downloads("huggingface_hub.hf_hub_download(repo_id='a', filename='b', revision='main')\n")
    assert unpinned_hf_downloads("hf_hub_download(repo_id='a', filename='b', revision='v1')\n")
    assert unpinned_hf_downloads("hf_hub_download(repo_id='a', filename='b', revision='" + "a" * 40 + "')\n") == []
    assert unpinned_hf_downloads("hf_hub_download(repo_id='a', filename='b', revision=REV)\n") == []


# ------------------------------------------------------------------------------------------------------------------ the real code


# The SpliceFormer plugin is excluded here only because its metadata links the repository's LICENSE page (not a fetch of weights).
@pytest.mark.parametrize("name", sorted(set(LOADERS) - {"spliceformer_plugin"}))
def test_no_url_in_the_four_loaders_resolves_through_a_branch_or_a_tag(name):
    source = LOADERS[name].read_text(encoding="utf-8")
    assert movable_url_refs(source) == [], f"{LOADERS[name].name} fetches from a movable ref"


def test_every_hf_hub_download_call_in_the_rna_fm_loader_carries_a_revision():
    source = LOADERS["rna_fm"].read_text(encoding="utf-8")
    assert "hf_hub_download" in source, "the call this guard exists for has moved; update the guard"
    assert unpinned_hf_downloads(source) == []


def test_the_rna_fm_manifest_urls_and_loader_never_say_main():
    source = LOADERS["rna_fm"].read_text(encoding="utf-8")
    assert "/resolve/main/" not in source


def test_the_spip_loader_has_no_master_url_and_builds_its_github_base_from_a_commit():
    source = LOADERS["spip"].read_text(encoding="utf-8")
    assert "SPiP/master" not in source
    assert "_GITHUB_RAW_URL_TEMPLATE.format(commit=require_approved_spip_commit(commit))" in source


def test_the_spliceformer_config_default_and_plugin_pass_no_tag():
    config_source = (GEPER_ROOT / "config.py").read_text(encoding="utf-8")
    match = re.search(r'"GEPER_SPLICEFORMER_SOURCE_REF",\s*"([^"]*)"', config_source)
    assert match and re.fullmatch(r"[0-9a-f]{40}", match.group(1)), "the config default must be a commit, not a tag"
    plugin_source = LOADERS["spliceformer_plugin"].read_text(encoding="utf-8")
    assert (
        "ref=CONFIG.splicing.SPLICEFORMER_SOURCE_REF" in plugin_source
    )  # still routed through the loader's approved-ref check
    loader_source = LOADERS["spliceformer"].read_text(encoding="utf-8")
    assert (
        loader_source.count("require_approved_source_ref(") >= 3
    )  # definition use in checkpoint_url, download_checkpoint, wrapper


def test_the_mmsplice_loader_no_longer_runs_an_unversioned_unhashed_pip_install():
    source = LOADERS["mmsplice"].read_text(encoding="utf-8")
    assert '"install", "--quiet", "--no-deps", _MMSPLICE_PIP_NAME' not in source
    for needle in ("--require-hashes", "--only-binary=:all:", "--no-deps", "PINNED_MMSPLICE_REQUIREMENT_LINE"):
        assert needle in source, needle


def test_the_dockerfile_has_no_unversioned_or_unhashed_mmsplice_pip_install():
    code_lines = [
        line for line in DOCKERFILE.read_text(encoding="utf-8").splitlines() if not line.strip().startswith("#")
    ]
    joined = "\n".join(code_lines).replace("\\\n", " ")
    assert 'pip install --no-cache-dir "mmsplice==2.4.0" --no-deps' not in joined
    installs = [line for line in joined.splitlines() if "pip install" in line and "mmsplice" in line.lower()]
    assert installs, "the mmsplice install this guard exists for has moved; update the guard"
    for line in installs:
        assert "--require-hashes" in line and "--hash=sha256:" in line, line
