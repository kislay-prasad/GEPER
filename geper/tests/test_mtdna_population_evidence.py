"""mtDNA population evidence (gnomAD v3.1 chrM) and the mtDNA-specific PM2/BA1/BS1 rules.

DATA: tests/fixtures/gnomad_v3_1_chrM_excerpt.vcf holds 7 records copied VERBATIM from gnomAD's own chrM sites VCF
(gnomad.genomes.v3.1.sites.chrM.vcf.bgz, sha256 507e4a1f...). They go through the real parser and snapshot builder, so the frequencies below are the
callset's real numbers, not invented ones. gnomAD primary data is CC0 (geper/DATA_SOURCE_LICENSE_AUDIT.md).

WHAT THESE TESTS PROVE: that the rules apply the McCormick et al. 2020 thresholds to those real numbers, never force a classification from
insufficient evidence, and refuse an unavailable/tampered source. They do NOT establish clinical validity: no MITOMAP, HelixMTdb, haplogroup or
disease-association evidence is involved, and a software test is not a clinical validation.
"""

import os
import sys
import types
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline.acmg_rules import ACMGRuleEngine  # noqa: E402
from pipeline.mtdna import population as pop  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "gnomad_v3_1_chrM_excerpt.vcf"


@pytest.fixture(scope="module")
def snapshot_path(tmp_path_factory):
    rows = []
    for line in FIXTURE.read_text().splitlines():
        if line.startswith("#"):
            continue
        rec = pop.parse_gnomad_chrm_vcf_record(line)
        assert rec is not None, line[:60]
        rows.append(rec)
    assert len(rows) == 7
    path = tmp_path_factory.mktemp("mt") / "snap.tsv"
    path.write_text(pop.build_snapshot_text(rows, source_url="fixture", source_sha256="fixture-excerpt", release="gnomAD v3.1 excerpt"))
    return path


@pytest.fixture(scope="module")
def provider(snapshot_path):
    return pop.MtPopulationProvider(snapshot_path)


def _evaluate(population, pos, ref, alt, **overrides):
    return ACMGRuleEngine().evaluate(
        variant_dict={"chrom": "MT", "pos": pos, "ref": ref, "alt": alt},
        mtdna_population_result=population,
        **overrides,
    )


def _status(acmg, code):
    return acmg["all_criteria"][code]["status"]


def _crit(acmg, code):
    return acmg["all_criteria"][code]


class TestSnapshotIntegrity:
    def test_lookup_returns_the_callsets_real_numbers(self, provider):
        r = provider.lookup(3243, "A", "G")
        assert r["found"] and r["an"] == 56383 and r["ac_hom"] == 0 and r["ac_het"] == 6
        assert r["af_het"] == pytest.approx(6 / 56383) and r["max_hl"] == pytest.approx(0.464)

    def test_provenance_is_recorded(self, provider):
        r = provider.lookup(263, "A", "G")
        assert r["source"].startswith("gnomAD v3.1 mitochondrial") and r["snapshot_body_sha256"] and r["release"]

    def test_a_tampered_snapshot_is_refused(self, snapshot_path, tmp_path):
        bad = tmp_path / "bad.tsv"
        bad.write_text(snapshot_path.read_text().replace("\t56383\t", "\t56384\t", 1))
        with pytest.raises(pop.SnapshotError, match="body_sha256"):
            pop.MtPopulationProvider(bad)

    def test_a_truncated_snapshot_is_refused(self, snapshot_path, tmp_path):
        lines = snapshot_path.read_text().splitlines()
        bad = tmp_path / "trunc.tsv"
        bad.write_text("\n".join(lines[:-1]) + "\n")
        with pytest.raises(pop.SnapshotError):
            pop.MtPopulationProvider(bad)

    def test_unknown_format_is_refused(self, snapshot_path, tmp_path):
        bad = tmp_path / "fmt.tsv"
        bad.write_text(snapshot_path.read_text().replace("geper-mtdna-gnomad-snapshot/1", "something/9"))
        with pytest.raises(pop.SnapshotError, match="format"):
            pop.MtPopulationProvider(bad)

    def test_unset_environment_reports_unavailable_never_absent(self, monkeypatch):
        monkeypatch.delenv(pop.SNAPSHOT_ENV, raising=False)
        provider, why = pop.MtPopulationProvider.from_environment()
        assert provider is None and pop.SNAPSHOT_ENV in why

    def test_unusable_environment_path_reports_the_reason(self, monkeypatch, tmp_path):
        monkeypatch.setenv(pop.SNAPSHOT_ENV, str(tmp_path / "missing.tsv"))
        provider, why = pop.MtPopulationProvider.from_environment()
        assert provider is None and "unusable" in why

    def test_multiallelic_records_are_not_guessed(self):
        assert pop.parse_gnomad_chrm_vcf_record("chrM\t1\t.\tA\tG,T\t.\tPASS\tAN=1;AC_hom=0;AC_het=0;max_hl=0") is None


