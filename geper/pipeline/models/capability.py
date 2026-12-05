"""
Hardware / dependency capability detection for GEPER's heavy AI models.

Question this module answers, per model, WITHOUT loading any weights:
"can THIS environment run this model, and if not, exactly why not?"

It exists because the run-level `model_checkpoints` status used to
carry only vague reasons for the heavy models ("No result produced for
this variant.", "Not available in this environment (missing optional
dependency, or -- for Evo2 -- unsupported hardware)."). The real
cause -- no CUDA GPU, too little RAM, a GPU older than the kernel
floor, a missing pip package, CPU inference not opted in -- is knowable
up front and is reported here as structured data:

    ModelCapability(model, supported, device, reason, min_vram_gb,
                    min_ram_gb, requires_gpu, missing_dependency,
                    missing_weights, ...)

Design rules (do not weaken):
  * Pure detection. No weights are loaded, nothing is downloaded, and
    no inference runs here. A capability is a statement about the
    ENVIRONMENT, never about a model output.
  * No silent substitution. `supported=False` means the model is NOT
    run; callers must report it as skipped/disabled with `reason`,
    never replace it with another model.
  * CPU inference for Enformer/Borzoi is OPT-IN (env var
    ``GEPER_ALLOW_CPU_LARGE_MODELS=1``) -- see `CPU_OPT_IN_ENV` and
    MODEL_HARDWARE_REQUIREMENTS.md for the measured cost.
  * Hardware is read through `HardwareProbe`, which tests may construct
    by hand. Such tests prove the DECISION LOGIC only; they are not
    evidence that any model ran on that hardware.

The numeric requirements in `MODEL_REQUIREMENTS` carry a `basis` field
that says whether each figure is `measured` (by this repo, on the
recorded host), `documented` (taken from the model's own docs/card) or
`estimate` (derived, unverified). Treat `estimate` as planning figures.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Mapping, Optional, Tuple

#: Environment variable that opts in to CPU inference for models whose
#: `cpu_policy` is "opt_in" (Enformer, Borzoi).
CPU_OPT_IN_ENV = "GEPER_ALLOW_CPU_LARGE_MODELS"

#: Disables ONLY the RAM check (not the GPU / CPU-opt-in checks). For hosts where the readable memory figure is known
#: to be wrong (e.g. an unusual container runtime), and for the test-suite, whose model tests run on mocked weights.
SKIP_RAM_PREFLIGHT_ENV = "GEPER_SKIP_RAM_PREFLIGHT"

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def ram_preflight_skipped(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(SKIP_RAM_PREFLIGHT_ENV, "")).strip().lower() in _TRUTHY


def cpu_opt_in_enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """True only for an explicit 1/true/yes/on; unset, empty or anything else is off."""
    env = os.environ if environ is None else environ
    return str(env.get(CPU_OPT_IN_ENV, "")).strip().lower() in _TRUTHY


# ---------------------------------------------------------------------------
# Hardware probe
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HardwareProbe:
    """What the host offers. `source` is "detected" for `detect_hardware()`
    and "injected" for anything a test built by hand."""

    cuda_available: bool = False
    gpu_name: Optional[str] = None
    compute_capability: Optional[Tuple[int, int]] = None
    vram_gb: Optional[float] = None
    ram_total_gb: Optional[float] = None
    ram_available_gb: Optional[float] = None
    disk_free_gb: Optional[float] = None
    torch_version: Optional[str] = None
    source: str = "detected"

    def as_dict(self) -> Dict[str, object]:
        return asdict(self)


def _cgroup_memory_limit_gb() -> Optional[float]:
    """The container (cgroup v2 / v1) memory limit in GiB, or None when unlimited/unreadable.
    /proc/meminfo reports the HOST's memory, which overstates what a container may use."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(path, encoding="ascii") as fh:
                raw = fh.read().strip()
        except OSError:
            continue
        if not raw or raw == "max":
            return None
        try:
            limit = int(raw)
        except ValueError:
            return None
        if limit >= 1 << 60:  # cgroup v1 "unlimited" sentinel
            return None
        return round(limit / (1024**3), 2)
    return None


