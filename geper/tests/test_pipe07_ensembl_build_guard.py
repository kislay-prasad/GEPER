"""
PIPE-07: an Ensembl answer that names another genome build than the one requested is refused, never used.

Fake Ensembl responses only (no network). The shapes are the real ones: a `/sequence/region` answer has
`"id": "chromosome:<assembly>:<chrom>:<start>:<end>:<strand>"` and an `/overlap/region` feature has `"assembly_name"` (both seen in
the recorded C3 capture and in the live test `test_pipe07_ensembl_build_selection_live.py`). When an answer names no build the
guard cannot check anything and the answer is accepted as before.
"""

from unittest import mock

import pytest

from pipeline import ensembl_build as eb
from pipeline.models.mmsplice.models import ExonAnnotation
from pipeline.models.mmsplice.service import MMSpliceService
from pipeline.sequence_context import SequenceContextGenerator
from utils.exceptions import ExternalAPIError, SequenceGenerationError

SEQ = "ACGTACGTAC"


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _generator(assembly, payload):
    gen = SequenceContextGenerator(species="human", assembly=assembly)
    gen._session = mock.Mock()
    gen._session.get.return_value = _Response(payload)
    return gen


def _seq_payload(assembly, seq=SEQ):
    return {"id": f"chromosome:{assembly}:17:100:109:1", "molecule": "dna", "seq": seq}


# ---- the helpers ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "identifier, expected",
    [
        ("chromosome:GRCh37:17:41275774:41276281:1", "GRCh37"),
        ("chromosome:GRCh38:17:100:109:1", "GRCh38"),
        ("chromosome:GRCh38.p14:1:5:9:-1", "GRCh38"),
        ("chromosome:NCBI36:17:1:2:1", None),  # a build GEPER does not support is not mistaken for either
        ("something else", None),
        (None, None),
    ],
)
def test_the_build_is_read_from_the_sequence_id(identifier, expected):
    assert eb.build_named_by_sequence_payload({"id": identifier, "seq": "A"}) == expected


def test_a_payload_that_is_not_an_object_names_no_build():
    assert eb.build_named_by_sequence_payload([]) is None and eb.build_named_by_sequence_payload(None) is None


def test_feature_builds_are_collected_from_assembly_name():
    features = [{"assembly_name": "GRCh37"}, {"assembly_name": "GRCh37"}, {"start": 1}, "junk"]
    assert eb.builds_named_by_features(features) == {"GRCh37"}
    assert eb.builds_named_by_features({"not": "a list"}) == set()


# ---- /sequence/region -------------------------------------------------------------------------------------------------------


def test_a_sequence_for_the_requested_build_is_used():
    assert _generator("GRCh37", _seq_payload("GRCh37"))._fetch_region("17", 100, 109) == SEQ


def test_a_sequence_that_names_another_build_is_refused_not_used():
    with pytest.raises(eb.EnsemblBuildMismatchError, match="GRCh38 although GRCh37 was requested"):
        _generator("GRCh37", _seq_payload("GRCh38"))._fetch_region("17", 100, 109)


def test_the_refusal_is_a_sequence_error_so_the_variant_is_skipped_by_the_existing_handling():
    assert issubclass(eb.EnsemblBuildMismatchError, SequenceGenerationError)
    assert issubclass(eb.EnsemblBuildMismatchError, ExternalAPIError)


def test_the_refusal_is_not_retried_and_is_not_cached():
    gen = _generator("GRCh37", _seq_payload("GRCh38"))
    with pytest.raises(eb.EnsemblBuildMismatchError):
        gen._get_region_cached("17", 100, 109)
    assert gen._session.get.call_count == 1 and gen._region_cache == {}


def test_a_sequence_that_names_no_build_is_accepted_as_before():
    assert _generator("GRCh37", {"seq": SEQ})._fetch_region("17", 100, 109) == SEQ


def test_with_no_requested_build_nothing_is_checked():
    assert _generator(None, _seq_payload("GRCh38"))._fetch_region("17", 100, 109) == SEQ


def test_the_requested_build_is_compared_by_its_canonical_name():
    assert _generator("hg19", _seq_payload("GRCh37"))._fetch_region("17", 100, 109) == SEQ
    with pytest.raises(eb.EnsemblBuildMismatchError):
        _generator("hg19", _seq_payload("GRCh38"))._fetch_region("17", 100, 109)


def test_a_batch_entry_for_another_build_is_never_cached():
    gen = SequenceContextGenerator(species="human", assembly="GRCh37")
    gen._session = mock.Mock()
    gen._session.post.return_value = _Response(
        [
            {"id": "chromosome:GRCh37:17:100:109:1", "seq": SEQ},
            {"id": "chromosome:GRCh38:17:200:209:1", "seq": SEQ},
        ]
    )
    populated = gen._prefetch_batch([("17", 100, 109), ("17", 200, 209)])
    assert populated == 1 and list(gen._region_cache) == [("17", 100, 109)]


# ---- /overlap/region (MMSplice) -------------------------------------------------------------------------------------------


def _feature(assembly, start=100, end=200):
    return {
        "start": start,
        "end": end,
        "strand": 1,
        "exon_id": "ENSE1",
        "Parent": "ENST1",
        "gene_id": "ENSG1",
        "assembly_name": assembly,
    }


def _service(assembly, features):
    service = MMSpliceService.__new__(MMSpliceService)
    service.species, service.assembly, service.base_url = "human", assembly, "https://rest.example.invalid"
    service._exon_region_cache = {}
    service._seq_ctx = SequenceContextGenerator(species="human", assembly=assembly)
    service._session = mock.Mock()
    service._session.get.return_value = _Response(features)
    return service


def _variant():
    return mock.Mock(chrom="17", pos=150)


def test_exons_for_the_requested_build_are_used():
    exons = _service("GRCh37", [_feature("GRCh37")])._fetch_overlapping_exons(_variant())
    assert [e.exon_id for e in exons] == ["ENSE1"] and isinstance(exons[0], ExonAnnotation)


def test_exons_that_name_another_build_are_refused_and_not_cached():
    service = _service("GRCh37", [_feature("GRCh38")])
    with pytest.raises(eb.EnsemblBuildMismatchError, match="although GRCh37 was requested"):
        service._fetch_overlapping_exons(_variant())
    assert service._exon_region_cache == {} and service._session.get.call_count == 1


def test_one_wrong_build_feature_among_right_ones_refuses_the_whole_answer():
    service = _service("GRCh37", [_feature("GRCh37"), _feature("GRCh38", 300, 400)])
    with pytest.raises(eb.EnsemblBuildMismatchError):
        service._fetch_overlapping_exons(_variant())


def test_features_that_name_no_build_are_accepted_as_before():
    feature = _feature("GRCh37")
    del feature["assembly_name"]
    assert len(_service("GRCh37", [feature])._fetch_overlapping_exons(_variant())) == 1


def test_the_request_still_asks_for_the_build_by_parameter_exactly_as_before():
    service = _service("GRCh37", [_feature("GRCh37")])
    service._fetch_overlapping_exons(_variant())
    (_, kwargs) = service._session.get.call_args
    assert (
        kwargs["params"]["coord_system_version"] == "GRCh37"
        and "/overlap/region/human/17:" in service._session.get.call_args[0][0]
    )