class TestBenign:
    @pytest.mark.parametrize("pos,alt", [(263, "G"), (15326, "G"), (8701, "G")])
    def test_common_variant_meets_ba1_and_classifies_benign(self, provider, pos, alt):
        acmg = _evaluate(provider.lookup(pos, "A", alt), pos, "A", alt)
        assert _status(acmg, "BA1") == "triggered"
        assert "BA1" in [c["code"] for c in acmg["triggered_criteria"]] and acmg["classification"] == "Benign"
        assert "McCormick" in _crit(acmg, "BA1")["rationale"] and "snapshot" in " ".join(_crit(acmg, "BA1")["supporting_evidence"])

    def test_ba1_is_by_frequency_alone_and_says_the_haplogroup_is_not_known(self, provider):
        acmg = _evaluate(provider.lookup(263, "A", "G"), 263, "A", "G")
        assert "does not determine the individual's haplogroup" in _crit(acmg, "BA1")["rationale"]
        assert _crit(acmg, "BA1")["details"]["hap_defining_variant"] is True


class TestInsufficientEvidenceIsNotForced:
    """Variants that are pathogenic in the literature are NOT rare enough in this callset for PM2 and have no other evidence here: VUS, honestly."""

    def test_m3243_is_vus_because_it_is_not_rare_enough_and_nothing_else_applies(self, provider):
        acmg = _evaluate(provider.lookup(3243, "A", "G"), 3243, "A", "G")
        assert _status(acmg, "PM2") == "not_triggered"
        assert _status(acmg, "BA1") == "not_triggered" and _status(acmg, "BS1") == "not_triggered"
        assert acmg["classification"] == "Uncertain Significance"

    def test_m11778_is_vus_and_carries_the_haplogroup_flag_as_context(self, provider):
        acmg = _evaluate(provider.lookup(11778, "G", "A"), 11778, "G", "A")
        assert _status(acmg, "PM2") == "not_triggered" and _status(acmg, "BA1") == "not_triggered"
        assert acmg["classification"] == "Uncertain Significance"
        assert _crit(acmg, "PM2")["details"]["hap_defining_variant"] is True

    def test_m14484_is_not_benign_despite_the_haplogroup_flag(self, provider):
        """Haplogroup-defining but only 0.05% homoplasmic here; BA1 must not fire on the flag."""
        acmg = _evaluate(provider.lookup(14484, "T", "C"), 14484, "T", "C")
        assert _status(acmg, "BA1") == "not_triggered" and acmg["classification"] != "Benign"

    def test_m8993_unobserved_gives_pm2_supporting_only_and_still_vus(self, provider):
        acmg = _evaluate(provider.lookup(8993, "T", "G"), 8993, "T", "G")
        c = _crit(acmg, "PM2")
        assert c["status"] == "triggered" and c["strength"] == "supporting"
        assert "npg" in c["rationale"]
        assert acmg["classification"] == "Uncertain Significance"

    def test_absent_variant_gets_pm2_supporting_and_still_vus(self, provider):
        acmg = _evaluate(provider.lookup(16000, "A", "T"), 16000, "A", "T")
        c = _crit(acmg, "PM2")
        assert c["status"] == "triggered" and c["strength"] == "supporting" and "not listed" in c["rationale"]
        assert acmg["classification"] == "Uncertain Significance"


class TestConflictingEvidence:
    def test_ba1_with_a_pathogenic_clinvar_record_is_flagged_not_silently_benign(self, provider):
        clinvar = {
            "found": True,
            "records": [{"clinical_significance": "Pathogenic", "review_status": "criteria provided, multiple submitters, no conflicts", "stars": 2}],
        }
        acmg = _evaluate(provider.lookup(263, "A", "G"), 263, "A", "G", clinvar_result=clinvar)
        # Whatever the engine's existing conflict handling decides, the contradiction must be visible, not erased.
        visible = acmg.get("ba1_contradicted_by") or acmg.get("review_required_reasons") or acmg.get("clinvar_crossreference")
        assert visible, "a BA1 hit contradicted by a pathogenic ClinVar record must surface the conflict"