def _read_meminfo_gb() -> Tuple[Optional[float], Optional[float]]:
    """(total, available) RAM in GiB: /proc/meminfo, capped by any cgroup limit. (None, None) if unreadable."""
    try:
        values: Dict[str, int] = {}
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                name, _, rest = line.partition(":")
                values[name] = int(rest.split()[0])  # kB
        total = values["MemTotal"] / (1024**2)
        available = values.get("MemAvailable", values.get("MemFree", 0)) / (1024**2)
    except (OSError, KeyError, ValueError, IndexError):
        return None, None
    limit = _cgroup_memory_limit_gb()
    if limit is not None:
        total = min(total, limit)
        available = min(available, limit)
    return round(total, 2), round(available, 2)


def detect_hardware(cache_dir: Optional[str] = None) -> HardwareProbe:
    """Probe the real host. Never raises: an unreadable quantity is `None`
    (unknown), and an unknown quantity is never treated as sufficient OR
    insufficient by `assess_model` -- it is reported as unverified."""
    cuda = False
    name = None
    capability = None
    vram = None
    torch_version = None
    try:
        import torch  # local import: keeps this module importable without torch

        torch_version = getattr(torch, "__version__", None)
        if torch.cuda.is_available():
            cuda = True
            name = torch.cuda.get_device_name(0)
            capability = tuple(torch.cuda.get_device_capability(0))
            vram = round(torch.cuda.get_device_properties(0).total_memory / (1024**3), 2)
    except Exception:  # noqa: BLE001 - a broken torch install must not break capability reporting
        cuda = False

    total, available = _read_meminfo_gb()

    disk_free = None
    probe_path = cache_dir or os.environ.get("GEPER_CACHE_DIR") or os.getcwd()
    while probe_path and not os.path.exists(probe_path):
        parent = os.path.dirname(probe_path)
        if parent == probe_path:
            break
        probe_path = parent
    try:
        disk_free = round(shutil.disk_usage(probe_path).free / (1024**3), 2)
    except OSError:
        disk_free = None

    return HardwareProbe(
        cuda_available=cuda,
        gpu_name=name,
        compute_capability=capability,  # type: ignore[arg-type]
        vram_gb=vram,
        ram_total_gb=total,
        ram_available_gb=available,
        disk_free_gb=disk_free,
        torch_version=torch_version,
        source="detected",
    )


# ---------------------------------------------------------------------------
# Per-model requirements
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelRequirements:
    key: str
    display_name: str
    requires_gpu: bool
    #: "never": no CPU path exists. "opt_in": CPU works but only when
    #: `GEPER_ALLOW_CPU_LARGE_MODELS=1`. "default": CPU is the normal path.
    cpu_policy: str
    min_vram_gb: Optional[float]
    #: RAM needed to run on CPU (or to stage weights for a GPU run).
    min_ram_gb: float
    min_disk_gb: float
    min_compute_capability: Optional[Tuple[int, int]] = None
    #: Only enforce `min_vram_gb` when it is a documented/measured figure; an estimate is advisory (noted, not blocking).
    enforce_vram: bool = False
    #: (pip distribution name, import name) pairs that must be importable.
    packages: Tuple[Tuple[str, str], ...] = ()
    #: Per-model on/off switch (attribute of CONFIG.splicing), if any.
    config_flag: Optional[str] = None
    config_env: Optional[str] = None
    weights_note: str = ""
    #: measured | documented | estimate -- per figure group.
    basis: str = "estimate"
    sources: Tuple[str, ...] = ()


