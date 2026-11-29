"""RPT-20 (documentation half): the content-hash docstring said `assembly` is excluded; the code includes it. This pins the
BEHAVIOUR (so the docstring and the code cannot drift apart again): relabelling the genome build changes the hash."""

import copy

from report.models import compute_content_hash

DOC = {"assembly": "GRCh38", "variants": [], "caveats": []}


def test_changing_the_declared_assembly_changes_the_hash():
    other = copy.deepcopy(DOC)
    other["assembly"] = "GRCh37"
    assert compute_content_hash(DOC) != compute_content_hash(other)


def test_the_docstring_no_longer_claims_assembly_is_excluded():
    from report import models

    doc = models._extract_clinical_content.__doc__ if hasattr(models, "_extract_clinical_content") else None
    text = doc or open(models.__file__, encoding="utf-8").read()
    excludes = text.split("EXCLUDES:")[1].split('"""')[0]
    assert "- assembly" not in excludes