class TestUnavailableOrUnreliableSource:
    def test_no_snapshot_is_not_evaluated_and_never_pm2(self):
        acmg = _evaluate(pop.unavailable_result("no snapshot configured"), 3243, "A", "G")
        for code in ("PM2", "BA1", "BS1"):
            assert _status(acmg, code) == "not_evaluated"
            assert "no snapshot configured" in _crit(acmg, code)["rationale"]
        assert acmg["classification"] == "Uncertain Significance"

    def test_unreliable_site_filter_withholds_all_three(self):
        result = {
            "available": True, "source": pop.SOURCE_NAME, "release": "x", "snapshot_body_sha256": "ab" * 32, "found": True,
            "filters": ["artifact_prone_site"], "an": 56000, "ac_hom": 0, "ac_het": 0, "af_hom": 0.0, "af_het": 0.0, "af_total": 0.0,
        }
        acmg = _evaluate(result, 3107, "N", "A")
        assert all(_status(acmg, c) == "not_evaluated" for c in ("PM2", "BA1", "BS1"))
        assert "artifact_prone_site" in _crit(acmg, "PM2")["rationale"]

    def test_without_the_new_argument_the_existing_compartment_gate_is_unchanged(self):
        acmg = ACMGRuleEngine().evaluate(variant_dict={"chrom": "MT", "pos": 3243, "ref": "A", "alt": "G"})
        assert _status(acmg, "PM2") == "not_evaluated"
        assert acmg["all_criteria"]["PM2"]["category"] == "compartment_inapplicable"

    def test_nuclear_variants_ignore_the_mtdna_argument(self, provider):
        acmg = ACMGRuleEngine().evaluate(
            variant_dict={"chrom": "17", "pos": 43094464, "ref": "A", "alt": "G"}, mtdna_population_result=provider.lookup(263, "A", "G")
        )
        assert _status(acmg, "BA1") != "triggered"


class TestThresholdBoundaries:
    @pytest.mark.parametrize(
        "af_hom,ba1,bs1",
        [(0.0100001, "triggered", "not_triggered"), (0.01, "not_triggered", "triggered"), (0.005, "not_triggered", "triggered"), (0.00499, "not_triggered", "not_triggered")],
    )
    def test_ba1_bs1_boundaries(self, af_hom, ba1, bs1):
        result = {
            "available": True, "source": pop.SOURCE_NAME, "release": "x", "snapshot_body_sha256": "cd" * 32, "found": True, "filters": [],
            "an": 100000, "ac_hom": int(af_hom * 100000), "ac_het": 0, "af_hom": af_hom, "af_het": 0.0, "af_total": af_hom,
        }
        acmg = _evaluate(result, 1, "A", "G")
        assert (_status(acmg, "BA1"), _status(acmg, "BS1")) == (ba1, bs1)

    @pytest.mark.parametrize("af_total,expected", [(0.0000199, "triggered"), (0.00002, "not_triggered"), (0.0, "triggered")])
    def test_pm2_boundary(self, af_total, expected):
        result = {
            "available": True, "source": pop.SOURCE_NAME, "release": "x", "snapshot_body_sha256": "ef" * 32, "found": True, "filters": [],
            "an": 100000, "ac_hom": 0, "ac_het": 0, "af_hom": 0.0, "af_het": af_total, "af_total": af_total,
        }
        assert _status(_evaluate(result, 1, "A", "G"), "PM2") == expected


class TestHeteroplasmyContext:
    def test_homoplasmic(self):
        assert pop.heteroplasmy_context({"status": "found", "value": 0.99})["state"] == "homoplasmic"

    def test_heteroplasmic_has_no_caution(self):
        ctx = pop.heteroplasmy_context({"status": "found", "value": 0.45})
        assert ctx["state"] == "heteroplasmic" and "caution" not in ctx

    def test_low_level_carries_the_specification_caution(self):
        ctx = pop.heteroplasmy_context({"status": "found", "value": 0.08})
        assert ctx["state"] == "low_level" and "McCormick" in ctx["caution"]

    def test_between_ten_and_twenty_percent_is_heteroplasmic_with_caution(self):
        ctx = pop.heteroplasmy_context({"status": "found", "value": 0.15})
        assert ctx["state"] == "heteroplasmic" and "caution" in ctx

    @pytest.mark.parametrize("state", [None, {}, {"status": "not_run", "value": None, "reason": "no AD"}, {"status": "error", "value": None, "reason": "bad"}])
    def test_unmeasured_is_never_invented(self, state):
        ctx = pop.heteroplasmy_context(state)
        assert ctx["measured"] is False and "fraction" not in ctx

    def test_out_of_range_is_unmeasured(self):
        assert pop.heteroplasmy_context({"status": "found", "value": 1.7})["measured"] is False