MODEL_REQUIREMENTS: Dict[str, ModelRequirements] = {
    "evo2": ModelRequirements(
        key="evo2",
        display_name="Evo2",
        requires_gpu=True,
        cpu_policy="never",
        # evo2_7b_base weights are 13.0 GB (bf16 .pt, HF API, 2026-12-03); Arc Institute states no VRAM
        # figure for the 7B models. 24 GB is a planning ESTIMATE (13 GB weights + activations), not a
        # documented or measured minimum.
        min_vram_gb=24.0,
        min_ram_gb=32.0,
        min_disk_gb=14.0,
        min_compute_capability=(8, 0),
        packages=(("evo2", "evo2"),),
        weights_note="arcinstitute/evo2_7b_base: evo2_7b_base.pt, 13.0 GB (pinned revision 074097e9...)",
        basis="documented (compute capability, FP8 note); estimate (VRAM/RAM)",
        sources=(
            "https://github.com/ArcInstitute/evo2#requirements",
            "https://huggingface.co/arcinstitute/evo2_7b_base",
            "https://github.com/Dao-AILab/flash-attention (Ampere/Ada/Hopper only)",
        ),
    ),
    "enformer": ModelRequirements(
        key="enformer",
        display_name="Enformer",
        requires_gpu=False,
        cpu_policy="opt_in",
        min_vram_gb=None,
        min_ram_gb=8.0,
        min_disk_gb=1.5,
        packages=(("enformer-pytorch", "enformer_pytorch"),),
        config_flag="ENABLE_ENFORMER",
        config_env="GEPER_ENABLE_ENFORMER",
        weights_note="EleutherAI/enformer-official-rough: pytorch_model.bin, 1.0 GB (pinned revision affe5713...)",
        basis="measured on CPU 2026-12-03: 5.6 GB peak RSS, 58 s per ref/alt pair, 4 cores; GPU VRAM not measured",
        sources=(
            "https://huggingface.co/EleutherAI/enformer-official-rough",
            "https://github.com/lucidrains/enformer-pytorch",
            "https://www.nature.com/articles/s41592-021-01252-x",
        ),
    ),
    "borzoi": ModelRequirements(
        key="borzoi",
        display_name="Borzoi",
        requires_gpu=False,
        cpu_policy="opt_in",
        min_vram_gb=None,
        min_ram_gb=6.0,
        min_disk_gb=1.2,
        packages=(("borzoi-pytorch", "borzoi_pytorch"),),
        config_flag="ENABLE_BORZOI",
        config_env="GEPER_ENABLE_BORZOI",
        weights_note="johahi/borzoi-replicate-0: model.safetensors, 0.74 GB (pinned revision 521db103...)",
        basis="measured on CPU 2026-12-03: 4.3 GB peak RSS, 75 s per ref/alt pair, 4 cores; GPU VRAM not measured",
        sources=(
            "https://huggingface.co/johahi/borzoi-replicate-0",
            "https://github.com/johahi/borzoi-pytorch",
            "https://www.nature.com/articles/s41588-024-02053-6",
        ),
    ),
    "splicebert": ModelRequirements(
        key="splicebert",
        display_name="SpliceBERT",
        requires_gpu=False,
        cpu_policy="default",
        min_vram_gb=None,
        min_ram_gb=2.0,
        min_disk_gb=1.0,
        packages=(("transformers", "transformers"),),
        config_flag="ENABLE_SPLICEBERT",
        config_env="GEPER_ENABLE_SPLICEBERT",
        weights_note="Zenodo record 7995778 (models.tar.gz), checkpoint SpliceBERT.1024nt",
        basis="measured on CPU 2026-12-03: 0.55 GB peak RSS, 7.7 s per ref/alt pair (1000 nt)",
        sources=("https://github.com/biomed-AI/SpliceBERT", "https://doi.org/10.5281/zenodo.7995778"),
    ),
    "spliceformer": ModelRequirements(
        key="spliceformer",
        display_name="SpliceFormer",
        requires_gpu=False,
        cpu_policy="default",
        min_vram_gb=None,
        min_ram_gb=2.0,
        min_disk_gb=0.5,
        packages=(("einops", "einops"),),
        config_flag="ENABLE_SPLICEFORMER",
        config_env="GEPER_ENABLE_SPLICEFORMER",
        weights_note="vendored architecture; checkpoint transformer_encoder_40k_171022_0 fetched from the pinned upstream commit",
        basis="measured on CPU 2026-12-03: 0.50 GB peak RSS, 3.4 s per ref/alt pair (10 kb)",
        sources=("https://github.com/benniatli/Spliceformer",),
    ),
}


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

