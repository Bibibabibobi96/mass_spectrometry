"""Submit independent MR scientific operations without a study container."""

from __future__ import annotations

from contextlib import ExitStack
from importlib.resources import files
import math
from pathlib import Path
from typing import TYPE_CHECKING

from msplatform.execution.stage_sources import guard_source_output, guard_source_output_path
from msplatform.applications._mr_action import (
    hold_sources,
    submit_action,
)

if TYPE_CHECKING:
    from msplatform.inputs.mr_operations import (
        MirrorFamilyRequest,
        ExactKOperatingPointRequest,
        StripeOperatingSeedRequest,
        FixedGridVoltageCorrectionRequest,
        TimestepConvergenceRequest,
        BunchPulseScheduleRequest,
    )


def _contract(value: Path | None) -> Path:
    return Path(
        value or str(files("msplatform.components.multi_reflection_tof").joinpath("config", "mr_physical_model_v2.json"))
    ).resolve(strict=True)


def _submit(action, mode, suffix, arguments, records, execution, *, scipy=False, script=None):
    if script is None:
        script = Path(str(files('msplatform.applications').joinpath('resources', action + '_action.ps1')))
    return submit_action(
        action=action,
        mode=mode,
        suffix=suffix,
        software=["Python 3.11", "SciPy"] if scipy else ["Python 3.11"],
        arguments=arguments,
        source_records=records,
        owner_source=Path(__file__),
        script=script,
        **execution,
    )


def mirror_family(request: MirrorFamilyRequest, **execution):
    if request.contract is None:
        raise ValueError("Mirror family requires an explicit physical contract")
    contract = _contract(request.contract)
    with ExitStack() as guards:
        records = hold_sources(guards, [contract])
        return _submit(
            "mirror_family",
            "analytic_mirror_family",
            "mirror-l0-l1-family",
            dict(ContractPath=str(contract)),
            records,
            execution,
            scipy=True,
            script=Path(str(files('msplatform.applications').joinpath('resources/mr_mirror_geometry_action.ps1'))),
        )


def exact_k_operating_point(request: ExactKOperatingPointRequest, **execution):
    contract = _contract(request.contract)
    mirror = Path(request.mirror_manifest).resolve(strict=True)
    with ExitStack() as guards:
        records = hold_sources(guards, [contract, mirror])
        return _submit(
            "mirror_exact_k_operating_point",
            "analytic_mirror_exact_k_operating_point",
            "mirror-exact-k-operating-point",
            dict(ContractPath=str(contract), MirrorRunManifest=str(mirror)),
            records,
            execution,
            scipy=True,
        )


def stripe_operating_seed(request: StripeOperatingSeedRequest, **execution):
    sources = [
        (
            "MirrorRunManifest",
            request.mirror_manifest,
            "dual_stripe_paper_theory_instance_seed",
            "dual-stripe-operating-seed",
        ),
        (
            "ExactKRunManifest",
            request.exact_k_manifest,
            "dual_stripe_exact_k_downstream_seed",
            "dual-stripe-exact-k-operating-seed",
        ),
        (
            "FixedGridRunManifest",
            request.fixed_grid_manifest,
            "dual_stripe_fixed_grid_native_downstream_seed",
            "dual-stripe-fixed-grid-operating-seed",
        ),
        (
            "ExistingOperatingSeedManifest",
            request.existing_seed_manifest,
            "fixed_stripe_parameter_authority",
            "fixed-stripe-parameter-authority",
        ),
    ]
    selected = [item for item in sources if item[1] is not None]
    if len(selected) != 1:
        raise ValueError("Stripe seed requires exactly one scientific source")
    name, source, mode, suffix = selected[0]
    arguments = {name: str(Path(source).resolve(strict=True))}
    paths = [Path(source)]
    if request.existing_seed_manifest is None:
        if request.accelerator_contract is None or not request.accelerator_geometry_profile_id:
            raise ValueError("Geometry construction requires explicit OA component contract and profile ID")
        contract = _contract(request.contract)
        accelerator = Path(request.accelerator_contract).resolve(strict=True)
        arguments.update(
            ContractPath=str(contract),
            AcceleratorComponentContractPath=str(accelerator),
            AcceleratorGeometryProfileId=request.accelerator_geometry_profile_id,
        )
        paths.extend([contract, accelerator])
    with ExitStack() as guards:
        records = hold_sources(guards, paths)
        return _submit("dual_stripe_operating_seed", mode, suffix, arguments, records, execution, scipy=True)


