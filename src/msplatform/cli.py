"""Thin installed command line over the same recipe, workflow and results APIs."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Sequence


def _add_rf_stationary_parser(root_commands):
    parser = root_commands.add_parser("rf-stationary", help="prepare and compare RF stationary fields")
    commands = parser.add_subparsers(dest="stationary_command", required=True)
    generate = commands.add_parser("generate")
    generate.add_argument("--resolved-design", type=Path, required=True)
    generate.add_argument("--sampling-plan", type=Path, required=True)
    generate.add_argument("--output", type=Path, required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--input", type=Path, required=True)
    validate.add_argument("--output", type=Path, required=True)
    validate.add_argument("--authority", type=Path)
    authorize = commands.add_parser("authorize")
    authorize.add_argument("--resolved-design", type=Path, required=True)
    authorize.add_argument("--sampling-plan", type=Path, required=True)
    authorize.add_argument("--points", type=Path, required=True)
    authorize.add_argument("--source-id", required=True)
    authorize.add_argument("--output", type=Path, required=True)
    comparison = commands.add_parser("comparison-authority")
    comparison.add_argument("--reference-authority", type=Path, required=True)
    comparison.add_argument("--candidate-authority", type=Path, required=True)
    comparison.add_argument("--coordinate-tolerance-mm", type=float, required=True)
    comparison.add_argument("--output", type=Path, required=True)
    compare = commands.add_parser("compare")
    compare.add_argument("--reference", type=Path, required=True)
    compare.add_argument("--candidate", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--comparison-authority", type=Path)
    for name in ("solve-comsol", "saved-comsol", "simion-sample"):
        command = commands.add_parser(name)
        command.add_argument("--budget", type=Path, required=True)
        command.add_argument("--run-id", required=True)
        command.add_argument("--source-id", required=True)
        command.add_argument("--workspace", type=Path, required=True)
        command.add_argument("--python", type=Path, required=True)
        command.add_argument("--powershell", type=Path, required=True)
        command.add_argument("--host-state", type=Path, required=True)
        command.add_argument("--policy", type=Path, required=True)
        if name in {"solve-comsol", "saved-comsol"}:
            command.add_argument("--artifact-root", type=Path, required=True)
            if name == "solve-comsol":
                command.add_argument("--resolved-runtime", type=Path, required=True)
                command.add_argument("--preregistration", type=Path, required=True)
                command.add_argument("--science-task", type=Path, required=True)
            else:
                command.add_argument("--parent-manifest", type=Path, required=True)
            command.add_argument("--sampling-plan", type=Path, required=True)
            command.add_argument("--comsol-launcher", type=Path, required=True)
            command.add_argument("--matlab-root", type=Path, required=True)
        else:
            command.add_argument("--artifact-root", type=Path, required=True)
            command.add_argument("--request", type=Path, required=True)
            command.add_argument("--simion", type=Path, required=True)
    return parser


def _add_rf_mass_filter_parser(commands):
    parser = commands.add_parser("rf-mass-filter-l1", help="calculate or analyze the ideal-field L1 response")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--resolved-design", type=Path)
    parser.add_argument("--mode", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--run-id")
    parser.add_argument("--check-contract", action="store_true")
    parser.add_argument("--analyze-only", action="store_true")
    parser.add_argument("--parent-manifest", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--execution-environment", type=Path)
    parser.add_argument("--engineering-profile")
    parser.add_argument("--artifact-root", type=Path)
    parser.set_defaults(handler=_run_rf_mass_filter_l1)
    return parser


def _run_rf_mass_filter_l1(args):
    from msplatform.inputs.rf_mass_filter_l1 import (
        DEFAULT_BASELINE, DEFAULT_MODE, DEFAULT_RESOLVED, DEFAULT_SOURCE,
        IdealRFMassFilterAnalysisRequest, IdealRFMassFilterRequest,
    )

    explicit = (args.baseline, args.resolved_design, args.mode, args.source)
    if args.analyze_only:
        if args.check_contract or args.parent_manifest is None or any(path is not None for path in explicit):
            raise ValueError("--analyze-only requires --parent-manifest and excludes direct scientific inputs")
        request = IdealRFMassFilterAnalysisRequest(args.parent_manifest)
    else:
        if args.parent_manifest is not None:
            raise ValueError("--parent-manifest requires --analyze-only")
        defaults = (DEFAULT_BASELINE, DEFAULT_RESOLVED, DEFAULT_MODE, DEFAULT_SOURCE)
        request = IdealRFMassFilterRequest(*(path or default for path, default in zip(explicit, defaults)))
    if args.check_contract:
        from msplatform.compute.rf_mass_filter_l1 import preflight_ideal_rf_mass_filter

        preflight_ideal_rf_mass_filter(request)
        print("QUADRUPOLE_MASS_FILTER_L1_CONTRACT=PASS")
        return 0
    if not args.run_id or args.workspace is None or args.execution_environment is None or not args.engineering_profile or args.artifact_root is None:
        raise ValueError("execution requires --run-id, --workspace, --artifact-root, --execution-environment and --engineering-profile")
    from msplatform.compute.api import calculate
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.engineering_profile)
    return _report_native_stage_result(calculate(request, context=context, run_id=args.run_id,
                                                  artifact_store=ArtifactStore(args.artifact_root)))


def _report_native_stage_result(output):
    """Report the actual stage status without turning a failed producer green."""
    print(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2))
    status = output.get("status")
    if status not in {"success", "failed", "cancelled", "interrupted"}:
        raise ValueError("native stage returned an unsupported execution status")
    return 0 if status == "success" else 1


def _run_rf_stationary(args):
    from msplatform.applications import rf_stationary, rf_stationary_samples
    from msplatform.components.rf_multipole import stationary_field_sampling as science
    from msplatform.contracts.rf_stationary_samples import SAMPLE_COLUMNS, StationaryFieldContractError
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object

    action = args.stationary_command
    if hasattr(args, "output") and (args.output.is_symlink() or args.output.exists()):
        raise FileExistsError(f"RF stationary output refuses to overwrite: {args.output}")
    if action == "generate":
        rows = science.generate_stationary_field_sample_rows(load_json_object(args.resolved_design),
                                                             load_json_object(args.sampling_plan))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        science.write_stationary_field_sample_csv(rows, args.output)
    elif action == "validate":
        write_json_atomic(args.output, rf_stationary_samples.validate_samples(args.input, authority_path=args.authority), replace=False)
    elif action == "authorize":
        with args.points.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != SAMPLE_COLUMNS:
                raise StationaryFieldContractError("stationary point columns differ")
            points = list(reader)
        authority = science.build_stationary_sampling_authority(load_json_object(args.resolved_design),
            load_json_object(args.sampling_plan), points, points_path=args.points, source_id=args.source_id)
        write_json_atomic(args.output, authority, replace=False)
    elif action == "comparison-authority":
        authority = science.build_multipole_comparison_authority(load_json_object(args.reference_authority),
            load_json_object(args.candidate_authority), coordinate_tolerance_mm=args.coordinate_tolerance_mm)
        write_json_atomic(args.output, authority, replace=False)
    elif action == "compare":
        comparison = rf_stationary_samples.compare_samples(args.reference, args.candidate,
                                                          comparison_authority=args.comparison_authority)
        write_json_atomic(args.output, comparison, replace=False)
    else:
        from msplatform.execution.context import ExecutionContext
        from msplatform.storage import ArtifactStore

        tools = ({"simion": args.simion.absolute()} if action == "simion-sample" else
                 {"comsol_launcher": args.comsol_launcher.absolute(), "matlab_root": args.matlab_root.absolute()})
        context = ExecutionContext(workspace=args.workspace.absolute(), python_executable=args.python.absolute(),
            powershell_executable=args.powershell.absolute(), tools=tools, host_state_path=args.host_state.absolute(),
            policy_path=args.policy.absolute())
        common = dict(budget=args.budget, run_id=args.run_id, source_id=args.source_id,
                      context=context, artifact_store=ArtifactStore(args.artifact_root))
        if action == "simion-sample":
            result = rf_stationary.simion_samples(request_path=args.request, **common)
        elif action == "solve-comsol":
            result = rf_stationary.solve_comsol(resolved_runtime=args.resolved_runtime, preregistration=args.preregistration,
                science_task=args.science_task, sampling_plan=args.sampling_plan, **common)
        else:
            result = rf_stationary.saved_comsol(parent_manifest=args.parent_manifest, sampling_plan=args.sampling_plan,
                                                **common)
        return _report_native_stage_result(result)
    return 0


def _run_wehnelt_build_only(args) -> int:
    """Submit author inputs directly to the Wehnelt model calculation."""
    from msplatform.compute.api import calculate
    from msplatform.compute.wehnelt_model import WehneltBuildRequest
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    request = WehneltBuildRequest.from_files(args.baseline, args.numerical_modes,
                                             evidence_particle_count=args.particle_count)
    context = load_environment(args.execution_environment.absolute(), workspace=args.workspace.absolute(),
                               profile=args.environment_profile)
    product = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(product.reference, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_gas_flow(args) -> dict:
    from msplatform.io.strict_json import load_json_object

    resume = None if args.resume_reference is None else load_json_object(args.resume_reference)
    from msplatform.compute.api import calculate
    from msplatform.compute.gas_flow import GasFlowRequest, compiled_gas_flow_paths
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    manual = (args.baseline, args.geometry, args.science, args.numerics, args.environment)
    if args.compiled_inputs is not None:
        if any(value is not None for value in manual):
            raise ValueError("compiled inputs cannot be combined with separate scientific paths")
        paths = compiled_gas_flow_paths(args.compiled_inputs.absolute())
    else:
        if any(value is None for value in manual):
            raise ValueError("provide compiled inputs or all five explicit scientific paths")
        paths = tuple(value.absolute() for value in manual)
    workspace = args.workspace.absolute()
    context = load_environment(args.deployment.absolute(), workspace=workspace, profile=args.engineering_profile)
    store = ArtifactStore(args.artifact_root.absolute())
    product = calculate(GasFlowRequest(*paths), context=context, resume=resume, run_id=args.run_id, artifact_store=store)
    return product.reference


def _run_paired_static_field(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.paired_static_field import PairedStaticFieldRequest
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    request = PairedStaticFieldRequest(args.request, args.comsol_source, args.source_manifest)
    if args.reserve_bytes <= 0:
        raise ValueError("paired static requires a positive Store budget")
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.profile)
    result = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root),
                       run_id=args.run_id, committed_new_bytes=args.reserve_bytes)
    return _report_native_stage_result(result)


def _add_oa_two_zone_parser(commands):
    parser = commands.add_parser("oa-two-zone", help="calculate or export the independent two-zone OA model")
    actions = parser.add_subparsers(dest="oa_action", required=True)
    comsol = actions.add_parser("solve-comsol", help="solve and save the COMSOL model with the explicit particle source")
    for name in ("resolved-contract", "analysis-contract", "source-ion", "source-validation"):
        comsol.add_argument("--" + name, type=Path, required=True)
    simion = actions.add_parser("evaluate-simion", help="evaluate the original two-zone N100 transport")
    for name in ("resolved-contract", "baseline", "source-ion", "source-validation",
                 "template-iob", "template-con", "template-registration"):
        simion.add_argument("--" + name, type=Path, required=True)
    for action in (comsol, simion):
        action.add_argument("--particle-seed", type=int, required=True)
    simion.add_argument("--pa-producer", type=Path, nargs=2, action="append", default=(),
                        metavar=("PUBLISHED_MANIFEST", "PRODUCER_RECEIPT"))
    simion.add_argument("--handoff-artifact-root", type=Path)
    cad = actions.add_parser("export-cad", help="export a previously published saved COMSOL model")
    cad.add_argument("--saved-model-reference", type=Path, required=True)
    for action in (comsol, simion, cad):
        action.add_argument("--execution-environment", type=Path, required=True)
        action.add_argument("--environment-profile", required=True)
        action.add_argument("--workspace", type=Path, required=True)
        action.add_argument("--artifact-root", type=Path, required=True)


def _run_oa_two_zone(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_saved_model_cad import SavedOaModelCadRequest
    from msplatform.compute.oa_two_zone_comsol import OaTwoZoneComsolRequest
    from msplatform.compute.oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
    from msplatform.execution.context import load_environment
    from msplatform.io.manifest_records import file_record
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    def evidence(path):
        return file_record(path.resolve(strict=True), "required_evidence")

    if args.oa_action == "solve-comsol":
        request = OaTwoZoneComsolRequest(
            resolved_contract=load_json_object(args.resolved_contract),
            analysis_contract=load_json_object(args.analysis_contract),
            particle_source_record=evidence(args.source_ion),
            particle_source_validation_record=evidence(args.source_validation),
            particle_source_seed=args.particle_seed,
        )
    elif args.oa_action == "evaluate-simion":
        request = OaTwoZoneSimionEvaluationRequest(
            resolved_contract=evidence(args.resolved_contract), baseline=evidence(args.baseline),
            source_ion=evidence(args.source_ion), source_validation=evidence(args.source_validation),
            template_iob=evidence(args.template_iob), template_con=evidence(args.template_con),
            template_registration=evidence(args.template_registration), particle_seed=args.particle_seed,
            pa_producer_handoffs=tuple(tuple(path.resolve(strict=True) for path in pair) for pair in args.pa_producer),
            handoff_artifact_root=args.handoff_artifact_root,
        )
    else:
        request = SavedOaModelCadRequest(load_json_object(args.saved_model_reference))
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    product = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(product.reference, ensure_ascii=False, allow_nan=False, indent=2))
    return int(product.producer["status"] != "success")


def _run_ion_processor_analysis(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    source = file_record(args.source_manifest.resolve(strict=True), "required_evidence")
    result = calculate(IonProcessorRecordedAnalysisRequest(source),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_store_recovery(args) -> int:
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.owner import recover_store_stage
    from msplatform.storage import ArtifactStore

    if args.stage_asset_id is not None and args.host_context is None:
        raise ValueError("native stage recovery requires an explicit host context")
    context = execution_context_from_record(args.host_context) if args.host_context else None
    result = recover_store_stage(context, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                                 stage_asset_id=args.stage_asset_id, store_run_id=args.store_run_id,
                                 project=args.project, modes={args.mode})
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
    stage, run = result["stage"], result["run"]
    return int((stage is not None and stage["state"] == "failed")
               or (run is not None and run["execution_status"] in {"failed", "cancelled", "interrupted"}))



def _run_ion_processor(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.ion_processor import IonProcessorNativeRequest, IonProcessorWholeUnitReplayRequest
    from msplatform.execution.context import load_environment
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    if args.command == "ion-processor-replay":
        request = IonProcessorWholeUnitReplayRequest(
            file_record(args.source_manifest.resolve(strict=True), "required_evidence"),
            args.configuration_directory)
    else:
        request = IonProcessorNativeRequest(args.source_profile, args.configuration_directory, args.native_field_run)
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    store = ArtifactStore(args.artifact_root.absolute())
    try:
        result = calculate(request, context=context, artifact_store=store, run_id=args.run_id)
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        import sys
        for note in getattr(error, "__notes__", ()):
            print(note, file=sys.stderr)
        raise
    return _report_native_stage_result(result)


def _run_ip_gui_replay(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.inputs.ip_gui_replay import IonProcessorGuiFinalizeRequest, IonProcessorGuiPrepareRequest
    from msplatform.storage import ArtifactStore

    if args.command == "ip-gui-replay-prepare":
        request = IonProcessorGuiPrepareRequest(args.baseline_run, args.repeat_fly_count)
    else:
        request = IonProcessorGuiFinalizeRequest(args.replay_run, args.manual_gui_confirmed)
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()), run_id=args.run_id)
    return _report_native_stage_result(result)


def _run_mr_request(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.inputs.mr_operations import ManagedMrCadRequest, MirrorFamilyRequest, TimestepConvergenceRequest, BunchPulseScheduleRequest
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    request_type, path_fields = {
        "mr-mirror-family": (MirrorFamilyRequest, ("contract",)),
        "mr-timestep-convergence": (TimestepConvergenceRequest, ("run_manifests",)),
        "mr-bunch-pulse-schedule": (BunchPulseScheduleRequest, ("bunch_source_manifest", "static_pilot_manifest", "pilot_trial_receipt", "pilot_log")),
        "mr-cad-delivery": (ManagedMrCadRequest, (
            "field_run", "assembly_run", "reuse_cad_run", "original_stripe_run", "stripe_pose_run",
            "publish_cad_run", "english_overview", "overview_manifest", "machining_hole_audit_run",
            "electrical_step_cad_run", "individual_step_delivery_run",
        )),
    }[args.command]
    inputs = load_json_object(args.request)
    try:
        for field in path_fields:
            if inputs.get(field) is not None:
                inputs[field] = tuple(map(Path, inputs[field])) if field == "run_manifests" else Path(inputs[field])
        request = request_type(**inputs)
    except TypeError as error:
        raise ValueError(f"invalid inputs for {args.command}: {error}") from error
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       run_id=args.run_id, committed_new_bytes=args.reserve_bytes)
    return _report_native_stage_result(result)


def _run_mr_event_report(args) -> int:
    from msplatform.applications.mr_event_report import write_recorded_event_report

    try:
        summary = write_recorded_event_report(
            args.log, args.output, input_manifest=args.recorded_input_manifest,
            source_key=args.recorded_source_key,
        )
    except (ValueError, KeyError, TypeError, OSError) as error:
        print(f"MRTOF_EVENT_ANALYSIS=FAIL ERROR={error}")
        return 1
    valid = summary["event_integrity_passed"]
    print(
        f"MRTOF_EVENT_ANALYSIS={'PASS' if valid else 'FAIL'} "
        f"TERMINAL={summary['particle_terminal_count']} "
        f"DETECTOR={summary['detector_hit_count']} "
        f"TARGET_K={summary['target_k_count']}"
    )
    return 0 if valid else 1


def _recorded_report_output(path, source_paths):
    output = path.resolve()
    if any(output.is_relative_to(source.resolve().parent) for source in source_paths if source is not None):
        raise ValueError("the report must be written outside its recorded source directories")
    return output


def _run_oa_recorded_aperture(args) -> int:
    from msplatform.applications.oa_recorded_aperture import (
        compare_recorded_full_flight_apertures, compare_recorded_pre_pulse_apertures,
    )
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record

    paths = {}
    for item in args.source_manifest:
        run_id, separator, path = item.partition("=")
        if not separator or not run_id or not path or run_id in paths:
            raise ValueError("aperture comparison requires distinct RUN_ID=PATH source manifests")
        paths[run_id] = Path(path)
    output = _recorded_report_output(args.output, (args.campaign, *paths.values()))
    campaign = file_record(args.campaign, "required_evidence")
    sources = {run_id: file_record(path, "required_evidence") for run_id, path in paths.items()}
    if args.command == "oa-recorded-aperture-pre-pulse":
        report = compare_recorded_pre_pulse_apertures(
            campaign=campaign, screen_manifests=sources, threshold_mm=args.axial_width_threshold_mm,
        )
    else:
        report = compare_recorded_full_flight_apertures(
            campaign=campaign, parent_manifests=sources, threshold_mm=args.axial_width_threshold_mm,
        )
        output = _recorded_report_output(output, (Path(record["path"]) for record in report["child_manifests"].values()))
    write_json_atomic(output, report)
    print(f"OA_RECORDED_APERTURE_REPORT={output}")
    return 0


def _run_rf_transport_request(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.rf_transport import FiniteRFTransportRequest, RFInterfaceTransportRequest, RFMassFilterRequest
    from msplatform.execution.context import load_environment
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    requests = {
        "rf-finite-transport": (FiniteRFTransportRequest, (
            "resolved_runtime_profile", "evidence_contract", "particle_source", "source_family")),
        "rf-interface-transport": (RFInterfaceTransportRequest, (
            "scientific_mode", "interface_contract", "particle_table", "particle_bundle_metadata", "source_family",
            "particle_distribution", "solver_numerics_contract", "official_solver_numerics_contract", "limits")),
        "rf-mass-filter": (RFMassFilterRequest, ("source_ion", "solver_numerics_contract")),
    }
    request_type, specific = requests[args.command]
    output = args.output.resolve() if args.output is not None else None
    if output is not None:
        if args.output.is_symlink() or output.exists():
            raise FileExistsError(f"RF report refuses to overwrite: {args.output}")
        if output.is_relative_to(args.artifact_root.resolve()) or any(
            (parent / ".msplatform-store").is_file() or (parent / "run_manifest.json").is_file()
            for parent in output.parents
        ):
            raise ValueError("RF report must be outside published directories and ArtifactStore roots")
    document = load_json_object(args.request)
    try:
        for field in (*specific, "layout_template_reference", "continuation_predecessor", "native_field_manifest"):
            if document.get(field) is not None:
                document[field] = Path(document[field])
        request = request_type(**document)
    except TypeError as error:
        raise ValueError(f"invalid inputs for {args.command}: {error}") from error
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    result = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       run_id=args.run_id, simion_exe=args.simion_exe)
    if output is not None:
        write_json_atomic(output, result, replace=False)
    return _report_native_stage_result(result)


def _run_simion_layout_registration(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.simion_layout_registration import SimionLayoutPlaceholderRequest, SimionLayoutRegistrationRequest
    from msplatform.execution.context import execution_context_from_record
    from msplatform.storage import ArtifactStore

    request = (SimionLayoutPlaceholderRequest(args.layout_kind) if args.command == "prepare-simion-layout-seed"
        else SimionLayoutRegistrationRequest(args.source_iob, args.source_con, args.source_artifact_project_root,
                                            args.confirm_gui_created_and_reopened, args.layout_kind))
    result = calculate(request, context=execution_context_from_record(args.host_context),
        artifact_store=ArtifactStore(args.artifact_root.absolute()),
        run_id=args.run_id, committed_new_bytes=args.reserve_bytes)
    return _report_native_stage_result(result)


def _add_simion_layout_registration_parser(commands):
    layout = commands.add_parser("register-simion-layout", help="register and inspect an explicitly GUI-created layout")
    for field in ("source-iob", "source-con", "source-artifact-project-root"):
        layout.add_argument("--" + field, type=Path, required=True)
    layout.add_argument("--layout-kind", choices=("rf_multipole_single_pa", "oa_tof_four_slot"), required=True)
    layout.add_argument("--confirm-gui-created-and-reopened", action="store_true", required=True)
    seed = commands.add_parser("prepare-simion-layout-seed", help="prepare four native placeholders for OA GUI layout")
    seed.add_argument("--layout-kind", choices=("oa_tof_four_slot",), required=True)
    for action in (layout, seed):
        for field in ("host-context", "artifact-root"):
            action.add_argument("--" + field, type=Path, required=True)
        action.add_argument("--run-id", required=True)
        action.add_argument("--reserve-bytes", type=int, required=True)
        action.set_defaults(handler=_run_simion_layout_registration)


def _add_rf_transport_request_parsers(commands):
    for name in ("rf-finite-transport", "rf-interface-transport", "rf-mass-filter"):
        action = commands.add_parser(name, help=name.replace("-", " "))
        for field in ("request", "execution-environment", "workspace", "artifact-root"):
            action.add_argument("--" + field, type=Path, required=True)
        action.add_argument("--environment-profile", required=True)
        action.add_argument("--run-id", required=True)
        action.add_argument("--simion-exe", type=Path)
        action.add_argument("--output", type=Path)
        action.set_defaults(handler=_run_rf_transport_request)


def _run_rf_recorded_comparison(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.rf_recorded_comparison import RFRecordedComparisonRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    sources = tuple((label, file_record(Path(manifest).resolve(strict=True), "required_evidence"))
                    for label, manifest in args.source)
    request = RFRecordedComparisonRequest(args.comparison, sources, args.baseline_label,
                                         bin_count=args.bin_count, dpi=args.dpi, output_label=args.output_label)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       budget_bytes=args.reserve_bytes)
    print(json.dumps(result, allow_nan=False))
    return 0


def _rf_analysis_actions():
    from msplatform.applications.rf_numerical_convergence import run_numerical_convergence
    from msplatform.applications.rf_response_comparison import run_response_comparison
    from msplatform.applications import rf_transport_analysis as analysis

    return {
        "rf-numerical-convergence": (run_numerical_convergence, ("baseline-manifest", "refined-manifest")),
        "rf-response-comparison": (run_response_comparison, ("comsol-manifest", "simion-manifest", "l1-manifest")),
        "rf-cross-solver": (analysis.compare_rf_cross_solver, ("comsol-manifest", "simion-manifest")),
        "rf-reanalyze-finite": (analysis.reanalyze_finite_transport, ("parent-manifest", "budget")),
        "rf-reanalyze-interface": (analysis.reanalyze_interface_transport, ("parent-manifest", "limits")),
    }


def _rf_cli_context(args):
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    return (load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile),
            ArtifactStore(args.artifact_root.absolute()))


def _run_result_csv_export(args) -> int:
    from msplatform.results.export import export_csv

    try:
        result = export_csv(args.kind, args.reference, args.output, table=args.table, artifact_root=args.artifact_root)
    except AssertionError as error:
        raise ValueError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))
    return 0


def _run_rf_analysis(args) -> int:
    from msplatform.execution.recorded_file_removal import write_json_atomic

    function, fields = _rf_analysis_actions()[args.command]
    inputs = {field.replace("-", "_"): getattr(args, field.replace("-", "_")) for field in fields}
    for field in ("solver", "mode", "particle_table", "frequency_hz", "phase_rad", "reextract_from_model", "stopped_receipt"):
        if hasattr(args, field):
            inputs[field] = getattr(args, field)
    if args.output is not None:
        output = args.output.resolve()
        for path in (args.execution_environment, *inputs.values()):
            if isinstance(path, Path) and (output == path.resolve() or (
                    output.exists() and path.exists() and output.samefile(path))):
                raise ValueError(f"RF analysis output aliases a declared input: {path}")
            if isinstance(path, Path) and path.name == "run_manifest.json" and output.is_relative_to(path.resolve().parent):
                raise ValueError(f"RF analysis output is inside a recorded source run: {path.parent}")
    context, store = _rf_cli_context(args)
    result = function(**inputs, context=context, artifact_store=store, run_id=args.run_id)
    if args.output is not None:
        write_json_atomic(args.output, result)
    return _report_native_stage_result(result)


def _run_rf_phase_diagnostics(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    inputs = (args.comsol_trajectory, args.simion_trajectory, args.resolved_design, args.interface)
    request = RFPhaseDiagnosticsRequest(
        *(file_record(path.resolve(strict=True), "required_evidence") for path in inputs),
        output_label=args.output_label,
    )
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       budget_bytes=args.reserve_bytes)
    print(json.dumps(result, allow_nan=False))
    return 0


def _run_rf_interface_assessment(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.rf_interface_assessment import RFInterfaceAssessmentRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    fields = ('component_regression', 'interface_comparison', 'field_convergence', 'phase_diagnostics',
              'internal_release', 'mode', 'integration_contract', 'functional_result')
    inputs = {field: file_record(path.resolve(strict=True), "required_evidence")
              for field in fields if (path := getattr(args, field)) is not None}
    result = calculate(RFInterfaceAssessmentRequest(**inputs),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       budget_bytes=args.reserve_bytes)
    print(json.dumps(result["output_records"], allow_nan=False))
    return 0


def _run_rf_mass_filter_theory(args) -> int:
    from msplatform.components.rf_multipole.mass_filter_reference import validate_mass_filter_reference
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.io.strict_json import load_json_object

    records = [file_record(path, "required_evidence") for path in (args.baseline, args.mode)]
    with guarded_input_records(records) as verify_inputs:
        baseline = load_json_object(args.baseline)
        verify_inputs()
        mode = load_json_object(args.mode)
        verify_inputs()
        result = validate_mass_filter_reference(baseline, mode)
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    print("QUADRUPOLE_L0_REFERENCE=PASS")
    return 0


def _run_rf_analytic_transport(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.rf_analytic_transport import RFIdealTransportRequest, RFRoundRodTransportRequest
    from msplatform.io.manifest_records import file_record

    if args.command == "rf-round-rod-transport":
        screen = file_record(args.field_screen_manifest.resolve(strict=True), "required_evidence")
        request = RFRoundRodTransportRequest(args.design_profile_id, screen)
    else:
        request = RFIdealTransportRequest(args.design_profile_id)
    context, store = _rf_cli_context(args)
    return _report_native_stage_result(calculate(request, context=context, artifact_store=store,
        run_id=args.run_id, committed_new_bytes=args.reserve_bytes))


def _run_rf_round_rod_field(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
    from msplatform.storage import ArtifactStore

    request = RoundRodFieldRequest(args.design_profile_id, args.field_screen.absolute())
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()), run_id=args.run_id)
    return _report_native_stage_result(result)


def _add_rf_analysis_parsers(commands):
    theory = commands.add_parser("rf-mass-filter-theory", help="evaluate the ideal quadrupole mass-filter reference")
    theory.add_argument("--baseline", type=Path, required=True)
    theory.add_argument("--mode", type=Path, required=True)
    theory.set_defaults(handler=_run_rf_mass_filter_theory)

    actions = {}
    for name, (_, fields) in _rf_analysis_actions().items():
        parser = actions[name] = commands.add_parser(name, help=name.replace("-", " "))
        for field in (*fields, "execution-environment", "workspace", "artifact-root"):
            parser.add_argument("--" + field, type=Path, required=True)
        parser.add_argument("--environment-profile", required=True)
        parser.add_argument("--run-id", required=True)
        parser.add_argument("--output", type=Path)
        parser.set_defaults(handler=_run_rf_analysis)
    actions["rf-numerical-convergence"].add_argument("--solver", choices=("simion", "comsol"), required=True)
    cross = actions["rf-cross-solver"]
    cross.add_argument("--mode", choices=("transport_no_collision", "transport_interface_readiness"), required=True)
    cross.add_argument("--particle-table", type=Path)
    cross.add_argument("--frequency-hz", type=float)
    cross.add_argument("--phase-rad", type=float, default=0.0)

    actions["rf-reanalyze-finite"].add_argument("--reextract-from-model", action="store_true")
    actions["rf-reanalyze-interface"].add_argument("--stopped-receipt", type=Path)

    ideal = commands.add_parser("rf-ideal-transport", help="calculate transport in an explicit ideal RF design")
    screen = commands.add_parser("rf-round-rod-field", help="solve a declared two-dimensional RF round-rod field")
    for field in ("field-screen", "host-context", "artifact-root"):
        screen.add_argument("--" + field, type=Path, required=True)
    for field in ("design-profile-id", "run-id"):
        screen.add_argument("--" + field, required=True)
    screen.set_defaults(handler=_run_rf_round_rod_field)
    round_rod = commands.add_parser("rf-round-rod-transport", help="calculate transport using a recorded RF screen")
    round_rod.add_argument("--field-screen-manifest", type=Path, required=True)
    for action in (ideal, round_rod):
        for field in ("execution-environment", "workspace", "artifact-root"):
            action.add_argument("--" + field, type=Path, required=True)
        for field in ("design-profile-id", "run-id", "environment-profile"):
            action.add_argument("--" + field, required=True)
        action.add_argument("--reserve-bytes", type=int, required=True)
        action.set_defaults(handler=_run_rf_analytic_transport)

    phase = commands.add_parser("rf-phase-diagnostics", help="compare phase and position of two recorded RF tracks")
    for field in ("comsol-trajectory", "simion-trajectory", "resolved-design", "interface", "artifact-root"):
        phase.add_argument("--" + field, type=Path, required=True)
    phase.add_argument("--output-label", required=True)
    phase.add_argument("--reserve-bytes", type=int, required=True)
    phase.set_defaults(handler=_run_rf_phase_diagnostics)

    recorded = commands.add_parser("rf-recorded-comparison", help="compare explicitly selected recorded RF runs")
    recorded.add_argument("--comparison", choices=("exit_state", "source_model"), required=True)
    recorded.add_argument("--source", nargs=2, action="append", metavar=("LABEL", "MANIFEST"), required=True)
    recorded.add_argument("--baseline-label", required=True)
    recorded.add_argument("--artifact-root", type=Path, required=True)
    recorded.add_argument("--reserve-bytes", type=int, required=True)
    recorded.add_argument("--bin-count", type=int, default=24)
    recorded.add_argument("--dpi", type=int, default=200)
    recorded.add_argument("--output-label", default="comparison")
    recorded.set_defaults(handler=_run_rf_recorded_comparison)

    integration = commands.add_parser("rf-interface-assessment", help="compare recorded RF and OA interface evidence")
    for field in ("component-regression", "interface-comparison", "field-convergence", "phase-diagnostics",
                  "internal-release", "mode", "artifact-root"):
        integration.add_argument("--" + field, type=Path, required=True)
    for field in ("integration-contract", "functional-result"):
        integration.add_argument("--" + field, type=Path)
    integration.add_argument("--reserve-bytes", type=int, required=True)
    integration.set_defaults(handler=_run_rf_interface_assessment)


def _run_oa_longitudinal_closure(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_longitudinal_closure import OaLongitudinalClosureRequest
    from msplatform.storage import ArtifactStore

    request = OaLongitudinalClosureRequest(
        comsol_axis=args.comsol_axis, simion_axis=args.simion_axis, comparison=args.comparison,
    )
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       budget_bytes=args.reserve_bytes)
    print(json.dumps(result, allow_nan=False))
    return 0


def _run_oa_truncation(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_truncation import OaTruncationRequest
    from msplatform.storage import ArtifactStore

    request = OaTruncationRequest(left=args.left, right=args.right, settings=args.settings,
        left_label=args.left_label, right_label=args.right_label, nominal_mass_da=args.mass,
        geometry=args.geometry)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       budget_bytes=args.reserve_bytes)
    print(json.dumps(result, allow_nan=False))
    return 0


def _run_oa_cross_solver_reanalysis(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_cross_solver_reanalysis import OaCrossSolverReanalysisRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    request = OaCrossSolverReanalysisRequest(
        file_record(args.diagnostic_manifest.resolve(strict=True), "required_evidence"),
        file_record(args.flight_manifest.resolve(strict=True), "required_evidence"), tuple(args.particle_id),
    )
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
    return 0


def _run_oa_export_comparison(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_export_comparison import OaAxisFieldComparisonRequest, OaTrajectoryComparisonRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    sources = {name: file_record(getattr(args, name).resolve(strict=True), "required_evidence")
               for name in ("comsol", "simion", "contract")}
    if args.command == "oa-axis-field-compare":
        request = OaAxisFieldComparisonRequest(**sources)
    else:
        ids = tuple(int(value) for value in args.particle_ids.split(","))
        request = OaTrajectoryComparisonRequest(**sources, particle_ids=ids,
            arrivals_report=file_record(args.arrivals.resolve(strict=True), "required_evidence"))
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
    return 0


def _run_oa_saved_axis_field(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    sources = {field: file_record(path.resolve(strict=True)) for field in ('flight_manifest', 'diagnostic_manifest')
               if (path := getattr(args, field)) is not None}
    request = OaSavedAxisFieldRequest(args.backend, file_record(args.asset_manifest.resolve(strict=True)), **sources)
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_saved_vector_field(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.inputs.oa_saved_axis_field import OaSavedVectorFieldRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    request = OaSavedVectorFieldRequest(*(file_record(path.resolve(strict=True)) for path in
        (args.asset_manifest, args.flight_manifest, args.diagnostic_manifest, args.trajectory_manifest)))
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_saved_trajectory(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.inputs.oa_saved_trajectory import OaSavedTrajectoryRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    request = OaSavedTrajectoryRequest(file_record(args.flight_manifest.resolve(strict=True)),
                                       tuple(args.particle_id), file_record(args.asset_manifest.resolve(strict=True)))
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_transverse_field(args) -> int:
    from msplatform.applications.oa_accelerator_field import analyze_transverse_field

    report = analyze_transverse_field(args.input, args.baseline, output_dir=args.output_dir)
    print("ACCELERATOR_TRANSVERSE_FIELD_UNIFORMITY=PASS "
          f"CLOSED_SHIELD_FULL_WIDTH_MM={report['closed_shield_contiguous_full_width_mm']:.12g}")
    return 0


def _run_oa_saved_transverse_field(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import load_environment
    from msplatform.inputs.oa_saved_transverse_field import OaSavedTransverseFieldRequest
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    request = OaSavedTransverseFieldRequest(load_json_object(args.model_reference))
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    result = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    return _report_native_stage_result(result)


def _run_oa_working_point_comparison(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_working_point import OaWorkingPointComparisonRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    request = OaWorkingPointComparisonRequest(
        file_record(args.inherited_manifest.resolve(strict=True), "required_evidence"),
        file_record(args.adjusted_manifest.resolve(strict=True), "required_evidence"),
        args.gap_mm, mother_count=args.mother_count, seed=args.seed, resamples=args.resamples,
    )
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_connector_residual(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_connector_residual import parse_connector_residual_request
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    source = args.request.resolve(strict=True)
    request = parse_connector_residual_request(load_json_object(source), base_dir=source.parent)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_three_zone_design(args) -> int:
    from msplatform.applications.oa_three_zone_design import (
        write_ideal_resolved_design, write_working_point_design,
    )

    if args.command == "oa-three-zone-design":
        write_working_point_design(args.working_point, args.output)
    else:
        write_ideal_resolved_design(args.configuration, args.run_manifest, args.selected_result, args.output,
                                    total_length_mm=args.total_length_mm, axial_grid_z_mm=args.axial_grid_z_mm)
    print(f"OA_THREE_ZONE_DESIGN={args.output.resolve()}")
    return 0


def _run_oa_three_zone_oracle(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
    from msplatform.storage import ArtifactStore

    options = {} if args.budget_bytes is None else {"budget_bytes": args.budget_bytes}
    request = OaThreeZoneOracleRequest(args.input, **options)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0 if result["scientific_status"] == "PASS" else 1


def _run_oa_two_zone_benchmark(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest
    from msplatform.storage import ArtifactStore

    options = {} if args.budget_bytes is None else {"budget_bytes": args.budget_bytes}
    request = OaTwoZoneBenchmarkRequest(args.input, args.oracle_run_id, **options)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0 if result["comparison_complete"] else 1


def _run_oa_three_zone_analysis(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.storage import ArtifactStore

    options = {} if args.budget_bytes is None else {"budget_bytes": args.budget_bytes}
    if args.command == "oa-three-zone-response":
        from msplatform.inputs.oa_three_zone_response import OaThreeZoneResponseRequest

        request = OaThreeZoneResponseRequest(args.input, benchmark_run_id=args.benchmark_run_id,
                                             operator_decision_path=args.decision, **options)
    elif args.command == "oa-three-zone-search":
        from msplatform.inputs.oa_ideal_design import OaThreeZoneSearchRequest

        request = OaThreeZoneSearchRequest(args.input, args.benchmark_run_id, evidence_run_id=args.evidence_run_id,
                                           decision_path=args.decision, **options)
    else:
        from msplatform.inputs.oa_ideal_design import OaThreeZoneRobustnessRequest

        request = OaThreeZoneRobustnessRequest(args.input, args.benchmark_run_id, selection_run_id=args.selection_run_id,
                                               decision_path=args.decision, **options)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0 if result["status"] == "success" else 1


def _add_oa_three_zone_design_parsers(commands):
    oracle = commands.add_parser("oa-three-zone-oracle", help="evaluate one solver-free OA three-zone theory oracle")
    oracle.add_argument("--input", type=Path, required=True)
    oracle.add_argument("--artifact-root", type=Path, required=True)
    oracle.add_argument("--budget-bytes", type=int)
    oracle.set_defaults(handler=_run_oa_three_zone_oracle)
    benchmark = commands.add_parser("oa-two-zone-benchmark", help="compare one frozen ideal OA two-zone domain")
    benchmark.add_argument("--input", type=Path, required=True)
    benchmark.add_argument("--oracle-run-id", required=True)
    benchmark.add_argument("--artifact-root", type=Path, required=True)
    benchmark.add_argument("--budget-bytes", type=int)
    benchmark.set_defaults(handler=_run_oa_two_zone_benchmark)
    response = commands.add_parser("oa-three-zone-response", help="check adjustment directions and finite-width response")
    search = commands.add_parser("oa-three-zone-search", help="search one explicit ideal OA-TOF parameter domain")
    robustness = commands.add_parser("oa-three-zone-robustness", help="compare one selected design with its two-zone controls")
    for parser in (response, search, robustness):
        parser.add_argument("--input", type=Path, required=True)
        parser.add_argument("--artifact-root", type=Path, required=True)
        parser.add_argument("--budget-bytes", type=int)
        parser.add_argument("--decision", type=Path)
        parser.add_argument("--benchmark-run-id", required=parser is not response)
        parser.set_defaults(handler=_run_oa_three_zone_analysis)
    search.add_argument("--evidence-run-id")
    robustness.add_argument("--selection-run-id", required=True)
    design = commands.add_parser("oa-three-zone-design", help="resolve OA three-zone geometry from an explicit working point")
    design.add_argument("--working-point", type=Path, required=True)
    ideal = commands.add_parser("oa-three-zone-ideal-design", help="resolve the selected ideal OA design")
    for field in ("configuration", "run-manifest", "selected-result"):
        ideal.add_argument(f"--{field}", type=Path, required=True)
    ideal.add_argument("--total-length-mm", type=int, choices=(250, 300), default=300)
    ideal.add_argument("--axial-grid-z-mm", type=float)
    for parser in (design, ideal):
        parser.add_argument("--output", type=Path, required=True)
        parser.set_defaults(handler=_run_oa_three_zone_design)


def _run_oa_ideal_source(args) -> int:
    if args.command == "oa-ideal-source-preview":
        from msplatform.applications.oa_ideal_source import preview

        result = preview(args.config, input_root=args.input_root, seed=args.seed,
                         receipt_root=args.receipt_root)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    from msplatform.compute.api import calculate
    from msplatform.execution.context import load_environment
    from msplatform.inputs.oa_ideal_source import OaIdealSourceRequest
    from msplatform.storage import ArtifactStore

    request = OaIdealSourceRequest(args.config, args.input_root, args.seed, args.receipt_root)
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    result = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       run_id=args.run_id, resume_from=args.resume_from, max_workers=args.max_workers)
    return _report_native_stage_result(result)


def _build_parser() -> argparse.ArgumentParser:
    """Build the single installed CLI and its actual capability subcommands."""
    parser = argparse.ArgumentParser(prog="msplatform")
    commands = parser.add_subparsers(dest="command", required=True)
    recorded = commands.add_parser("ion-processor-analyze", help="publish analysis of a recorded complete IP cohort")
    for field in ("source-manifest", "artifact-root"):
        recorded.add_argument("--" + field, type=Path, required=True)
    recorded.add_argument("--reserve-bytes", type=int, required=True)
    recorded.set_defaults(handler=_run_ion_processor_analysis)
    _add_oa_three_zone_design_parsers(commands)
    cross = commands.add_parser("oa-cross-solver-reanalysis", help="compare sealed OA field and trajectory exports without native execution")
    for field in ("diagnostic-manifest", "flight-manifest", "artifact-root"):
        cross.add_argument("--" + field, type=Path, required=True)
    cross.add_argument("--particle-id", type=int, action="append", required=True)
    cross.add_argument("--reserve-bytes", type=int, required=True)
    cross.set_defaults(handler=_run_oa_cross_solver_reanalysis)

    for name in ("oa-axis-field-compare", "oa-trajectory-compare"):
        export = commands.add_parser(name, help="compare explicitly selected OA exports without a native run")
        for field in ("comsol", "simion", "artifact-root", "contract"):
            export.add_argument("--" + field, type=Path, required=True)
        export.add_argument("--reserve-bytes", type=int, required=True)
        if name == "oa-trajectory-compare":
            export.add_argument("--arrivals", type=Path, required=True)
            export.add_argument("--particle-ids", required=True, help="comma-separated particle IDs")
        export.set_defaults(handler=_run_oa_export_comparison)

    axis = commands.add_parser("oa-saved-axis-field", help="sample the axis field of an explicitly selected archived solution")
    axis.add_argument("--backend", choices=("comsol", "simion"), required=True)
    for field in ("asset-manifest", "host-context", "artifact-root"):
        axis.add_argument("--" + field, type=Path, required=True)
    axis.add_argument("--flight-manifest", type=Path)
    axis.add_argument("--diagnostic-manifest", type=Path)
    axis.set_defaults(handler=_run_oa_saved_axis_field)
    vector = commands.add_parser("oa-saved-vector-field", help="compare saved accelerator fields along an explicitly selected trajectory")
    for field in ("flight-manifest", "asset-manifest", "diagnostic-manifest", "trajectory-manifest", "host-context", "artifact-root"):
        vector.add_argument("--" + field, type=Path, required=True)
    vector.set_defaults(handler=_run_oa_saved_vector_field)
    trajectory = commands.add_parser("oa-saved-trajectory", help="read selected particles from an explicit archived OA model")
    for field in ("flight-manifest", "asset-manifest", "host-context", "artifact-root"):
        trajectory.add_argument("--" + field, type=Path, required=True)
    trajectory.add_argument("--particle-id", type=int, action="append", required=True)
    trajectory.set_defaults(handler=_run_oa_saved_trajectory)

    transverse_field = commands.add_parser("oa-transverse-field", help="compare transverse OA field samples with their baseline")
    for field in ("input", "baseline", "output-dir"):
        transverse_field.add_argument("--" + field, type=Path, required=True)
    transverse_field.set_defaults(handler=_run_oa_transverse_field)
    saved_transverse = commands.add_parser("oa-sample-saved-transverse-field", help="sample a published OA field model")
    for field in ("model-reference", "execution-environment", "workspace", "artifact-root"):
        saved_transverse.add_argument("--" + field, type=Path, required=True)
    saved_transverse.add_argument("--environment-profile", required=True)
    saved_transverse.set_defaults(handler=_run_oa_saved_transverse_field)
    working_point = commands.add_parser("oa-working-point-compare", help="compare two recorded OA working points")
    for field in ("inherited-manifest", "adjusted-manifest", "artifact-root"):
        working_point.add_argument("--" + field, type=Path, required=True)
    working_point.add_argument("--gap-mm", type=float, required=True)
    working_point.add_argument("--reserve-bytes", type=int, required=True)
    working_point.add_argument("--mother-count", type=int, default=5000)
    working_point.add_argument("--seed", type=int, default=20260827)
    working_point.add_argument("--resamples", type=int, default=1000)
    working_point.set_defaults(handler=_run_oa_working_point_comparison)
    residual = commands.add_parser("oa-connector-residual", help="compare recorded OA connector residuals")
    residual.add_argument("--request", type=Path, required=True)
    residual.add_argument("--artifact-root", type=Path, required=True)
    residual.add_argument("--reserve-bytes", type=int, required=True)
    residual.set_defaults(handler=_run_oa_connector_residual)
    ideal_source = commands.add_parser("oa-ideal-source", help="calculate one explicit OA ideal-field source configuration")
    preview_source = commands.add_parser("oa-ideal-source-preview", help="select OA ideal-field source inputs without running")
    for action in (ideal_source, preview_source):
        action.add_argument("--config", type=Path, required=True)
        action.add_argument("--input-root", type=Path, required=True)
        action.add_argument("--seed", type=int, required=True)
        action.add_argument("--receipt-root", type=Path)
        action.set_defaults(handler=_run_oa_ideal_source)
    for field in ("execution-environment", "workspace", "artifact-root"):
        ideal_source.add_argument("--" + field, type=Path, required=True)
    ideal_source.add_argument("--environment-profile", required=True)
    ideal_source.add_argument("--run-id", required=True)
    ideal_source.add_argument("--resume-from", type=Path)
    ideal_source.add_argument("--max-workers", type=int)

    closure = commands.add_parser("oa-longitudinal-closure", help="compare recorded OA longitudinal field and arrival diagnostics")
    for field in ("comsol-axis", "simion-axis", "comparison", "artifact-root"):
        closure.add_argument("--" + field, type=Path, required=True)
    closure.add_argument("--reserve-bytes", type=int, required=True)
    closure.set_defaults(handler=_run_oa_longitudinal_closure)

    truncation = commands.add_parser("oa-truncation", help="compare truncation in two recorded OA detector tables")
    for field in ("left", "right", "settings", "artifact-root"):
        truncation.add_argument("--" + field, type=Path, required=True)
    truncation.add_argument("--reserve-bytes", type=int, required=True)
    truncation.add_argument("--geometry", type=Path)
    truncation.add_argument("--left-label", default="COMSOL")
    truncation.add_argument("--right-label", default="SIMION")
    truncation.add_argument("--mass", type=float, default=524.0)
    truncation.set_defaults(handler=_run_oa_truncation)
    _add_rf_analysis_parsers(commands)
    events = commands.add_parser("mr-recorded-event-report", help="analyze one recorded MR SIMION flight")
    events.add_argument("--log", type=Path, required=True)
    events.add_argument("--recorded-input-manifest", type=Path, required=True)
    events.add_argument("--recorded-source-key", required=True, help="exact source member of the recorded manifest")
    events.add_argument("--output", type=Path, required=True)
    wehnelt = commands.add_parser("wehnelt-build-only", help="build and cold-reopen the unsolved Wehnelt model")
    wehnelt.add_argument("--baseline", type=Path, required=True)
    wehnelt.add_argument("--numerical-modes", type=Path, required=True)
    wehnelt.add_argument("--particle-count", type=int, required=True)
    wehnelt.add_argument("--execution-environment", type=Path, required=True)
    wehnelt.add_argument("--environment-profile", required=True)
    wehnelt.add_argument("--workspace", type=Path, required=True)
    wehnelt.add_argument("--artifact-root", type=Path, required=True)
    paired = commands.add_parser("paired-static-field", help="compare COMSOL and SIMION on one explicit static BVP")
    paired.add_argument("request", type=Path)
    paired.add_argument("--comsol-source", choices=("fresh", "saved_samples", "saved_model", "failed_prepared"), default="fresh")
    paired.add_argument("--source-manifest", type=Path)
    paired.add_argument("--execution-environment", type=Path, required=True)
    paired.add_argument("--profile", required=True)
    paired.add_argument("--workspace", type=Path, required=True)
    paired.add_argument("--artifact-root", type=Path, required=True)
    paired.add_argument("--run-id", required=True)
    paired.add_argument("--reserve-bytes", type=int, required=True)
    geometry = commands.add_parser("ip-geometry-compare", help="compare explicitly selected recorded IP geometries")
    response = commands.add_parser("ip-extraction-response", help="compare recorded IP length and lift-voltage response")
    for comparison in (geometry, response):
        comparison.add_argument("--request", type=Path, required=True)
        comparison.add_argument("--artifact-root", type=Path, required=True)
        comparison.add_argument("--reserve-bytes", type=int, required=True)
        comparison.set_defaults(handler=_run_ip_recorded_comparison)
    focus = commands.add_parser('ip-prism-focus', help='analyse focus from one sealed IP-Prism observation run')
    focus.add_argument('--source-run', type=Path, required=True)
    focus.add_argument('--analysis-contract', type=Path)
    focus.add_argument('--artifact-root', type=Path, required=True)
    focus.add_argument('--reserve-bytes', type=int, required=True)
    focus.set_defaults(handler=_run_ip_prism_focus)
    aperture = commands.add_parser('ip-prism-aperture', help='compare apertures using sealed IP-Prism observation runs')
    aperture.add_argument('--request', type=Path, required=True)
    aperture.add_argument('--artifact-root', type=Path, required=True)
    aperture.add_argument('--reserve-bytes', type=int, required=True)
    aperture.set_defaults(handler=_run_ip_prism_aperture)
    distance = commands.add_parser('ip-prism-distance-observations', help='analyse sealed IP-Prism distance observations')
    for field in ('source-run', 'artifact-root'):
        distance.add_argument('--' + field, type=Path, required=True)
    distance.add_argument('--reserve-bytes', type=int, required=True)
    distance.set_defaults(handler=_run_ip_prism_distance_observations)
    replay = commands.add_parser('ip-prism-assemble-replay', help='assemble a private workbench from recorded IP-Prism fields')
    for field in ('request', 'host-context', 'artifact-root'):
        replay.add_argument('--' + field, type=Path, required=True)
    replay.add_argument('--run-id', required=True)
    replay.set_defaults(handler=_run_ip_prism_replay_assembly)
    native = commands.add_parser("ion-processor-native", help="fly the explicit standalone ion processor release")
    native.add_argument("--source-profile", choices=("functional", "exploration"), default="functional")
    native.add_argument("--native-field-run", type=Path)
    replay = commands.add_parser("ion-processor-replay", help="finish missing complete units of a current IP release")
    replay.add_argument("--source-manifest", type=Path, required=True)
    for action in (native, replay):
        action.add_argument("--run-id", required=True)
        action.add_argument("--configuration-directory", type=Path)
        action.add_argument("--execution-environment", type=Path, required=True)
        action.add_argument("--environment-profile", required=True)
        action.add_argument("--workspace", type=Path, required=True)
        action.add_argument("--artifact-root", type=Path, required=True)
        action.set_defaults(handler=_run_ion_processor)
    gui_prepare = commands.add_parser("ip-gui-replay-prepare", help="prepare a native IP workbench for GUI replay")
    gui_prepare.add_argument("--baseline-run", type=Path, required=True)
    gui_prepare.add_argument("--repeat-fly-count", type=int, choices=(1, 2), default=1)
    gui_finalize = commands.add_parser("ip-gui-replay-finalize", help="finalize a stopped IP GUI replay")
    gui_finalize.add_argument("--replay-run", type=Path, required=True)
    gui_finalize.add_argument("--manual-gui-confirmed", action="store_true")
    for action in (gui_prepare, gui_finalize):
        action.add_argument("--host-context", type=Path, required=True)
        action.add_argument("--artifact-root", type=Path, required=True)
        action.add_argument("--run-id", required=True)
        action.set_defaults(handler=_run_ip_gui_replay)
    mr_commands = {
        "mr-mirror-family": "calculate an explicitly specified MR mirror family",
        "mr-timestep-convergence": "compare three explicitly recorded MR timestep runs",
        "mr-bunch-pulse-schedule": "freeze a complete recorded bunch safe-exit schedule",
        "mr-cad-delivery": "deliver CAD from the explicitly selected MR field and assembly",
    }
    for name, description in mr_commands.items():
        action = commands.add_parser(name, help=description)
        action.add_argument("--request", type=Path, required=True)
        action.add_argument("--artifact-root", type=Path, required=True)
        action.add_argument("--host-context", type=Path, required=True)
        action.add_argument("--run-id", required=True)
        action.add_argument("--reserve-bytes", type=int)
        action.set_defaults(handler=_run_mr_request)
    recover = commands.add_parser("recover-store-stage", help="finish an attributed terminal stage or Run publication")
    recover.add_argument("--artifact-root", type=Path, required=True)
    recover.add_argument("--project", required=True)
    recover.add_argument("--mode", required=True)
    recover.add_argument("--stage-asset-id")
    recover.add_argument("--store-run-id")
    recover.add_argument("--host-context", type=Path)
    recover.set_defaults(handler=_run_store_recovery)

    gas_flow = commands.add_parser("gas-flow", help="solve or re-export the explicit dual-cone gas model")
    gas_flow.add_argument("--compiled-inputs", type=Path)
    for name in ("baseline", "geometry", "science", "numerics", "environment"):
        gas_flow.add_argument("--" + name, type=Path)
    gas_flow.add_argument("--deployment", type=Path, required=True)
    gas_flow.add_argument("--workspace", type=Path, required=True)
    gas_flow.add_argument("--artifact-root", type=Path, required=True)
    gas_flow.add_argument("--engineering-profile", required=True)
    gas_flow.add_argument("--run-id")
    gas_flow.add_argument("--resume-reference", type=Path)
    validate = commands.add_parser("validate", help="resolve SI inputs and check supported capabilities")
    validate.add_argument("recipe")
    validate.add_argument("--artifact-root", help="Store holding explicitly referenced native evidence")
    run = commands.add_parser("run", help="trace a recipe and publish complete evidence")
    run.add_argument("recipe")
    run.add_argument("--artifact-root", required=True)
    run.add_argument("--source-revision", help="explicit repository SHA for provenance; never a cache invalidation key")
    for name in ("high-water-bytes", "low-water-bytes"):
        run.add_argument("--" + name, type=int)
    run.add_argument("--safety-bytes", type=int, default=0)
    run.add_argument("--reserve-bytes", type=int, default=0)
    run.add_argument("--tracing-execution", type=Path,
                     help="explicit JSON engineering controls for supported native tracing")
    batch = commands.add_parser("run-batch", help="preflight and run a reference TOML parameter expansion")
    batch.add_argument("parameters", type=Path)
    batch.add_argument("--artifact-root", required=True)
    batch.add_argument("--source-revision", help="explicit repository SHA for provenance")
    for command in (validate, run):
        command.add_argument("--execution-environment", help="explicit native machine deployment JSON")
        command.add_argument("--profile", help="named native engineering profile")
        command.add_argument("--workspace", help="existing native execution owner's workspace")
    results = commands.add_parser("results").add_subparsers(dest="results_command", required=True)
    inspect = results.add_parser("inspect", help="verify and recompute statistics from published data")
    inspect.add_argument("run_id")
    inspect.add_argument("--artifact-root", required=True)
    export_csv = results.add_parser("export-csv", help="export a verified typed product as an external CSV")
    from msplatform.results.export import CSV_KINDS

    export_csv.add_argument("--kind", required=True, choices=CSV_KINDS)
    export_csv.add_argument("--reference", required=True, type=Path, help="published result index or typed table, as required by --kind")
    export_csv.add_argument("--table", help="name of the table for products with multiple tables")
    export_csv.add_argument("--output", required=True, type=Path)
    export_csv.add_argument("--artifact-root", type=Path, help="required when reading directly from an ArtifactStore")
    export_csv.set_defaults(handler=_run_result_csv_export)
    gc = commands.add_parser("gc", help="collect only policy-eligible unprotected caches")
    gc.add_argument("--artifact-root", required=True)
    gc.add_argument("--target-bytes", type=int, default=0)
    for suffix in ("pre-pulse", "full-flight"):
        aperture = commands.add_parser(f"oa-recorded-aperture-{suffix}",
                                       help=f"compare the recorded {suffix} aperture observations")
        aperture.add_argument("--campaign", type=Path, required=True)
        aperture.add_argument("--source-manifest", action="append", required=True, metavar="RUN_ID=PATH")
        aperture.add_argument("--axial-width-threshold-mm", type=float, default=4.0)
        aperture.add_argument("--output", type=Path, required=True)
        aperture.set_defaults(handler=_run_oa_recorded_aperture)
    _add_rf_stationary_parser(commands)
    _add_rf_mass_filter_parser(commands)
    _add_rf_transport_request_parsers(commands)
    _add_simion_layout_registration_parser(commands)
    _add_oa_two_zone_parser(commands)
    return parser


def _run_ip_prism_focus(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.ip_prism_recorded import RecordedPrismFocusRequest
    from msplatform.storage import ArtifactStore

    request = RecordedPrismFocusRequest(args.source_run, analysis_contract=args.analysis_contract)
    root = request.validate_artifact_root(args.artifact_root)
    result = calculate(request, artifact_store=ArtifactStore(root), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def _run_ip_prism_aperture(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.ip_prism_aperture import RecordedPrismApertureRequest
    from msplatform.storage import ArtifactStore

    request = RecordedPrismApertureRequest(args.request)
    root = request.validate_artifact_root(args.artifact_root)
    result = calculate(request, artifact_store=ArtifactStore(root), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def _run_ip_prism_distance_observations(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
    from msplatform.storage import ArtifactStore

    request = RecordedPrismDistanceObservationsRequest(args.source_run)
    root = request.validate_artifact_root(args.artifact_root)
    result = calculate(request, artifact_store=ArtifactStore(root), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def _run_ip_prism_replay_assembly(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.inputs.ip_prism_replay import PrismReplayAssemblyRequest
    from msplatform.storage import ArtifactStore

    request = PrismReplayAssemblyRequest(args.request)
    context = execution_context_from_record(args.host_context)
    root = request.validate_artifact_root(args.artifact_root)
    result = calculate(request, context=context, artifact_store=ArtifactStore(root), run_id=args.run_id)
    return _report_native_stage_result(result)


def _run_ip_recorded_comparison(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.storage import ArtifactStore

    if args.command == "ip-geometry-compare":
        from msplatform.inputs.ip_geometry_comparison import read_geometry_comparison_request
        request = read_geometry_comparison_request(args.request)
    else:
        from msplatform.inputs.ip_extraction_response import read_extraction_response_request
        request = read_extraction_response_request(args.request)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Execute one explicit public capability through the single CLI."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if hasattr(args, "handler"):
            return args.handler(args)
        if args.command == "mr-recorded-event-report":
            return _run_mr_event_report(args)
        if args.command == "wehnelt-build-only":
            return _run_wehnelt_build_only(args)
        if args.command == "paired-static-field":
            return _run_paired_static_field(args)
        if args.command == "rf-stationary":
            return _run_rf_stationary(args)
        if args.command == "oa-two-zone":
            return _run_oa_two_zone(args)
        context = None
        if args.command in {"validate", "run"}:
            selected = (args.execution_environment, args.profile, args.workspace)
            if any(selected):
                if not all(selected):
                    raise ValueError("native deployment requires execution-environment, profile and workspace together")
                from msplatform.execution.context import load_environment
                context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.profile)
        if args.command == "validate":
            from msplatform.recipes import load_recipe
            from msplatform.tracing import preflight
            output = load_recipe(args.recipe).to_dict()
            if output["schema_version"] == 2:
                from msplatform.workflows.native_tracing import preflight_native
                from msplatform.storage import ArtifactStore
                store = ArtifactStore(args.artifact_root) if args.artifact_root else None
                output = {"resolved": output, "capabilities": preflight_native(
                    output, context=context, artifact_store=store)}
            else:
                if context is not None:
                    raise ValueError("reference validation does not consume a native deployment")
                preflight(output)
        elif args.command == "run":
            from msplatform.workflows.tracing import run_recipe
            controls = {}
            if args.tracing_execution is not None:
                from msplatform.io.strict_json import load_json_object
                controls["tracing_execution"] = load_json_object(args.tracing_execution)
            output = run_recipe(args.recipe, artifact_root=args.artifact_root,
                                high_water_bytes=args.high_water_bytes, low_water_bytes=args.low_water_bytes,
                                safety_bytes=args.safety_bytes, reserve_bytes=args.reserve_bytes,
                                source_revision=args.source_revision, context=context, **controls)
        elif args.command == "gas-flow":
            output = _run_gas_flow(args)
        elif args.command == "run-batch":
            from msplatform.compute.api import calculate_many
            from msplatform.compute.inputs import load_reference_requests
            requests = load_reference_requests(args.parameters)
            output = calculate_many(requests, artifact_root=args.artifact_root, source_revision=args.source_revision)
        elif args.command == "results":
            from msplatform.applications.tracing import inspect_results
            output = inspect_results(args.run_id, artifact_root=args.artifact_root)
        else:
            from msplatform.storage import ArtifactStore
            output = ArtifactStore(args.artifact_root).collect(target_bytes=args.target_bytes)
        print(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2))
        results = output if isinstance(output, list) else [output]
        failed = {"failed", "cancelled", "interrupted"}
        return int(any((result.get("summary") or {}).get("execution_status") in failed
                       for result in results if isinstance(result, dict)))
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        parser.exit(2, f"msplatform: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