# Maps onto pipeline/models/status.py. Every capability blocker describes the
# ENVIRONMENT (no GPU, too little RAM, missing package, opt-in absent), which holds
# for every variant of a run -- that is DISABLED ("not available in this
# environment/configuration at all"), never SKIPPED ("available, not applicable
# to this variant").
STATUS_DISABLED = "disabled"


@dataclass(frozen=True)
class ModelCapability:
    model: str
    supported: bool
    #: "cuda" / "cpu" when supported; None when not.
    device: Optional[str]
    reason: str
    min_vram_gb: Optional[float]
    min_ram_gb: float
    requires_gpu: bool
    missing_dependency: Optional[str] = None
    missing_weights: Optional[str] = None
    #: Which `model_checkpoints` status an unsupported model maps to.
    status_hint: Optional[str] = None
    #: Short machine-readable cause: enabled|dependency|gpu|gpu_arch|cpu_opt_in|ram|disk.
    blocker: Optional[str] = None
    cpu_policy: str = "default"
    hardware_source: str = "detected"
    notes: List[str] = field(default_factory=list)
    #: TECHNICAL execution capability only. `execution_class` is "gpu" (CUDA device), "cpu_research_testing" (CPU: a
    #: research/testing capability behind the explicit opt-in where one applies) or None (cannot run). It says nothing about
    #: clinical use.
    execution_class: Optional[str] = None
    #: Clinical-use eligibility is a SEPARATE question from whether a model can execute, and nothing in this repository
    #: establishes it for any model: always False here. A CPU run is never GPU validation (`gpu_validated` is always False:
    #: no GPU measurement or validation exists in this repository) and never clinical validation.
    clinical_use_eligible: bool = False
    gpu_validated: bool = False

    def as_dict(self) -> Dict[str, object]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Assessment
# ---------------------------------------------------------------------------


def _default_package_present(import_name: str) -> bool:
    try:
        return importlib.util.find_spec(import_name) is not None
    except (ImportError, ValueError):
        return False


def _default_enabled(req: ModelRequirements) -> bool:
    if req.config_flag is None:
        return True
    try:
        from config import CONFIG

        return bool(getattr(CONFIG.splicing, req.config_flag))
    except Exception:  # noqa: BLE001
        return True


