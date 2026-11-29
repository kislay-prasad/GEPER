"""
Test helpers for RPT-22 (digitally signed local run manifests).

The older sign-off tests build or edit manifests by hand to exercise the OTHER gates (a PDF that no longer matches, a hash that
differs, an identity that is missing...). Since the manifest is now signed, a hand-built or edited manifest must be (re)signed with
the test's own key to reach those gates; that models "the manifest is validly signed and still wrong", which is what those tests
are about. The tests that show an UNSIGNED or wrongly signed manifest is refused are in test_rpt22_manifest_signing.py and do NOT
use these helpers.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict

from review import manifest_signing

MANIFEST = "geper_signoff_manifest.json"


def sign(manifest: Dict[str, Any], run_dir: str) -> Dict[str, Any]:
    """`manifest` signed with the test's active key (the autouse conftest fixture's temporary key directory)."""
    return manifest_signing.sign_manifest({k: v for k, v in manifest.items() if k != "signature"}, str(run_dir))


def write_signed_manifest(run_dir: str, manifest: Dict[str, Any]) -> None:
    with open(os.path.join(str(run_dir), MANIFEST), "w", encoding="utf-8") as fh:
        json.dump(sign(manifest, str(run_dir)), fh, indent=2)


def resign_manifest_file(run_dir: str) -> None:
    """Re-sign the manifest file as it now stands (after a test edited it)."""
    path = os.path.join(str(run_dir), MANIFEST)
    with open(path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    write_signed_manifest(run_dir, manifest)
