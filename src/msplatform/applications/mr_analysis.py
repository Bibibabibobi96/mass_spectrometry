"""Submit independent MR scientific operations without a study container."""

from __future__ import annotations

from contextlib import ExitStack
from importlib.resources import files
import math
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Mapping

from msplatform.execution.stage_sources import guard_source_output, guard_source_output_path, read_stage_json
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.manifest_records import guarded_input_records, record_path, validate_file_record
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


def _theory_transport() -> Path:
    return Path(str(files('msplatform.applications').joinpath('resources/mr_theory_action.ps1')))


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
            dict(TheoryAction="mirror_exact_k_operating_point", ContractPath=str(contract), MirrorRunManifest=str(mirror)),
            records,
            execution,
            scipy=True,
            script=_theory_transport(),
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
        arguments["TheoryAction"] = "dual_stripe_operating_seed"
        return _submit("dual_stripe_operating_seed", mode, suffix, arguments, records, execution,
                       scipy=True, script=_theory_transport())


def _hold_correction_input(
    guards: ExitStack, manifest: Path, *, relative: str | None = None, expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Select an already-held parent's declared input rather than a sibling file."""
    if (relative is None) == (expected_sha256 is None):
        raise ValueError("Select exactly one fixed-grid input identifier")
    if expected_sha256 is not None and re.fullmatch(r"[0-9A-Fa-f]{64}", expected_sha256) is None:
        raise ValueError("Fixed-grid model requires a frozen SHA-256 in its scientific evidence")
    root = manifest.parent.resolve(strict=True)
    entries = read_stage_json(manifest).get("inputs")
    if not isinstance(entries, Mapping):
        raise ValueError("Fixed-grid manifest inputs must be an object")
    target = (root / relative).resolve() if relative is not None else None
    records = []
    for item in entries.values():
        if not isinstance(item, Mapping) or not isinstance(item.get("path"), str):
            continue
        path = record_path(item, base_dir=root)
        if path.parent != root / "inputs":
            continue
        if target is not None:
            matches = path == target
        else:
            matches = path.suffix == ".json" and str(item.get("sha256", "")).upper() == expected_sha256.upper()
        if matches:
            record = validate_file_record(item, "fixed-grid recorded input")
            role = record.get("retention_role", "required_evidence")
            if role not in {"required_evidence", "lightweight_optional"}:
                raise ValueError("Fixed-grid recorded input has an incompatible retention_role")
            records.append(dict(record, path=str(path), retention_role=role))
    if len(records) != 1:
        raise ValueError(f"Expected exactly one manifest-bound fixed-grid input: {relative or expected_sha256}")
    guards.enter_context(guarded_input_records(records))
    return records[0]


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
        contract = _contract(None)
        records = hold_sources(guards, [*(Path(value) for value in arguments.values()), contract])
        read_current_physical_model(contract)
        coarse_manifest = Path(arguments["CoarseRefinementRunPath"]) / "run_manifest.json"
        for relative in (
            "inputs/real_3d_mirror_l0_voltage_family.json",
            "inputs/real_3d_mirror_axis_response_basis.csv",
            "inputs/real_3d_mirror_l1_response_basis.csv",
            "inputs/mirror_l1_response_sampling_plan.json",
        ):
            records.append(_hold_correction_input(guards, coarse_manifest, relative=relative))
        arguments["PhysicalModelPath"] = str(contract)
        selections = {
            "CoarseRefinementRunPath": ("results/real_3d_mirror_l1_continuous_refinement.json",),
            "FixedGridRunPath": (
                "results/mirror_period_probe_contract.json",
                "results/mirror_real_field_period_comparison.json",
                "results/fixed_operating_field_l1.json",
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
            ),
        }
        selected_paths = {}
        for name, relatives in selections.items():
            if name not in arguments:
                continue
            manifest = Path(arguments[name]) / "run_manifest.json"
            for relative in relatives:
                record = guard_source_output(guards, manifest, relative)
                records.append(record)
                selected_paths[name, relative] = Path(record["path"])
            if name == "SecantFixedGridRunPath":
                for relative in (
                    "results/native_transverse_l1.json",
                    "results/native_transverse_l1_probe_contract.json",
                ):
                    if (manifest.parent / relative).is_file():
                        records.append(guard_source_output(guards, manifest, relative))
        fixed_l1 = read_stage_json(selected_paths["FixedGridRunPath", "results/fixed_operating_field_l1.json"])
        fixed_model = _hold_correction_input(
            guards, Path(arguments["FixedGridRunPath"]) / "run_manifest.json",
            expected_sha256=str(fixed_l1.get("inputs", {}).get("project_contract_sha256", "")),
        )
        records.append(fixed_model)
        arguments["FixedPhysicalModelPath"] = fixed_model["path"]
        if "SecantFixedGridRunPath" in arguments:
            point = read_stage_json(selected_paths["SecantFixedGridRunPath", "results/fixed_grid_voltage_point.json"])
            secant_model = _hold_correction_input(
                guards, Path(arguments["SecantFixedGridRunPath"]) / "run_manifest.json",
                expected_sha256=str(point.get("source_contract_sha256", "")),
            )
            records.append(secant_model)
            arguments["SecantPhysicalModelPath"] = secant_model["path"]
        for run_key, path_key in (
            ("GammaGradientSourceRunPath", "GammaGradientSourcePath"),
            ("SourceCorrectionRunPath", "SourceCorrectionPath"),
        ):
            if run_key in arguments:
                arguments[path_key] = str(selected_paths[run_key, "results/fixed_grid_multifidelity_voltage_correction.json"])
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


def _stripe_submission_worker(argv: list[str]) -> int:
    """Submit from MR Condition in a fresh process with its independent Store scope."""
    import json
    import sys
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.inputs.mr_operations import read_stripe_seed_request
    from msplatform.storage import ArtifactStore

    if len(argv) != 5:
        print("Stripe submission requires request, Store, host context, run ID and output", file=sys.stderr)
        return 2
    request, store, context, run_id, output = argv
    try:
        selected = read_stripe_seed_request(Path(request))
        result = stripe_operating_seed(selected, context=execution_context_from_record(Path(context)),
                                       artifact_store=ArtifactStore(Path(store).absolute()), run_id=run_id,
                                       committed_new_bytes=None)
        write_json_atomic(Path(output), result)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        status = result.get("status")
        if status not in {"success", "failed", "cancelled", "interrupted"}:
            raise ValueError("native stage returned an unsupported execution status")
        return 0 if status == "success" else 1
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        print(f"msplatform: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(_stripe_submission_worker(sys.argv[1:]))