def fixed_grid_voltage_correction(request: FixedGridVoltageCorrectionRequest, **execution):
    if bool(request.source_correction_run) != bool(request.secant_fixed_grid_run):
        raise ValueError("Fixed-grid source correction and secant runs must be supplied together")
    if request.source_correction_run and request.gamma_gradient_source_run:
        raise ValueError("Fixed-grid secant and one-point gradient sources are mutually exclusive")
    arguments = {
        name: str(Path(value).resolve(strict=True))
        for name, value in (
            ("CoarseRefinementRunPath", request.coarse_refinement_run),
            ("FixedGridRunPath", request.fixed_grid_run),
            ("NativeL1RunPath", request.native_l1_run),
            ("GammaGradientSourceRunPath", request.gamma_gradient_source_run),
            ("SourceCorrectionRunPath", request.source_correction_run),
            ("SecantFixedGridRunPath", request.secant_fixed_grid_run),
        )
        if value is not None
    }
    with ExitStack() as guards:
        records = hold_sources(guards, [Path(value) for value in arguments.values()])
        selections = {
            "CoarseRefinementRunPath": (
                "results/real_3d_mirror_l1_continuous_refinement.json",
                "inputs/real_3d_mirror_l0_voltage_family.json",
                "inputs/real_3d_mirror_axis_response_basis.csv",
                "inputs/real_3d_mirror_l1_response_basis.csv",
                "inputs/mirror_l1_response_sampling_plan.json",
            ),
            "FixedGridRunPath": (
                "results/mirror_period_probe_contract.json",
                "results/mirror_real_field_period_comparison.json",
                "results/fixed_operating_field_l1.json",
                "inputs/simion_candidate_two_zone.json",
            ),
            "NativeL1RunPath": (
                "results/native_transverse_l1.json",
                "results/native_transverse_l1_probe_contract.json",
            ),
            "GammaGradientSourceRunPath": ("results/fixed_grid_multifidelity_voltage_correction.json",),
            "SourceCorrectionRunPath": ("results/fixed_grid_multifidelity_voltage_correction.json",),
            "SecantFixedGridRunPath": (
                "results/fixed_grid_voltage_point.json",
                "results/mirror_period_probe_contract.json",
                "results/mirror_real_field_period_comparison.json",
                "results/fixed_operating_field_l1.json",
                "inputs/simion_candidate_two_zone.json",
            ),
        }
        for name, relatives in selections.items():
            if name not in arguments:
                continue
            manifest = Path(arguments[name]) / "run_manifest.json"
            for relative in relatives:
                records.append(guard_source_output(guards, manifest, relative))
            if name == "SecantFixedGridRunPath":
                for relative in (
                    "results/native_transverse_l1.json",
                    "results/native_transverse_l1_probe_contract.json",
                ):
                    if (manifest.parent / relative).is_file():
                        records.append(guard_source_output(guards, manifest, relative))
        return _submit(
            "mirror_fixed_grid_voltage_correction",
            "fixed_grid_multifidelity_voltage_correction",
            "mrtof-fixed-grid-voltage-correction",
            arguments,
            records,
            execution,
        )


def timestep_convergence(request: TimestepConvergenceRequest, **execution):
    manifests = tuple(Path(value).resolve(strict=True) for value in request.run_manifests)
    if len(manifests) != 3 or len(set(manifests)) != 3:
        raise ValueError("Single-centre convergence requires three distinct source manifests")
    with ExitStack() as guards:
        records = hold_sources(guards, manifests)
        for manifest in manifests:
            for relative in (
                "summary.json",
                "results/two_prism_trial_materialization.json",
                "results/two_prism_trial_observation.json",
                "logs/native_two_prism_flight.log",
            ):
                records.append(guard_source_output(guards, manifest, relative))
        return _submit(
            "single_center_timestep_convergence",
            "single_center_timestep_convergence",
            "mrtof-single-center-timestep-convergence",
            dict(RunManifestPaths=list(map(str, manifests))),
            records,
            execution,
        )


def bunch_pulse_schedule(request: BunchPulseScheduleRequest, **execution):
    if (
        isinstance(request.guard_us, bool)
        or not isinstance(request.guard_us, (int, float))
        or not math.isfinite(request.guard_us)
        or request.guard_us < 0
    ):
        raise ValueError("Bunch pulse guard_us must be a finite nonnegative number")
    off = request.pulse_off_time_us
    if off is not None and (isinstance(off, bool) or not isinstance(off, (int, float)) or not math.isfinite(off)):
        raise ValueError("Bunch pulse pulse_off_time_us must be finite")
    source, pilot, receipt, log = (
        Path(value).resolve(strict=True)
        for value in (
            request.bunch_source_manifest,
            request.static_pilot_manifest,
            request.pilot_trial_receipt,
            request.pilot_log,
        )
    )
    with ExitStack() as guards:
        records = hold_sources(guards, [source, pilot, receipt, log])
        records.append(guard_source_output(guards, source, "results/bunch_source_receipt.json"))
        records.append(guard_source_output_path(guards, pilot, receipt))
        records.append(guard_source_output_path(guards, pilot, log))
        # Keep the exact admitted payloads protected through managed publication.
        from msplatform.applications.mr_bunch_source import load_verified_bunch_source_receipt
        admitted = load_verified_bunch_source_receipt(source.parent / "results/bunch_source_receipt.json")
        records.extend(hold_sources(guards, [Path(admitted[key]["path"])
            for key in ("state_table", "fly2", "definition", "geometry_contract", "accelerator_provider_receipt")
            if key in admitted]))
        return _submit(
            "freeze_bunch_pulse_schedule",
            "bunch_global_pulse_schedule_freeze",
            "mrtof-bunch-pulse-schedule",
            dict(
                BunchSourceRunManifest=str(source),
                StaticPilotRunManifest=str(pilot),
                PilotTrialReceiptPath=str(receipt),
                PilotLogPath=str(log),
                GuardUs=request.guard_us,
                PulseOffTimeUs=off,
            ),
            records,
            execution,
        )