class TestMtdnaStage:
    @staticmethod
    def _variant(**kw):
        return types.SimpleNamespace(pos=3243, ref="A", alt="G", allele_fractions=kw.get("fractions", {}))

    def test_stage_with_snapshot_and_heteroplasmy(self, snapshot_path, monkeypatch):
        monkeypatch.setenv(pop.SNAPSHOT_ENV, str(snapshot_path))
        out = pop.run_mtdna_stage(self._variant(fractions={"S1": {"status": "found", "value": 0.07, "alt_depth": 7, "depth": 100}}))
        assert out["population"]["found"] is True and out["heteroplasmy"]["S1"]["state"] == "low_level"
        assert "caution" in out["heteroplasmy"]["S1"]

    def test_stage_without_snapshot_is_unavailable(self, monkeypatch):
        monkeypatch.delenv(pop.SNAPSHOT_ENV, raising=False)
        out = pop.run_mtdna_stage(self._variant())
        assert out["population"]["available"] is False and out["heteroplasmy"] == {}

    def test_stage_is_timed_when_a_timer_is_given(self, monkeypatch):
        monkeypatch.delenv(pop.SNAPSHOT_ENV, raising=False)
        seen = []

        @contextmanager
        def timer(name):
            seen.append(name)
            yield

        pop.run_mtdna_stage(self._variant(), timer=timer)
        assert seen == ["mtdna"]

    def test_the_orchestrator_delegates_to_it(self):
        src = (Path(__file__).parent.parent / "pipeline" / "orchestrator.py").read_text()
        assert "run_mtdna_stage(variant, timer=self._timer)" in src and "mtdna_population_result=(mtdna_result or {}).get(\"population\")" in src


class TestPopulationEvidenceAloneNeverReachesPathogenic:
    """Owner decision: gnomAD-mt is population evidence only and is not sufficient for definitive pathogenicity.

    Exhaustive over a grid of population states (absent, rare, observed at each frequency band, filtered, unavailable): the class
    can only be Uncertain Significance, Likely Benign or Benign -- never Pathogenic / Likely Pathogenic.
    """

    @staticmethod
    def _population(af_hom, af_total, filters=()):
        return {
            "available": True,
            "found": af_total is not None,
            "filters": list(filters),
            "af_hom": af_hom,
            "af_het": 0.0,
            "af_total": af_total,
            "an": 56000,
            "ac_hom": 0,
            "ac_het": 0,
            "hap_defining_variant": False,
            "max_hl": None,
            "source": "gnomAD v3.1 chrM",
            "release": "grid",
            "snapshot_body_sha256": "grid",
        }

    def test_no_population_state_can_classify_pathogenic(self):
        states = [None, {"available": False, "reason": "snapshot not configured"}]
        for af in (None, 0.0, 0.000001, 0.00002, 0.0001, 0.004, 0.005, 0.0099, 0.011, 0.5, 1.0):
            for filt in ((), ("artifact_prone_site",), ("indel_stack",)):
                states.append(self._population(af if af is not None else 0.0, af, filt))
        seen = set()
        for population in states:
            acmg = _evaluate(population, 100, "A", "G")
            seen.add(acmg["classification"])
            assert acmg["classification"] in ("Uncertain Significance", "Likely Benign", "Benign"), (population, acmg["classification"])
            assert (acmg["pathogenic_points"] or 0) <= 1, population  # PM2_Supporting is the only pathogenic-direction criterion reachable
        assert "Uncertain Significance" in seen and "Benign" in seen


class TestOrchestratorWiring:
    """Regression: the population result was once passed to `_build_ai_model_status` (which has no such
    parameter -> TypeError on EVERY variant) and never reached the ACMG engine. Checked by AST so the heavy
    orchestrator import is not needed."""

    @staticmethod
    def _calls_in_process_variant():
        import ast

        src = (Path(__file__).resolve().parents[1] / "pipeline" / "orchestrator.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and cls.name == "GeperPipeline":
                for fn in cls.body:
                    if isinstance(fn, ast.FunctionDef) and fn.name == "_process_variant":
                        return [n for n in ast.walk(fn) if isinstance(n, ast.Call)], cls
        raise AssertionError("GeperPipeline._process_variant not found")

    def test_population_result_goes_to_interpret_and_nowhere_else(self):
        import ast

        calls, _cls = self._calls_in_process_variant()
        carriers = [
            ast.unparse(c.func)
            for c in calls
            if any(k.arg == "mtdna_population_result" for k in c.keywords)
        ]
        assert carriers == ["self.interpretation_engine.interpret"], carriers

    def test_every_keyword_passed_to_the_status_builder_is_a_real_parameter(self):
        import ast

        calls, cls = self._calls_in_process_variant()
        method = next(f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "_build_ai_model_status")
        accepted = {a.arg for a in method.args.args} | {a.arg for a in method.args.kwonlyargs}
        for c in calls:
            if ast.unparse(c.func) == "self._build_ai_model_status":
                passed = {k.arg for k in c.keywords}
                assert passed <= accepted, passed - accepted

    def test_interpret_accepts_the_keyword_and_forwards_it_to_evaluate(self):
        import inspect

        from pipeline.interpretation import InterpretationEngine

        assert "mtdna_population_result" in inspect.signature(InterpretationEngine.interpret).parameters
        assert "mtdna_population_result" in inspect.signature(ACMGRuleEngine.evaluate).parameters