def assess_model(
    key: str,
    hardware: Optional[HardwareProbe] = None,
    *,
    cpu_opt_in: Optional[bool] = None,
    enabled: Optional[bool] = None,
    package_present: Optional[Callable[[str], bool]] = None,
    weights_cached: Optional[bool] = None,
) -> ModelCapability:
    """
    Decide whether `key` can run on `hardware` (default: the real host).

    Check order, first failure wins, and each failure names its real cause:
      1. explicitly disabled by configuration     -> DISABLED
      2. required pip package not importable      -> DISABLED (missing_dependency)
      3. GPU required but none / GPU too old      -> DISABLED
      4. CPU path exists but not opted in         -> DISABLED (cpu_opt_in)
      5. not enough RAM / disk for a CPU run      -> DISABLED (resource limit)
    Unknown quantities (None) are never counted as a failure; they are
    noted in `notes` as unverified.
    """
    if key not in MODEL_REQUIREMENTS:
        raise KeyError(f"No capability requirements defined for model '{key}'. Known: {sorted(MODEL_REQUIREMENTS)}")
    req = MODEL_REQUIREMENTS[key]
    hw = hardware if hardware is not None else detect_hardware()
    opt_in = cpu_opt_in_enabled() if cpu_opt_in is None else cpu_opt_in
    is_enabled = _default_enabled(req) if enabled is None else enabled
    present = package_present or _default_package_present

    def result(supported: bool, device, reason: str, **kw) -> ModelCapability:
        return ModelCapability(
            model=key,
            supported=supported,
            device=device,
            reason=reason,
            min_vram_gb=req.min_vram_gb,
            min_ram_gb=req.min_ram_gb,
            requires_gpu=req.requires_gpu,
            cpu_policy=req.cpu_policy,
            hardware_source=hw.source,
            notes=kw.pop("notes", []),
            **kw,
        )

    if not is_enabled:
        env = f" (set {req.config_env}=true to enable)" if req.config_env else ""
        return result(
            False,
            None,
            f"{req.display_name} is disabled by configuration{env}.",
            status_hint=STATUS_DISABLED,
            blocker="enabled",
        )

    absent = [(pip_name, import_name) for pip_name, import_name in req.packages if not present(import_name)]
    if absent and req.requires_gpu and not hw.cuda_available:
        # The GPU is the more fundamental blocker (installing the package would not help), so name it first, but keep
        # the missing dependency on the record too.
        pip_name, import_name = absent[0]
        return result(
            False,
            None,
            f"{req.display_name} requires a CUDA GPU and none was detected (torch.cuda.is_available() is False; "
            f"it has no CPU inference path). The '{pip_name}' package is also not installed.",
            missing_dependency=pip_name,
            status_hint=STATUS_DISABLED,
            blocker="gpu",
        )
    if absent:
        pip_name, import_name = absent[0]
        return result(
            False,
            None,
            f"required package '{pip_name}' is not installed (cannot import '{import_name}').",
            missing_dependency=pip_name,
            status_hint=STATUS_DISABLED,
            blocker="dependency",
        )

    notes: List[str] = []
    missing_weights = None
    if weights_cached is False:
        missing_weights = req.weights_note
        notes.append("weights are not in the local cache; they will be downloaded on first load (network required)")

    if req.requires_gpu:
        if not hw.cuda_available:
            return result(
                False,
                None,
                f"{req.display_name} requires a CUDA GPU and none was detected "
                f"(torch.cuda.is_available() is False; it has no CPU inference path).",
                missing_weights=missing_weights,
                status_hint=STATUS_DISABLED,
                blocker="gpu",
                notes=notes,
            )
        if req.min_compute_capability and hw.compute_capability and hw.compute_capability < req.min_compute_capability:
            need = ".".join(map(str, req.min_compute_capability))
            have = ".".join(map(str, hw.compute_capability))
            return result(
                False,
                None,
                f"GPU {hw.gpu_name or '?'} has compute capability {have}, below the {need} "
                f"(Ampere or newer) that {req.display_name}'s FlashAttention-2 kernels require.",
                missing_weights=missing_weights,
                status_hint=STATUS_DISABLED,
                blocker="gpu_arch",
                notes=notes,
            )
        if req.min_vram_gb and hw.vram_gb is not None and hw.vram_gb < req.min_vram_gb and not req.enforce_vram:
            notes.append(
                f"GPU has {hw.vram_gb:.1f} GB VRAM, below the ~{req.min_vram_gb:.0f} GB planning estimate "
                "for this model (estimate, not enforced; an out-of-memory error will be reported as such)"
            )
        if req.min_vram_gb and hw.vram_gb is not None and hw.vram_gb < req.min_vram_gb and req.enforce_vram:
            return result(
                False,
                None,
                f"GPU has {hw.vram_gb:.1f} GB VRAM; {req.display_name} needs about {req.min_vram_gb:.0f} GB "
                f"({req.basis}).",
                missing_weights=missing_weights,
                status_hint=STATUS_DISABLED,
                blocker="vram",
                notes=notes,
            )
        if hw.vram_gb is None:
            notes.append("VRAM could not be read; sufficiency unverified")
        return result(
            True,
            "cuda",
            f"CUDA GPU {hw.gpu_name or ''} meets the requirements.".replace("  ", " "),
            missing_weights=missing_weights,
            notes=notes,
        )

    # Models with a CPU path.
    device = "cuda" if hw.cuda_available else "cpu"
    if device == "cpu" and req.cpu_policy == "opt_in" and not opt_in:
        return result(
            False,
            None,
            f"no CUDA GPU detected and CPU inference for {req.display_name} is not enabled: a single "
            f"variant needs about {req.min_ram_gb:.0f} GB RAM and 1-2 minutes of CPU time ({req.basis}; see "
            f"MODEL_HARDWARE_REQUIREMENTS.md). Set {CPU_OPT_IN_ENV}=1 to run it on CPU anyway.",
            missing_weights=missing_weights,
            status_hint=STATUS_DISABLED,
            blocker="cpu_opt_in",
            notes=notes,
        )
    if device == "cpu":
        if not ram_preflight_skipped() and hw.ram_available_gb is not None and hw.ram_available_gb < req.min_ram_gb:
            return result(
                False,
                None,
                f"only {hw.ram_available_gb:.1f} GB RAM available; CPU inference for {req.display_name} "
                f"needs about {req.min_ram_gb:.0f} GB.",
                missing_weights=missing_weights,
                status_hint=STATUS_DISABLED,
                blocker="ram",
                notes=notes,
            )
        if hw.ram_available_gb is None:
            notes.append("available RAM could not be read; sufficiency unverified")
    if missing_weights and hw.disk_free_gb is not None and hw.disk_free_gb < req.min_disk_gb:
        return result(
            False,
            None,
            f"only {hw.disk_free_gb:.1f} GB free disk; {req.display_name} weights need about {req.min_disk_gb:.1f} GB.",
            missing_weights=missing_weights,
            status_hint=STATUS_DISABLED,
            blocker="disk",
            notes=notes,
        )
    why = (
        "CUDA GPU available (technical capability only; not a clinical-use determination)"
        if device == "cuda"
        else "CPU execution: research/testing capability only -- not GPU validation and not clinical-use eligibility"
    )
    return result(
        True,
        device,
        why,
        missing_weights=missing_weights,
        notes=notes,
        execution_class="gpu" if device == "cuda" else "cpu_research_testing",
    )


