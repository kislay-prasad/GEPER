"""
Model capability detection (pipeline/models/capability.py) and the way its reasons reach the `model_checkpoints` status.

THREE KINDS OF TEST LIVE HERE, AND THEY PROVE DIFFERENT THINGS -- do not quote one as evidence of another:

  1. DECISION-LOGIC tests (class names ending `...MockedHardware`). They build a `HardwareProbe` BY HAND ("an A100",
     "no GPU", "a T4") to check that `assess_model` reaches the right verdict and reason for that hardware. The hardware is
     MOCKED. These tests prove the decision table; they are NOT evidence that any model ran on such a machine.

  2. SMOKE tests (class `TestCapabilityLayerSmokeOnThisHost`). They run the capability layer against the REAL host the test
     runs on (no mocked hardware) with a tiny synthetic non-clinical sequence where a model is actually exercised, and
     check that the result is internally consistent with what torch reports. They make no claim about GPU models.

  3. GENUINE INFERENCE tests (class `TestRealInference`). They load real weights and run a real forward pass on a short
     synthetic, NON-CLINICAL sequence. They are SKIPPED, with the exact reason, unless the host can run the model AND the
     operator opted in with GEPER_RUN_REAL_MODEL_TESTS=1 (they download weights). A skip here means "not executed", never
     "passed". Evo2 is skipped on every host without a CUDA GPU of compute capability >= 8.0.
"""

import json
import os
import unittest
from unittest import mock

import pytest

import _fake_heavy_deps
from pipeline.models import capability as cap
from pipeline.models.capability import (
    CPU_OPT_IN_ENV,
    SKIP_RAM_PREFLIGHT_ENV,
    HardwareProbe,
    assess_all,
    assess_model,
    detect_hardware,
    is_out_of_memory,
    oom_reason,
)
from pipeline.models.status import DISABLED, FAILED, SKIPPED, USED, build_ai_model_status

# ---- hand-built hardware (MOCKED -- see module docstring) ---------------------------------------------------------
NO_GPU_16GB = HardwareProbe(ram_total_gb=16.0, ram_available_gb=14.0, disk_free_gb=50.0, source="injected")
NO_GPU_4GB = HardwareProbe(ram_total_gb=4.0, ram_available_gb=3.0, disk_free_gb=50.0, source="injected")
T4 = HardwareProbe(
    cuda_available=True,
    gpu_name="Tesla T4",
    compute_capability=(7, 5),
    vram_gb=15.0,
    ram_total_gb=32.0,
    ram_available_gb=30.0,
    disk_free_gb=100.0,
    source="injected",
)
A100 = HardwareProbe(
    cuda_available=True,
    gpu_name="NVIDIA A100-SXM4-80GB",
    compute_capability=(8, 0),
    vram_gb=80.0,
    ram_total_gb=64.0,
    ram_available_gb=60.0,
    disk_free_gb=500.0,
    source="injected",
)
ALL_PRESENT = lambda _name: True  # noqa: E731
NONE_PRESENT = lambda _name: False  # noqa: E731


class TestStructuredResultMockedHardware(unittest.TestCase):
    """Every capability carries the full structured field set and is JSON-serialisable."""

    def test_fields_present_and_json_serialisable(self):
        out = assess_model("evo2", NO_GPU_16GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=False)
        d = out.as_dict()
        for field in (
            "model",
            "supported",
            "device",
            "reason",
            "min_vram_gb",
            "min_ram_gb",
            "requires_gpu",
            "missing_dependency",
            "missing_weights",
        ):
            self.assertIn(field, d)
        json.dumps(d)

    def test_unknown_model_is_an_error_not_a_silent_pass(self):
        with self.assertRaises(KeyError):
            assess_model("not_a_model", NO_GPU_16GB)

    def test_all_five_models_have_requirements(self):
        self.assertEqual(set(cap.MODEL_REQUIREMENTS), {"evo2", "enformer", "borzoi", "splicebert", "spliceformer"})


