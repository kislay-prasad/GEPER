"""
Live-network verification of PIPE-07: does `coord_system_version` select the genome build on the MAIN Ensembl REST host?

`pipeline/sequence_context.py` (`/sequence/region`) and `pipeline/models/mmsplice/service.py` (`/overlap/region`) both choose
the build with a `coord_system_version` query parameter on `rest.ensembl.org`, while other modules use the dedicated
`grch37.rest.ensembl.org` host. The register suspected the parameter was ignored on `/overlap/region`, which would silently
place GRCh38 exons on GRCh37 coordinates.

MEASURED 2026-11-27 against the real service, BRCA1 exon 2 region on chromosome 17 (GRCh37 coordinates 41275774-41276281):
  * `/overlap/region` without the parameter -> features with assembly_name GRCh38 (a different place in the genome);
  * `/overlap/region` with coord_system_version=GRCh37 -> features with assembly_name GRCh37, whose first exon and its
    start/end are IDENTICAL to what the dedicated GRCh37 host returns. So the parameter IS honoured on that route.
  * the recorded `/sequence/region` responses in the protected C3 fixture show the same for the sequence route.
The main host serves the CURRENT annotation release projected to GRCh37, so the NUMBER of features differs from the GRCh37
host's frozen release (50 against 21 in the measurement): that is an annotation-release difference, not a build mix-up, and is
recorded here so nobody reads the count difference as a defect.

Opt-in (`pytest -m live_network`): never run by a bare `pytest` or by CI, and SKIPPED (not failed) when the service is
unreachable. A mocked test would not prove any of this.
"""

import pytest
import requests

pytestmark = pytest.mark.live_network

MAIN = "https://rest.ensembl.org"
GRCH37 = "https://grch37.rest.ensembl.org"
REGION = "17:41275774-41276281"  # BRCA1 exon 2, GRCh37 coordinates


def _overlap(host, **extra):
    try:
        response = requests.get(
            f"{host}/overlap/region/human/{REGION}",
            params={"feature": "exon", "content-type": "application/json", **extra},
            timeout=30,
        )
    except requests.RequestException as exc:
        pytest.skip(f"Ensembl REST unreachable: {type(exc).__name__}")
    if response.status_code != 200:
        pytest.skip(f"Ensembl REST answered {response.status_code}")
    return response.json()


def test_the_main_host_defaults_to_grch38_and_honours_the_grch37_parameter():
    default = _overlap(MAIN)
    selected = _overlap(MAIN, coord_system_version="GRCh37")
    assert default and {f["assembly_name"] for f in default} == {"GRCh38"}
    assert selected and {f["assembly_name"] for f in selected} == {"GRCh37"}


def test_the_parameter_route_agrees_with_the_dedicated_grch37_host_on_the_shared_exons():
    via_parameter = {f["exon_id"]: (f["start"], f["end"]) for f in _overlap(MAIN, coord_system_version="GRCh37")}
    via_host = {f["exon_id"]: (f["start"], f["end"]) for f in _overlap(GRCH37)}
    shared = set(via_parameter) & set(via_host)
    assert shared, "no exon in common: the two routes are not describing the same region"
    assert all(via_parameter[e] == via_host[e] for e in shared)
