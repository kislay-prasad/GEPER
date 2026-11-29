"""OPS-N03: the image's HyenaDNA checkout is the commit the loader pins, not whatever HEAD was at build time."""

import re
from pathlib import Path

from models.hyenadna import _HYENADNA_REPO_COMMIT

DOCKERFILE = Path(__file__).resolve().parents[2] / "Dockerfile"


def test_the_dockerfile_fetches_exactly_the_loaders_pinned_commit():
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert _HYENADNA_REPO_COMMIT in text, "Dockerfile does not mention the pinned HyenaDNA commit"
    assert re.search(r"fetch --depth 1 \S+hyena-dna\.git " + _HYENADNA_REPO_COMMIT, text)


def test_the_dockerfile_no_longer_clones_an_unpinned_head():
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert not re.search(r"git clone[^\n]*hyena-dna", text)