class TestEvo2MockedHardware(unittest.TestCase):
    def _assess(self, hw, **kw):
        kw.setdefault("package_present", ALL_PRESENT)
        return assess_model("evo2", hw, enabled=True, cpu_opt_in=True, **kw)

    def test_no_gpu_is_unsupported_and_cpu_opt_in_does_not_rescue_it(self):
        out = self._assess(NO_GPU_16GB)  # cpu_opt_in=True is passed on purpose
        self.assertFalse(out.supported)
        self.assertTrue(out.requires_gpu)
        self.assertEqual(out.blocker, "gpu")
        self.assertEqual(out.status_hint, "disabled")
        self.assertIsNone(out.device)
        self.assertIn("CUDA GPU", out.reason)
        self.assertNotIn("No result produced", out.reason)

    def test_turing_gpu_is_unsupported_with_the_real_cause(self):
        out = self._assess(T4)
        self.assertFalse(out.supported)
        self.assertEqual(out.blocker, "gpu_arch")
        self.assertIn("7.5", out.reason)
        self.assertIn("8.0", out.reason)

    def test_ampere_gpu_with_package_is_supported_on_cuda(self):
        out = self._assess(A100)
        self.assertTrue(out.supported)
        self.assertEqual(out.device, "cuda")

    def test_missing_package_names_the_dependency(self):
        out = self._assess(A100, package_present=NONE_PRESENT)
        self.assertFalse(out.supported)
        self.assertEqual(out.missing_dependency, "evo2")
        self.assertEqual(out.blocker, "dependency")

    def test_uncached_weights_are_reported_but_do_not_block(self):
        out = self._assess(A100, weights_cached=False)
        self.assertTrue(out.supported)
        self.assertIn("evo2_7b_base.pt", out.missing_weights)

    def test_low_vram_is_advisory_not_blocking(self):
        small = HardwareProbe(
            cuda_available=True,
            gpu_name="RTX 4080",
            compute_capability=(8, 9),
            vram_gb=16.0,
            ram_available_gb=64.0,
            disk_free_gb=100.0,
            source="injected",
        )
        out = self._assess(small)
        self.assertTrue(out.supported, "the 24 GB figure is an unverified estimate and must not hard-block")
        self.assertTrue(any("estimate" in n for n in out.notes))


class TestEnformerBorzoiMockedHardware(unittest.TestCase):
    def test_cpu_requires_explicit_opt_in(self):
        for key in ("enformer", "borzoi"):
            out = assess_model(key, NO_GPU_16GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=False)
            self.assertFalse(out.supported, key)
            self.assertEqual(out.blocker, "cpu_opt_in", key)
            self.assertIn(CPU_OPT_IN_ENV, out.reason)
            self.assertFalse(out.requires_gpu)

    def test_cpu_with_opt_in_and_enough_ram_is_supported_on_cpu(self):
        for key in ("enformer", "borzoi"):
            out = assess_model(key, NO_GPU_16GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True)
            self.assertTrue(out.supported, key)
            self.assertEqual(out.device, "cpu")

    def test_cpu_with_opt_in_but_too_little_ram_is_blocked_by_ram(self):
        with mock.patch.dict(os.environ, {SKIP_RAM_PREFLIGHT_ENV: ""}):
            out = assess_model("enformer", NO_GPU_4GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True)
        self.assertFalse(out.supported)
        self.assertEqual(out.blocker, "ram")
        self.assertIn("3.0 GB", out.reason)

    def test_ram_preflight_opt_out_only_disables_the_ram_check(self):
        with mock.patch.dict(os.environ, {SKIP_RAM_PREFLIGHT_ENV: "1"}):
            ram = assess_model("enformer", NO_GPU_4GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True)
            gpu_policy = assess_model(
                "enformer", NO_GPU_4GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=False
            )
        self.assertTrue(ram.supported)
        self.assertFalse(gpu_policy.supported, "the CPU opt-in gate must still apply")

    def test_gpu_host_needs_no_opt_in(self):
        out = assess_model("borzoi", A100, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=False)
        self.assertTrue(out.supported)
        self.assertEqual(out.device, "cuda")

    def test_unknown_ram_is_not_treated_as_a_failure_but_is_noted(self):
        unknown = HardwareProbe(source="injected")
        out = assess_model("enformer", unknown, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True)
        self.assertTrue(out.supported)
        self.assertTrue(any("unverified" in n for n in out.notes))

    def test_disabled_by_config_is_reported_as_such(self):
        out = assess_model("borzoi", A100, enabled=False, package_present=ALL_PRESENT)
        self.assertFalse(out.supported)
        self.assertEqual(out.blocker, "enabled")
        self.assertIn("GEPER_ENABLE_BORZOI", out.reason)

    def test_cpu_opt_in_env_parsing_is_strict(self):
        self.assertFalse(cap.cpu_opt_in_enabled({}))
        self.assertFalse(cap.cpu_opt_in_enabled({CPU_OPT_IN_ENV: ""}))
        self.assertFalse(cap.cpu_opt_in_enabled({CPU_OPT_IN_ENV: "maybe"}))
        self.assertTrue(cap.cpu_opt_in_enabled({CPU_OPT_IN_ENV: "TRUE"}))
        self.assertTrue(cap.cpu_opt_in_enabled({CPU_OPT_IN_ENV: "1"}))


