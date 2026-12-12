"""Explicit inputs shared by MR scientific calculations and CAD delivery."""

from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping


@dataclass(frozen=True)
class MrOperatingPointRequest:
    """Run an MR author or continue its sealed calculation in the same Store.

    Submit the same author again to resume at its last qualified workpoint.
    A changed author identifies a separate calculation. A saved workpoint ID
    can also select its original author and engineering limits.
    """

    assembly_asset_id: str | None = None
    conditions_asset_id: str | None = None
    resume: str | None = None
    oa: Mapping | None = None
    mirror_field: Mapping | None = None
    mirror_fit: Mapping | None = None
    transport: Mapping | None = None
    prism_fit: Mapping | None = None
    stripe_maximum_trials: int | None = None
    detector_fit: Mapping | None = None

    def __post_init__(self):
        if (self.assembly_asset_id is None) != (self.conditions_asset_id is None):
            raise ValueError("MR design requires both assembly and conditions assets")
        if self.resume is None and self.assembly_asset_id is None:
            raise ValueError("a new MR operating point requires a design")


@dataclass(frozen=True)
class MirrorFamilyRequest:
    contract: Path


@dataclass(frozen=True)
class ExactKOperatingPointRequest:
    mirror_manifest: Path
    contract: Path | None = None



@dataclass(frozen=True)
class MirrorResponseBasisRequest:
    request: Path
    sampling_plan: Path
    members: Mapping[str, Path] | None = None


@dataclass(frozen=True)
class SampledMirrorVoltageScreenRequest:
    response_manifest: Path
    workers: int = 4

    def __post_init__(self) -> None:
        if type(self.workers) is not int or self.workers < 1:
            raise ValueError("Mirror screen workers must be a positive integer")


@dataclass(frozen=True)
class MirrorNativeDiagnosticsRequest:
    response_manifest: Path
    voltage_proposal: Path
    prepared_field_manifest: Path | None = None

@dataclass(frozen=True)
class StripeOperatingSeedRequest:
    mirror_manifest: Path | None = None
    exact_k_manifest: Path | None = None
    fixed_grid_manifest: Path | None = None
    existing_seed_manifest: Path | None = None
    accelerator_contract: Path | None = None
    accelerator_geometry_profile_id: str | None = None
    contract: Path | None = None


def read_stripe_seed_request(path: Path) -> StripeOperatingSeedRequest:
    """Materialize one explicit Stripe author for public and managed submission."""
    from msplatform.io.strict_json import load_json_object

    inputs = load_json_object(path)
    try:
        for name in ("mirror_manifest", "exact_k_manifest", "fixed_grid_manifest",
                     "existing_seed_manifest", "accelerator_contract", "contract"):
            if inputs.get(name) is not None:
                inputs[name] = Path(inputs[name])
        return StripeOperatingSeedRequest(**inputs)
    except TypeError as error:
        raise ValueError(f"invalid inputs for mr-stripe-seed: {error}") from error


@dataclass(frozen=True)
class FixedGridVoltageCorrectionRequest:
    coarse_refinement_run: Path
    fixed_grid_run: Path
    native_l1_run: Path | None = None
    gamma_gradient_source_run: Path | None = None
    source_correction_run: Path | None = None
    secant_fixed_grid_run: Path | None = None


@dataclass(frozen=True)
class TimestepConvergenceRequest:
    run_manifests: tuple[Path, Path, Path]


@dataclass(frozen=True)
class BunchPulseScheduleRequest:
    bunch_source_manifest: Path
    static_pilot_manifest: Path
    pilot_trial_receipt: Path
    pilot_log: Path
    guard_us: float
    pulse_off_time_us: float | None = None


@dataclass(frozen=True)
class MrNativeFamilyRequest:
    response_bank_manifest: Mapping