def assess_all(hardware: Optional[HardwareProbe] = None, **kwargs) -> Dict[str, ModelCapability]:
    hw = hardware if hardware is not None else detect_hardware()
    return {key: assess_model(key, hw, **kwargs) for key in MODEL_REQUIREMENTS}


# ---------------------------------------------------------------------------
# Hooks used by the plugins / status layer
# ---------------------------------------------------------------------------


class ModelResourceError(RuntimeError):
    """The environment cannot run the model (a capability or out-of-memory
    condition, not a bug). Carries the user-facing reason verbatim."""


def resource_blocker(key: str, hardware: Optional[HardwareProbe] = None) -> Optional[str]:
    """The hardware-driven reason `key` must not run right now, else None.

    Deliberately ignores the enable flag and package presence: those are
    already enforced by each plugin's own `is_available()`. This only adds
    the GPU / CPU-opt-in / RAM / disk checks."""
    cap = assess_model(key, hardware, enabled=True, package_present=lambda _name: True, weights_cached=True)
    return None if cap.supported else cap.reason


def is_out_of_memory(exc: BaseException) -> bool:
    """True for a torch/CUDA/host out-of-memory error. Matches by type name
    and message so it works without importing torch."""
    if isinstance(exc, MemoryError):
        return True
    name = type(exc).__name__
    if name in {"OutOfMemoryError", "MemoryError"}:
        return True
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "out of memory",
            "cuda error: out of memory",
            "defaultcpuallocator: can't allocate memory",
            "can't allocate memory",
            "cannot allocate memory",
        )
    )


def oom_reason(model_key: str, exc: BaseException) -> str:
    req = MODEL_REQUIREMENTS.get(model_key)
    need = f" (needs about {req.min_ram_gb:.0f} GB RAM on CPU)" if req else ""
    return f"out of memory while running {model_key}{need}: {type(exc).__name__}"


def capability_report(hardware: Optional[HardwareProbe] = None) -> Dict[str, object]:
    """JSON-serialisable snapshot (hardware + every model's capability)."""
    hw = hardware if hardware is not None else detect_hardware()
    return {
        "hardware": hw.as_dict(),
        "cpu_opt_in": cpu_opt_in_enabled(),
        "models": {key: cap.as_dict() for key, cap in assess_all(hw).items()},
    }


if __name__ == "__main__":  # pragma: no cover - manual diagnostic: python -m pipeline.models.capability
    import json

    print(json.dumps(capability_report(), indent=2, default=str))