class TestSmallModelsMockedHardware(unittest.TestCase):
    def test_splice_models_run_on_cpu_by_default(self):
        for key in ("splicebert", "spliceformer"):
            out = assess_model(key, NO_GPU_16GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=False)
            self.assertTrue(out.supported, key)
            self.assertEqual(out.device, "cpu")
            self.assertFalse(out.requires_gpu)

    def test_splicebert_disabled_by_config_names_the_flag(self):
        out = assess_model("splicebert", NO_GPU_16GB, enabled=False)
        self.assertFalse(out.supported)
        self.assertIn("GEPER_ENABLE_SPLICEBERT", out.reason)


class TestOutOfMemoryClassification(unittest.TestCase):
    def test_recognises_cuda_and_cpu_oom(self):
        self.assertTrue(is_out_of_memory(MemoryError()))
        self.assertTrue(is_out_of_memory(RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")))
        self.assertTrue(is_out_of_memory(RuntimeError("[enforce fail] DefaultCPUAllocator: can't allocate memory")))
        self.assertFalse(is_out_of_memory(RuntimeError("shape mismatch")))
        self.assertFalse(is_out_of_memory(ValueError("bad input")))

    def test_reason_names_the_model_and_the_resource(self):
        text = oom_reason("enformer", MemoryError())
        self.assertIn("out of memory", text)
        self.assertIn("enformer", text)


class TestPluginIntegrationMockedHardware(unittest.TestCase):
    """The plugins' own `is_available()` / `unavailability_reason()` follow the capability layer."""

    def _patched(self, hw, opt_in):
        # The enforcement hook reads real hardware; replace ONLY the hardware probe.
        return mock.patch.multiple(
            "pipeline.models.capability",
            detect_hardware=mock.Mock(return_value=hw),
        ), mock.patch.dict(os.environ, {CPU_OPT_IN_ENV: opt_in, SKIP_RAM_PREFLIGHT_ENV: ""})

    def test_enformer_unavailable_on_cpu_without_opt_in_and_says_why(self):
        from pipeline.models.enformer_plugin import EnformerPlugin
        from utils.auto_install import PackageCheckStatus

        hw_patch, env_patch = self._patched(NO_GPU_16GB, "")
        with (
            hw_patch,
            env_patch,
            mock.patch("pipeline.models.enformer_plugin.CONFIG") as cfg,
            mock.patch("pipeline.models.enformer_plugin.ensure_pip_package_available", return_value=True),
            mock.patch(
                "pipeline.models.enformer_plugin.check_pip_package_availability",
                return_value=PackageCheckStatus.PRESENT,
            ),
        ):
            cfg.splicing.ENABLE_ENFORMER = True
            self.assertFalse(EnformerPlugin.is_available())
            reason = EnformerPlugin.unavailability_reason()
        self.assertIn(CPU_OPT_IN_ENV, reason)
        self.assertIn("no CUDA GPU", reason)

    def test_borzoi_available_on_cpu_with_opt_in(self):
        from pipeline.models.borzoi_plugin import BorzoiPlugin

        hw_patch, env_patch = self._patched(NO_GPU_16GB, "1")
        with (
            hw_patch,
            env_patch,
            mock.patch("pipeline.models.borzoi_plugin.CONFIG") as cfg,
            mock.patch("pipeline.models.borzoi_plugin.ensure_pip_package_available", return_value=True),
        ):
            cfg.splicing.ENABLE_BORZOI = True
            self.assertTrue(BorzoiPlugin.is_available())

    def test_plugin_predict_translates_oom_into_a_clear_not_executed_error(self):
        from pipeline.models.base import ModelMetadata, PluginModel
        from utils.exceptions import ModelInferenceError

        class _OomPlugin(PluginModel):
            @classmethod
            def metadata(cls):
                return ModelMetadata("oomplug", "0", "x", "x", "x", None)

            def _load_impl(self):
                self.model = object()

            def _infer_impl(self, *a, **k):
                raise RuntimeError("DefaultCPUAllocator: can't allocate memory: you tried to allocate 99 bytes")

        with self.assertRaises(ModelInferenceError) as ctx:
            _OomPlugin().predict("ACGT", "ACGA")
        self.assertIn("not executed", str(ctx.exception))
        self.assertIn("out of memory", str(ctx.exception))

    def test_evo2_reason_without_gpu_names_the_real_requirement(self):
        from models.evo2 import Evo2Model

        with mock.patch("models.evo2.torch.cuda.is_available", return_value=False):
            self.assertFalse(Evo2Model.is_available())
            reason = Evo2Model.unavailability_reason()
        self.assertIn("compute capability >= 8.0", reason)
        self.assertIn("no CPU inference path", reason)


class TestStatusSurfacesTheRealCause(unittest.TestCase):
    """`build_ai_model_status` keeps every status and only enriches DISABLED/SKIPPED reasons."""

    BASE = dict(
        dna_models_used=[],
        dna_model_results={},
        rna_result=None,
        protein_result=None,
        alphamissense_result=None,
        mmsplice_result=None,
        ensemble_result={"models_used": [], "basis": "no_models"},
        model_availability={"hyenadna": True, "evo2": False},
        plugin_availability={"enformer": False, "borzoi": False, "spliceformer": True, "splicebert": False},
        model_stage_errors={},
    )

    def _build(self, **over):
        args = dict(self.BASE)
        args.update(over)
        return build_ai_model_status(**args)

    def test_statuses_are_identical_with_and_without_reasons(self):
        reasons = {"evo2": "no CUDA GPU detected", "enformer": "no CUDA GPU; opt in", "borzoi": "x", "splicebert": "y"}
        plain = self._build()
        enriched = self._build(unavailability_reasons=reasons)
        self.assertEqual({k: v["status"] for k, v in plain.items()}, {k: v["status"] for k, v in enriched.items()})

    def test_disabled_reasons_carry_the_real_cause(self):
        out = self._build(
            unavailability_reasons={
                "evo2": "no CUDA GPU detected",
                "enformer": "CPU inference not enabled; set GEPER_ALLOW_CPU_LARGE_MODELS=1",
                "borzoi": "only 3.0 GB RAM available",
                "splicebert": "disabled via CONFIG.splicing.ENABLE_SPLICEBERT",
            }
        )
        self.assertEqual(out["evo2"]["status"], DISABLED)
        self.assertIn("no CUDA GPU detected", out["evo2"]["reason"])
        self.assertIn(CPU_OPT_IN_ENV, out["enformer"]["reason"])
        self.assertIn("3.0 GB RAM", out["borzoi"]["reason"])
        self.assertIn("ENABLE_SPLICEBERT", out["splicebert"]["reason"])

    def test_without_reasons_the_old_generic_disabled_text_is_unchanged(self):
        out = self._build()
        self.assertEqual(out["evo2"]["status"], DISABLED)
        self.assertIn("unsupported hardware", out["evo2"]["reason"])

    def test_no_result_produced_is_replaced_by_the_recorded_cause(self):
        avail = dict(self.BASE["plugin_availability"], enformer=True, borzoi=True)
        no_ctx = self._build(
            plugin_availability=avail, ensemble_result={"models_used": [], "basis": "no_sequence_context"}
        )
        self.assertEqual(no_ctx["enformer"]["status"], SKIPPED)
        self.assertIn("no reference/alternate sequence window", no_ctx["enformer"]["reason"])
        self.assertNotIn("No result produced", no_ctx["enformer"]["reason"])

        silent = self._build(plugin_availability=avail, ensemble_result={"models_used": ["borzoi"], "basis": "single"})
        self.assertEqual(silent["enformer"]["status"], SKIPPED)
        self.assertIn("returned no prediction", silent["enformer"]["reason"])
        self.assertEqual(silent["borzoi"]["status"], USED)

    def test_real_failures_still_win_over_a_skip(self):
        avail = dict(self.BASE["plugin_availability"], enformer=True)
        out = self._build(
            plugin_availability=avail, plugin_failures={"enformer": "out of memory while running enformer"}
        )
        self.assertEqual(out["enformer"]["status"], FAILED)
        self.assertIn("out of memory", out["enformer"]["reason"])


# ---- smoke tests against the REAL host (no mocked hardware) -----------------------------------------------------


class TestCapabilityLayerSmokeOnThisHost(unittest.TestCase):
    """Runs on CPU-only CI. Not inference proof: it only checks that the layer agrees with what torch reports here."""

    def test_detected_hardware_matches_torch(self):
        hw = detect_hardware()
        self.assertEqual(hw.source, "detected")
        if _fake_heavy_deps.active_stubs():
            self.skipTest("torch is a stub in this environment; cannot compare against a real torch.cuda")
        import torch

        self.assertEqual(hw.cuda_available, torch.cuda.is_available())

    def test_every_model_gets_a_consistent_verdict(self):
        hw = detect_hardware()
        for key, out in assess_all(hw, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True).items():
            self.assertEqual(out.model, key)
            self.assertEqual(out.hardware_source, "detected")
            if out.supported:
                self.assertIn(out.device, ("cuda", "cpu"))
            else:
                self.assertIsNone(out.device)
                self.assertTrue(out.reason)
        evo2 = assess_all(hw, enabled=True, package_present=ALL_PRESENT)["evo2"]
        if not hw.cuda_available:
            self.assertFalse(evo2.supported, "Evo2 must never be reported runnable on a host without a CUDA GPU")


# ---- genuine inference (skipped, honestly, when the host cannot run them) ----------------------------------------

_REAL_OPT_IN = os.environ.get("GEPER_RUN_REAL_MODEL_TESTS", "").strip().lower() in ("1", "true", "yes", "on")
_SYNTH_REF = ("ACGTTGCAAGGCTTAACCGGTA" * 460)[:10_000]  # synthetic, non-clinical, deterministic
_SYNTH_ALT = _SYNTH_REF[:5000] + ("A" if _SYNTH_REF[5000] != "A" else "C") + _SYNTH_REF[5001:]


def _real_skip_reason(key, *, needs_gpu=False):
    """Why a genuine-inference test for `key` cannot run here, or None."""
    if _fake_heavy_deps.active_stubs():
        return "torch/transformers are stubs in this environment (no real model stack installed)"
    cap_ = assess_model(key, detect_hardware(), cpu_opt_in=True)
    if not cap_.supported:
        return f"{key} cannot run on this host: {cap_.reason}"
    if needs_gpu and cap_.device != "cuda":
        return f"{key} requires a CUDA GPU; none is available"
    if not _REAL_OPT_IN:
        return "genuine-inference test not selected: set GEPER_RUN_REAL_MODEL_TESTS=1 (downloads model weights)"
    return None


class TestRealInference(unittest.TestCase):
    """Real weights, real forward pass, synthetic non-clinical sequence. SKIPPED unless runnable (see module docstring)."""

    def _run_plugin(self, plugin_cls, **kw):
        plugin = plugin_cls().load()
        result = plugin.predict(_SYNTH_REF, _SYNTH_ALT, **kw)
        self.assertIsInstance(result["score"], float)
        self.assertEqual(result["meta"]["device"], str(plugin.device))
        self.assertEqual(result["details"]["calibration_status"].split(" ")[0], "uncalibrated")
        return result

    def test_evo2_real_inference_requires_ampere_gpu(self):
        reason = _real_skip_reason("evo2", needs_gpu=True)
        if reason:
            self.skipTest(reason)
        from models.evo2 import Evo2Model

        out = Evo2Model().predict(_SYNTH_REF[:1000])
        self.assertGreater(out["embedding_dim"], 0)

    @pytest.mark.real_model
    def test_spliceformer_real_cpu_inference(self):
        reason = _real_skip_reason("spliceformer")
        if reason:
            self.skipTest(reason)
        from pipeline.models.spliceformer_plugin import SpliceFormerPlugin

        self._run_plugin(SpliceFormerPlugin)

    def test_splicebert_real_cpu_inference(self):
        reason = _real_skip_reason("splicebert")
        if reason:
            self.skipTest(reason)
        from pipeline.models.splicebert_plugin import SpliceBERTPlugin

        self._run_plugin(SpliceBERTPlugin)

    @pytest.mark.real_model
    @pytest.mark.skipif(
        not _REAL_OPT_IN,
        reason="Enformer CPU inference needs ~6 GB RAM and ~1 min; opt in with GEPER_RUN_REAL_MODEL_TESTS=1",
    )
    def test_enformer_real_cpu_inference(self):
        reason = _real_skip_reason("enformer")
        if reason:
            self.skipTest(reason)
        from pipeline.models.enformer_plugin import EnformerPlugin

        self._run_plugin(EnformerPlugin)

    @pytest.mark.real_model
    @pytest.mark.skipif(
        not _REAL_OPT_IN,
        reason="Borzoi CPU inference needs ~5 GB RAM and ~1.5 min; opt in with GEPER_RUN_REAL_MODEL_TESTS=1",
    )
    def test_borzoi_real_cpu_inference(self):
        reason = _real_skip_reason("borzoi")
        if reason:
            self.skipTest(reason)
        from pipeline.models.borzoi_plugin import BorzoiPlugin

        self._run_plugin(BorzoiPlugin)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestCpuIsResearchTestingOnlyMockedHardware(unittest.TestCase):
    """Owner decision: CPU execution of Enformer/Borzoi is a research/testing capability behind the explicit opt-in. Technical
    execution capability is reported separately from clinical-use eligibility, and a CPU run is never GPU validation.
    MOCKED hardware: this proves the labelling and the opt-in gate, not that any model executed."""

    def test_cpu_run_is_labelled_research_testing_and_never_clinical_or_gpu_validated(self):
        for key in ("enformer", "borzoi"):
            out = assess_model(key, NO_GPU_16GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True)
            self.assertTrue(out.supported, key)
            self.assertEqual(out.device, "cpu")
            self.assertEqual(out.execution_class, "cpu_research_testing")
            self.assertFalse(out.clinical_use_eligible)
            self.assertFalse(out.gpu_validated)
            self.assertIn("research/testing", out.reason)
            self.assertIn("not GPU validation", out.reason)

    def test_cpu_without_the_explicit_opt_in_does_not_run(self):
        for key in ("enformer", "borzoi"):
            out = assess_model(key, NO_GPU_16GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=False)
            self.assertFalse(out.supported, key)
            self.assertIsNone(out.execution_class)
            self.assertEqual(out.blocker, "cpu_opt_in")

    def test_gpu_capability_is_still_not_clinical_eligibility(self):
        out = assess_model("enformer", A100, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=False)
        self.assertTrue(out.supported)
        self.assertEqual(out.execution_class, "gpu")
        self.assertFalse(out.clinical_use_eligible)
        self.assertFalse(out.gpu_validated)

    def test_no_model_is_ever_reported_clinically_eligible(self):
        for hw in (NO_GPU_16GB, NO_GPU_4GB, T4, A100):
            for out in assess_all(hw, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True).values():
                self.assertFalse(out.clinical_use_eligible)
                self.assertFalse(out.gpu_validated)

    def test_evo2_has_no_cpu_path_and_nothing_is_substituted(self):
        out = assess_model("evo2", NO_GPU_16GB, enabled=True, package_present=ALL_PRESENT, cpu_opt_in=True)
        self.assertFalse(out.supported)
        self.assertEqual(out.model, "evo2")
        self.assertIsNone(out.execution_class)
