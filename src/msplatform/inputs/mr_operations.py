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

    Mirror, P2, Stripe and TE1 each default to one trial and no acceptance criterion.
    For an explicit fit to a stopped regional response, mirror_field may specify
    reuse_response_run (the exact native run ID), with the current controls and
    x/z sampling grids. This does not reuse the producer's OA particles.
      For a steady, reuse-only flight supply transport.reuse_fields with
      first_prism and stripe_focus phase-to-manifest records and collision_sha256.
      Pin prism_fit.reuse_family by cache_key and generation_sha256. TE1 uses
      the recorded Stripe fields at coordinate zero. A miss cannot build fields.
    Request a larger trial budget or a qualification criterion explicitly.
    start_from requires the preceding published stage; stop_after sets the last stage.
    Neither changes the author or its scientific settings.
    Detector observation without qualification uses detector_fit with
    te1_coordinate, half_span_mm and an explicit incident_plane_offset_mm
    within the verified vacuum gap, but no slope limit.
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
    stripe_maximum_corrections: int | None = None
    stripe_acceptance_tolerances: Mapping | None = None
    stop_after: str | None = None
    start_from: str | None = None

    def __post_init__(self):
        if (self.assembly_asset_id is None) != (self.conditions_asset_id is None):
            raise ValueError("MR design requires both assembly and conditions assets")
        if self.resume is None and self.assembly_asset_id is None:
            raise ValueError("a new MR operating point requires a design")
        trials = self.stripe_maximum_trials
        if trials is not None and (type(trials) is not int or trials < 1):
            raise ValueError("Stripe trial budget must be a positive integer")
        cap = self.stripe_maximum_corrections
        if cap is not None and (type(cap) is not int or cap < 0):
            raise ValueError("Stripe maximum corrections must be a nonnegative integer")
        if self.stripe_acceptance_tolerances is not None:
            import math
            limits = self.stripe_acceptance_tolerances
            names = {"Stripe_slow_turn_y_minus_L_mm", "Stripe_target_phase_y_minus_origin_mm"}
            if (not isinstance(limits, Mapping) or set(limits) != names
                    or any(type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0
                           for limit in limits.values())):
                raise ValueError("Stripe acceptance requires two positive finite tolerances in mm")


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
