"""Installed command line for explicit inputs, calculations and published results."""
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
    from msplatform.compute.gas_flow import GasFlowRequest
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    paths = tuple(value.absolute() for value in
                  (args.baseline, args.geometry, args.science, args.numerics, args.environment))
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


def _run_paired_accelerator_pulse(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest
    from msplatform.execution.context import load_environment
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    author = file_record(args.request.resolve(strict=True), "required_evidence")
    predecessor = (file_record(args.predecessor_manifest.resolve(strict=True), "required_evidence")
                   if args.predecessor_manifest is not None else None)
    request = PairedAcceleratorPulseRequest(author, args.mode, predecessor)
    if args.reserve_bytes <= 0:
        raise ValueError("paired pulse requires a positive Store budget")
    if args.mode == "execute" and not (args.authorize_solver and args.execution_budget is not None):
        raise ValueError("pulse execution requires explicit solver authorization and an execution budget")
    if args.mode == "prepare" and (args.authorize_solver or args.execution_budget is not None):
        raise ValueError("pulse preparation does not consume solver authorization or an execution budget")
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.profile)
    result = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root),
                       run_id=args.run_id, committed_new_bytes=args.reserve_bytes,
                       solver_authorized=args.authorize_solver, execution_budget_path=args.execution_budget)
    return _report_native_stage_result(result)


def _run_reflectron_compensation(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.reflectron_compensation import ReflectronComparisonRequest, ReflectronCompensationRequest
    from msplatform.io.strict_json import load_json_object

    if args.command == "reflectron-compare":
        result = calculate(ReflectronComparisonRequest(**load_json_object(args.request)),
                           artifact_root=args.artifact_root)
    else:
        from msplatform.execution.context import load_environment
        from msplatform.storage import ArtifactStore

        request = ReflectronCompensationRequest(
            args.author, load_json_object(args.axis_samples), args.instance_id, args.output_name)
        context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.profile)
        result = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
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
    if args.output is not None:
        write_json_atomic(args.output, result)
    return _report_native_stage_result(result)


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


def _rf_analysis_actions():
    from msplatform.inputs.rf_recorded_comparison import (
        RFMassResponseComparisonRequest, RFNumericalConvergenceRequest,
    )
    from msplatform.applications import rf_transport_analysis as analysis

    return {
        "rf-numerical-convergence": (RFNumericalConvergenceRequest, ("baseline-manifest", "refined-manifest")),
        "rf-response-comparison": (RFMassResponseComparisonRequest, ("comsol-manifest", "simion-manifest", "l1-manifest")),
        "rf-cross-solver": (analysis.compare_rf_cross_solver, ("comsol-manifest", "simion-manifest")),
        "rf-reanalyze-finite": (analysis.reanalyze_finite_transport, ("parent-manifest", "budget")),
        "rf-reanalyze-interface": (analysis.reanalyze_interface_transport, ("parent-manifest", "limits")),
    }


def _rf_cli_context(args):
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    return (load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile),
            ArtifactStore(args.artifact_root.absolute()))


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
    if args.command in {"rf-numerical-convergence", "rf-response-comparison"}:
        from msplatform.compute.api import calculate

        result = calculate(function(**inputs), context=context, artifact_store=store, run_id=args.run_id)
    else:
        result = function(**inputs, context=context, artifact_store=store, run_id=args.run_id)
    if args.output is not None:
        write_json_atomic(args.output, result)
    return _report_native_stage_result(result)


def _run_rf_mass_filter_theory(args) -> int:
    from msplatform.compute.rf_mass_filter_l1 import evaluate_mass_filter_reference

    result = evaluate_mass_filter_reference(args.baseline, args.mode)
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    print("QUADRUPOLE_L0_REFERENCE=PASS")
    return 0


def _run_result_csv_export(args) -> int:
    from msplatform.applications.results_export import export_csv

    try:
        result = export_csv(args.kind, args.reference, args.output, table=args.table, artifact_root=args.artifact_root)
    except AssertionError as error:
        raise ValueError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))
    return 0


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

def _mr_request_types():
    from msplatform.inputs.mr_operations import (
        BunchPulseScheduleRequest, ExactKOperatingPointRequest, FixedGridVoltageCorrectionRequest,
        MirrorFamilyRequest, StripeOperatingSeedRequest, TimestepConvergenceRequest,
    )

    return {
        "mr-mirror-family": (MirrorFamilyRequest, ("contract",)),
        "mr-exact-k": (ExactKOperatingPointRequest, ("mirror_manifest", "contract")),
        "mr-stripe-seed": (StripeOperatingSeedRequest, ()),
        "mr-fixed-grid-correction": (FixedGridVoltageCorrectionRequest, (
            "coarse_refinement_run", "fixed_grid_run", "native_l1_run", "gamma_gradient_source_run",
            "source_correction_run", "secant_fixed_grid_run",
        )),
        "mr-timestep-convergence": (TimestepConvergenceRequest, ()),
        "mr-bunch-pulse-schedule": (BunchPulseScheduleRequest, (
            "bunch_source_manifest", "static_pilot_manifest", "pilot_trial_receipt", "pilot_log",
        )),
    }


def _calculate_reserved_native_request(args, request):
    from msplatform.compute.api import calculate
    from msplatform.execution.context import execution_context_from_record
    from msplatform.storage import ArtifactStore

    return calculate(request, context=execution_context_from_record(args.host_context),
                     artifact_store=ArtifactStore(args.artifact_root.absolute()), run_id=args.run_id,
                     committed_new_bytes=args.reserve_bytes)


def _run_mr_request(args) -> int:
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object

    if args.command == "mr-stripe-seed":
        from msplatform.inputs.mr_operations import read_stripe_seed_request

        request = read_stripe_seed_request(args.request)
    else:
        request_type, path_fields = _mr_request_types()[args.command]
        inputs = load_json_object(args.request)
        try:
            for field in path_fields:
                if inputs.get(field) is not None:
                    inputs[field] = Path(inputs[field])
            if args.command == "mr-timestep-convergence" and "run_manifests" in inputs:
                manifests = inputs["run_manifests"]
                if not isinstance(manifests, list) or len(manifests) != 3:
                    raise ValueError("timestep convergence requires three run manifests")
                inputs["run_manifests"] = tuple(Path(path) for path in manifests)
            request = request_type(**inputs)
        except TypeError as error:
            raise ValueError(f"invalid inputs for {args.command}: {error}") from error
    result = _calculate_reserved_native_request(args, request)
    if args.output is not None:
        write_json_atomic(args.output, result)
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


def _run_mr_condition_grid(args) -> int:
    from msplatform.inputs.mr_condition_grid import MrConditionGridRequest
    from msplatform.io.strict_json import load_json_object

    request = MrConditionGridRequest(
        input_path=args.conditions, context_path=args.condition_context, composition_plan_path=args.composition_plan,
        origin=args.origin, local_scope_path=args.local_scope, provider_reuse_map_path=args.provider_reuse_map,
        condition_reuse_map_path=args.condition_reuse_map,
        prior_checkpoint_record=load_json_object(args.prior_checkpoint) if args.prior_checkpoint else None,
    )
    result = _calculate_reserved_native_request(args, request)
    return _report_native_stage_result(result)


def _add_mr_request_parsers(commands):
    for name in _mr_request_types():
        action = commands.add_parser(name, help=name.removeprefix("mr-").replace("-", " "))
        action.add_argument("--request", type=Path, required=True, help="explicit scientific request JSON")
        action.add_argument("--host-context", type=Path, required=True)
        action.add_argument("--artifact-root", type=Path, required=True)
        action.add_argument("--run-id")
        action.add_argument("--reserve-bytes", type=int)
        action.add_argument("--output", type=Path, help="optionally save the calculation receipt")
        action.set_defaults(handler=_run_mr_request)
    target = commands.add_parser("mr-target-operating-point", help="calculate exact K and then its Stripe seed")
    target.add_argument("--request", type=Path, required=True)
    target.add_argument("--host-context", type=Path, required=True)
    target.add_argument("--artifact-root", type=Path, required=True)
    target.add_argument("--output", type=Path)
    target.set_defaults(handler=_run_mr_target)
    grid = commands.add_parser("mr-condition-grid", help="calculate explicitly selected ordered MR conditions")
    for field in ("conditions", "condition-context", "composition-plan", "host-context", "artifact-root"):
        grid.add_argument("--" + field, type=Path, required=True)
    for field in ("local-scope", "provider-reuse-map", "condition-reuse-map", "prior-checkpoint"):
        grid.add_argument("--" + field, type=Path)
    grid.add_argument("--origin", required=True, help="first condition's YYYYMMDD_HHMMSS run identity")
    grid.add_argument("--run-id", required=True, help="unique enclosing calculation ID")
    grid.add_argument("--reserve-bytes", type=int)
    grid.set_defaults(handler=_run_mr_condition_grid)
    events = commands.add_parser("mr-recorded-event-report", help="analyze one recorded MR SIMION flight")
    events.add_argument("--log", type=Path, required=True)
    events.add_argument("--recorded-input-manifest", type=Path, required=True)
    events.add_argument("--recorded-source-key", required=True, help="exact source member of the recorded manifest")
    events.add_argument("--output", type=Path, required=True)
    events.set_defaults(handler=_run_mr_event_report)


def _run_mr_target(args) -> int:
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore
    from msplatform.compute.mr_analysis import compose_target_operating_point

    document = load_json_object(args.request)
    expected = {"mirror_manifest", "accelerator_contract", "accelerator_geometry_profile_id"}
    if not expected <= document.keys() or document.keys() - (expected | {"contract", "chain_stamp"}):
        raise ValueError("target operating point requires mirror and accelerator sources and their profile")
    for key in ("mirror_manifest", "accelerator_contract", "contract"):
        if document.get(key) is not None:
            if not isinstance(document[key], str):
                raise ValueError(f"target operating point requires a path for {key}")
            document[key] = Path(document[key])
    result = compose_target_operating_point(**document,
        context=execution_context_from_record(args.host_context),
        artifact_store=ArtifactStore(args.artifact_root.absolute()))
    if args.output is not None:
        write_json_atomic(args.output, result)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_simion_layout_registration(args) -> int:
    from msplatform.compute.simion_layout_registration import SimionLayoutPlaceholderRequest, SimionLayoutRegistrationRequest

    request = (SimionLayoutPlaceholderRequest(args.layout_kind) if args.command == "prepare-simion-layout-seed"
        else SimionLayoutRegistrationRequest(args.source_iob, args.source_con, args.source_artifact_project_root,
                                            args.confirm_gui_created_and_reopened, args.layout_kind))
    result = _calculate_reserved_native_request(args, request)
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


def _run_oa_mr_continuous(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    request = OaMrContinuousFlightRequest(file_record(args.request.resolve(strict=True), "required_evidence"))
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()))
    if args.output is not None:
        write_json_atomic(args.output, result)
    return _report_native_stage_result(result)


def _run_oa_mr_timing(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_mr_timing import OaMrTimingDiagnosticsRequest

    result = calculate(OaMrTimingDiagnosticsRequest(args.run_directory))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_ideal_grid(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_ideal_grid import NativeIdealGridCheckRequest
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    request = NativeIdealGridCheckRequest(load_json_object(args.evaluation_reference))
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       run_id=args.run_id, committed_new_bytes=args.reserve_bytes)
    if args.output is not None:
        write_json_atomic(args.output, result)
    return _report_native_stage_result(result)


def _run_oa_field_diagnostic(args) -> int:
    from msplatform.components.single_reflection_oa_tof.field_diagnostics import OaDiagnosticSourceAnchor, OaSweepSource
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_field_diagnostics import OaFieldSweepRequest, OaIdealFieldMatrixRequest
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    sweep = args.command == "oa-field-sweep"
    source_type = OaSweepSource if sweep else OaDiagnosticSourceAnchor
    request_options = {field: getattr(args, field) for field in (
        "particle_count", "seed", "trajectory_quality", "detector_radius_mm",
    ) if getattr(args, field) is not None}
    if args.source is not None:
        request_options["source"] = source_type(**load_json_object(args.source))
    reference = load_json_object(args.runtime_reference)
    if sweep:
        cases = load_json_object(args.cases)
        if set(cases) != {"cases"} or not isinstance(cases["cases"], list):
            raise ValueError("field sweep cases file requires one cases array")
        request = OaFieldSweepRequest(reference, tuple(cases["cases"]), **request_options)
    else:
        request = OaIdealFieldMatrixRequest(reference, **request_options)
    result = calculate(request, context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       run_id=args.run_id, committed_new_bytes=args.reserve_bytes)
    if args.output is not None:
        write_json_atomic(args.output, result)
    return _report_native_stage_result(result)


def _run_oa_focus_design(args) -> int:
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.applications.oa_focus_model import prepare_focus_design

    result = prepare_focus_design(args.request, args.release_spec)
    if args.output is not None:
        write_json_atomic(args.output, result)
    else:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_focus_request(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_focus import (
        FocusAdjustmentRequest, FocusControllerRequest, FocusFieldContrastRequest, FocusMrHandoffRequest,
    )
    from msplatform.inputs.oa_focus_request import FocusFlightRequest
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    inputs = load_json_object(args.request)
    if "runtime_controller" in inputs:
        inputs["runtime_controller"] = Path(inputs["runtime_controller"])
    if args.command == "oa-focus-controller" and "mesh_mm_per_gu" in inputs:
        if not isinstance(inputs["mesh_mm_per_gu"], list):
            raise ValueError("mesh_mm_per_gu must be an explicit three-axis array")
        inputs["mesh_mm_per_gu"] = tuple(inputs["mesh_mm_per_gu"])
    request_type = {
        "oa-focus-controller": FocusControllerRequest,
        "oa-focus-flight": FocusFlightRequest,
        "oa-focus-adjustment": FocusAdjustmentRequest,
        "oa-focus-field-contrast": FocusFieldContrastRequest,
        "oa-focus-mr-handoff": FocusMrHandoffRequest,
    }[args.command]
    options = {name: getattr(args, name) for name in ("trial_run_prefix", "contrast_run_prefix")
               if getattr(args, name, None) is not None}
    result = calculate(request_type(**inputs), context=execution_context_from_record(args.host_context),
                       artifact_store=ArtifactStore(args.artifact_root.absolute()), run_id=args.run_id, **options)
    if args.output is not None:
        write_json_atomic(args.output, result)
    return _report_native_stage_result(result)


def _run_oa_focus_recorded(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_focus import FocusAdjustmentStepRequest, FocusTraceAnalysisRequest
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    request_type = (FocusTraceAnalysisRequest if args.command == "oa-focus-analyze-trace"
                    else FocusAdjustmentStepRequest)
    request = request_type(**load_json_object(args.request))
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_simion_census(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest

    result = calculate(SimionDetectorAnalysisRequest(
        log_path=args.log,
        ion_path=args.ion_file,
        mode=args.mode,
        distribution=args.distribution,
        detector_radius_mm=args.detector_radius_mm,
        allow_incomplete_census=args.allow_incomplete_census,
    ))
    print(json.dumps(result["summary"], ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_field_reanalysis(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.compute.oa_field_reanalysis import OaFieldSweepReanalysisRequest, OaIdealFieldMatrixReanalysisRequest
    from msplatform.io.manifest_records import file_record
    from msplatform.storage import ArtifactStore

    request_type = (OaFieldSweepReanalysisRequest if args.command == "oa-reanalyze-field-sweep"
                    else OaIdealFieldMatrixReanalysisRequest)
    request = request_type(file_record(args.source_manifest.resolve(strict=True), "required_evidence"),
                           detector_radius_mm=args.detector_radius_mm)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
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


def _run_oa_axial_ideal_closure(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_longitudinal_closure import OaAxialIdealClosureRequest

    receipt = calculate(OaAxialIdealClosureRequest(args.contract, args.output))
    print(f"AXIAL_IDEAL_ARM8_ANALYTIC_CLOSURE={receipt['status'].upper()}")
    print(f"RECEIPT={args.output.resolve()}")
    return 0 if receipt["all_assertions_passed"] else 1


def _run_oa_transverse_field(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_transverse_field import TransverseFieldRequest
    from msplatform.storage import ArtifactStore

    result = calculate(
        TransverseFieldRequest(args.source_manifest or args.historical_csv, args.baseline,
                               historical_csv=args.historical_csv is not None),
        artifact_store=ArtifactStore(args.artifact_root.absolute()),
        budget_bytes=args.reserve_bytes,
    )
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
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


def _run_oa_grid_phase(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_grid_phase import OaGridPhaseRequest
    from msplatform.storage import ArtifactStore

    result = calculate(
        OaGridPhaseRequest(args.manifest, args.robustness_reference),
        artifact_store=ArtifactStore(args.artifact_root.absolute()),
        budget_bytes=args.reserve_bytes,
    )
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_oa_ideal_source(args) -> int:
    from msplatform.inputs.oa_ideal_source import OaIdealSourceRequest

    request = OaIdealSourceRequest(args.config, args.input_root, args.seed, args.receipt_root)
    if args.command == "oa-ideal-source-preview":
        from msplatform.compute.api import preview_oa_ideal_source

        result = preview_oa_ideal_source(request)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    from msplatform.compute.api import calculate
    from msplatform.execution.context import load_environment
    from msplatform.storage import ArtifactStore

    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    result = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       run_id=args.run_id, resume_from=args.resume_from, max_workers=args.max_workers)
    return _report_native_stage_result(result)


def _run_oa_midgrid_comparison(args) -> int:
    from functools import partial
    from msplatform.applications import oa_midgrid_comparison as comparison
    from msplatform.applications.oa_midgrid import evaluate_midgrid_point
    from msplatform.execution.context import execution_context_from_record
    from msplatform.io.strict_json import load_json_object
    from msplatform.results.simion_layout_registration import OA_LAYOUT_KIND, read_layout_registration
    from msplatform.storage import ArtifactStore

    if args.existing_comparison_run is not None and (args.status or args.inspect_run is not None):
        raise ValueError("--existing-comparison-run applies to a new comparison submission")
    if args.inspect_run is not None:
        if args.artifact_root is None or args.table is not None:
            raise ValueError("--inspect-run requires --artifact-root and does not take --table")
    elif args.table is None:
        raise ValueError("a midgrid comparison requires an explicit --table")
    if args.inspect_run is not None or args.status:
        store = None
        if args.artifact_root is not None:
            if not (args.artifact_root / ".msplatform-store").is_file():
                raise ValueError("midgrid inspection requires an existing ArtifactStore")
            store = ArtifactStore(args.artifact_root.absolute())
        if args.inspect_run is not None:
            result = comparison.inspect_midgrid_comparison(store, args.inspect_run)
        else:
            result = comparison.read_midgrid_table_status(args.table, artifact_store=store)
    else:
        required = ("selection_id", "science_root", "artifact_root", "reserve_bytes", "host_context", "simion_exe", "layout_reference")
        missing = ["--" + field.replace("_", "-") for field in required if getattr(args, field) is None]
        if missing:
            raise ValueError("submission requires " + ", ".join(missing))
        read_layout_registration(load_json_object(args.layout_reference), expected_layout_kind=OA_LAYOUT_KIND)
        context = execution_context_from_record(args.host_context)
        store = ArtifactStore(args.artifact_root.absolute())
        submit_point = partial(evaluate_midgrid_point, simion_executable=args.simion_exe,
                                layout_reference_path=args.layout_reference, artifact_store=store,
                                context=context)
        path, result = comparison.evaluate_midgrid_table(args.table, args.selection_id, point_id=args.point_id,
            run_all=args.all, artifact_store=store, budget_bytes=args.reserve_bytes, science_root=args.science_root,
            submit_point=submit_point, existing_comparison=args.existing_comparison_run)
        print(json.dumps({"summary_path": str(path), **result}, ensure_ascii=False, allow_nan=False, indent=2))
        return 0 if result["status"] == "success" else 1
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


def _add_oa_diagnostics_and_recovery_parsers(commands):
    continuous = commands.add_parser("oa-mr-continuous", help="fly the original particle cohort through OA and MR")
    for field in ("request", "host-context", "artifact-root"):
        continuous.add_argument("--" + field, type=Path, required=True)
    continuous.add_argument("--output", type=Path)
    continuous.set_defaults(handler=_run_oa_mr_continuous)
    timing = commands.add_parser("oa-mr-timing", help="read timing diagnostics from one sealed continuous run")
    timing.add_argument("--run-directory", type=Path, required=True)
    timing.set_defaults(handler=_run_oa_mr_timing)

    ideal_grid = commands.add_parser("oa-ideal-grid", help="audit the ideal grid of one published OA evaluation")
    for field in ("evaluation-reference", "host-context", "artifact-root"):
        ideal_grid.add_argument("--" + field, type=Path, required=True)
    ideal_grid.add_argument("--run-id", required=True)
    ideal_grid.add_argument("--reserve-bytes", type=int, required=True)
    ideal_grid.add_argument("--output", type=Path)
    ideal_grid.set_defaults(handler=_run_oa_ideal_grid)

    sweep = commands.add_parser("oa-field-sweep", help="fly explicit field intervention variants on a published OA model")
    sweep.add_argument("--cases", type=Path, required=True)
    matrix = commands.add_parser("oa-ideal-field-matrix", help="compare the declared OA ideal field matrix")
    census = commands.add_parser("oa-simion-census", help="summarize recorded SIMION detector crossings")
    census.add_argument("--log", type=Path, required=True)
    census.add_argument("--ion-file", type=Path, required=True)
    census.add_argument("--mode", required=True)
    census.add_argument("--distribution", required=True)
    census.add_argument("--detector-radius-mm", type=float, default=40.0)
    census.add_argument("--allow-incomplete-census", action="store_true")
    census.set_defaults(handler=_run_oa_simion_census)
    for diagnostic in (sweep, matrix):
        for field in ("runtime-reference", "host-context", "artifact-root"):
            diagnostic.add_argument("--" + field, type=Path, required=True)
        diagnostic.add_argument("--run-id", required=True)
        diagnostic.add_argument("--reserve-bytes", type=int, required=True)
        diagnostic.add_argument("--source", type=Path)
        diagnostic.add_argument("--output", type=Path)
        diagnostic.add_argument("--particle-count", type=int)
        diagnostic.add_argument("--seed", type=int)
        diagnostic.add_argument("--trajectory-quality", type=int)
        diagnostic.add_argument("--detector-radius-mm", type=float)
        diagnostic.set_defaults(handler=_run_oa_field_diagnostic)

    focus = commands.add_parser("oa-focus-flight", help="fly one explicit OA focus condition with a prepared response bank")
    adjustment = commands.add_parser("oa-focus-adjustment", help="adjust OA focus within an explicit trial budget")
    adjustment.add_argument("--trial-run-prefix")
    contrast = commands.add_parser("oa-focus-field-contrast", help="compare fixed ideal and native OA focus arms")
    contrast.add_argument("--contrast-run-prefix")
    controller = commands.add_parser("oa-focus-controller", help="prepare the selected OA response bank")
    handoff = commands.add_parser("oa-focus-mr-handoff", help="bind one accepted OA focus flight to its MR field source")
    for action in (focus, adjustment, contrast, controller, handoff):
        for field in ("request", "host-context", "artifact-root"):
            action.add_argument("--" + field, type=Path, required=True)
        action.add_argument("--run-id", required=True)
        action.add_argument("--output", type=Path)
        action.set_defaults(handler=_run_oa_focus_request)
    focus_design = commands.add_parser("oa-focus-design", help="derive the OA focus design from explicit author inputs")
    focus_design.add_argument("--request", type=Path, required=True)
    focus_design.add_argument("--release-spec", type=Path, required=True)
    focus_design.add_argument("--output", type=Path)
    focus_design.set_defaults(handler=_run_oa_focus_design)
    for name, purpose in (
        ("oa-focus-analyze-trace", "analyze one sealed native focus trace"),
        ("oa-focus-adjustment-step", "publish one focus adjustment from recorded trials"),
    ):
        recorded = commands.add_parser(name, help=purpose)
        recorded.add_argument("request", type=Path)
        recorded.add_argument("--artifact-root", type=Path, required=True)
        recorded.set_defaults(handler=_run_oa_focus_recorded)

    for name in ("oa-reanalyze-field-sweep", "oa-reanalyze-ideal-field-matrix"):
        reanalysis = commands.add_parser(name, help="reanalyze sealed OA field observations without a native run")
        reanalysis.add_argument("--source-manifest", type=Path, required=True)
        reanalysis.add_argument("--artifact-root", type=Path, required=True)
        reanalysis.add_argument("--reserve-bytes", type=int, required=True)
        reanalysis.add_argument("--detector-radius-mm", type=float, default=40.0)
        reanalysis.set_defaults(handler=_run_oa_field_reanalysis)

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

    closure = commands.add_parser("oa-longitudinal-closure", help="compare recorded OA longitudinal field and arrival diagnostics")
    for field in ("comsol-axis", "simion-axis", "comparison", "artifact-root"):
        closure.add_argument("--" + field, type=Path, required=True)
    closure.add_argument("--reserve-bytes", type=int, required=True)
    closure.set_defaults(handler=_run_oa_longitudinal_closure)

    axial = commands.add_parser("oa-axial-ideal-closure", help="evaluate the OA axial ideal analytic closure")
    axial.add_argument("contract", type=Path)
    axial.add_argument("--output", type=Path, required=True)
    axial.set_defaults(handler=_run_oa_axial_ideal_closure)

    transverse_field = commands.add_parser("oa-transverse-field", help="compare transverse OA field samples with their baseline")
    samples = transverse_field.add_mutually_exclusive_group(required=True)
    samples.add_argument("--source-manifest", type=Path, help="published current OA transverse sampling run manifest")
    samples.add_argument("--historical-csv", type=Path, help="explicit historical/research sample table")
    for field in ("baseline", "artifact-root"):
        transverse_field.add_argument("--" + field, type=Path, required=True)
    transverse_field.add_argument("--reserve-bytes", type=int, required=True)
    transverse_field.set_defaults(handler=_run_oa_transverse_field)
    saved_transverse = commands.add_parser("oa-sample-saved-transverse-field", help="sample a published OA field model")
    for field in ("model-reference", "execution-environment", "workspace", "artifact-root"):
        saved_transverse.add_argument("--" + field, type=Path, required=True)
    saved_transverse.add_argument("--environment-profile", required=True)
    saved_transverse.set_defaults(handler=_run_oa_saved_transverse_field)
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

    grid_phase = commands.add_parser("oa-grid-phase", help="compare recorded OA grid-phase and crop samples")
    grid_phase.add_argument("--manifest", type=Path, required=True)
    grid_phase.add_argument("--artifact-root", type=Path, required=True)
    grid_phase.add_argument("--reserve-bytes", type=int, required=True)
    grid_phase.add_argument("--robustness-reference", type=Path)
    grid_phase.set_defaults(handler=_run_oa_grid_phase)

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

    midgrid = commands.add_parser("oa-midgrid-comparison", help="compare independently calculated OA midgrid voltage points")
    selection = midgrid.add_mutually_exclusive_group(required=True)
    selection.add_argument("--all", action="store_true")
    selection.add_argument("--point-id")
    selection.add_argument("--status", action="store_true")
    selection.add_argument("--inspect-run")
    for field in ("table", "science-root", "artifact-root", "host-context", "simion-exe", "layout-reference"):
        midgrid.add_argument("--" + field, type=Path)
    midgrid.add_argument("--selection-id")
    midgrid.add_argument("--reserve-bytes", type=int)
    midgrid.add_argument("--existing-comparison-run")
    midgrid.set_defaults(handler=_run_oa_midgrid_comparison)

    recover = commands.add_parser("recover-store-stage", help="finish an attributed terminal stage or Run publication")
    recover.add_argument("--artifact-root", type=Path, required=True)
    recover.add_argument("--project", required=True)
    recover.add_argument("--mode", required=True)
    recover.add_argument("--stage-asset-id")
    recover.add_argument("--store-run-id")
    recover.add_argument("--host-context", type=Path)
    recover.set_defaults(handler=_run_store_recovery)


def _add_oa_two_zone_parser(commands):
    parser = commands.add_parser("oa-two-zone", help="calculate the independent two-zone OA model")
    actions = parser.add_subparsers(dest="oa_action", required=True)
    comsol = actions.add_parser("solve-comsol", help="solve and save the COMSOL model with the explicit particle source")
    for name in ("resolved-contract", "analysis-contract", "source-ion", "source-validation"):
        comsol.add_argument("--" + name, type=Path, required=True)
    simion = actions.add_parser("evaluate-simion", help="evaluate the original two-zone N100 transport")
    for name in ("resolved-contract", "baseline", "source-ion", "source-validation", "layout-reference"):
        simion.add_argument("--" + name, type=Path, required=True)
    for action in (comsol, simion):
        action.add_argument("--particle-seed", type=int, required=True)
    simion.add_argument("--pa-producer", type=Path, nargs=2, action="append", default=(),
                        metavar=("PUBLISHED_MANIFEST", "PRODUCER_RECEIPT"))
    simion.add_argument("--handoff-artifact-root", type=Path)
    for action in (comsol, simion):
        action.add_argument("--execution-environment", type=Path, required=True)
        action.add_argument("--environment-profile", required=True)
        action.add_argument("--workspace", type=Path, required=True)
        action.add_argument("--artifact-root", type=Path, required=True)


def _run_oa_two_zone(args) -> int:
    from msplatform.compute.api import calculate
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
            layout_reference=load_json_object(args.layout_reference), particle_seed=args.particle_seed,
            pa_producer_handoffs=tuple(tuple(path.resolve(strict=True) for path in pair) for pair in args.pa_producer),
            handoff_artifact_root=args.handoff_artifact_root,
        )
    else:
        raise ValueError("unsupported two-zone OA calculation")
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    product = calculate(request, context=context, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps(product.reference, ensure_ascii=False, allow_nan=False, indent=2))
    return int(product.producer["status"] != "success")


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


def _add_ion_processor_parsers(commands):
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
    recorded = commands.add_parser("ion-processor-analyze", help="publish analysis of a recorded complete IP cohort")
    for field in ("source-manifest", "artifact-root"):
        recorded.add_argument("--" + field, type=Path, required=True)
    recorded.add_argument("--reserve-bytes", type=int, required=True)
    recorded.set_defaults(handler=_run_ion_processor_analysis)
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
    aperture = commands.add_parser('ip-prism-aperture', help='compare apertures using sealed IP-Prism observation runs')
    aperture.add_argument('--request', type=Path, required=True)
    distance = commands.add_parser('ip-prism-distance-observations', help='analyse sealed IP-Prism distance observations')
    distance.add_argument('--source-run', type=Path, required=True)
    for analysis, handler in ((focus, _run_ip_prism_focus), (aperture, _run_ip_prism_aperture),
                              (distance, _run_ip_prism_distance_observations)):
        analysis.add_argument('--artifact-root', type=Path, required=True)
        analysis.add_argument('--reserve-bytes', type=int, required=True)
        analysis.set_defaults(handler=handler)
    replay = commands.add_parser('ip-prism-assemble-replay', help='assemble a private workbench from recorded IP-Prism fields')
    for field in ('request', 'host-context', 'artifact-root'):
        replay.add_argument('--' + field, type=Path, required=True)
    replay.add_argument('--run-id', required=True)
    replay.set_defaults(handler=_run_ip_prism_replay_assembly)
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


def _publish_ip_prism_analysis(args, request) -> int:
    from msplatform.compute.api import calculate
    from msplatform.storage import ArtifactStore

    root = request.validate_artifact_root(args.artifact_root)
    result = calculate(request, artifact_store=ArtifactStore(root), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def _run_ip_prism_focus(args) -> int:
    from msplatform.inputs.ip_prism_recorded import RecordedPrismFocusRequest

    return _publish_ip_prism_analysis(args, RecordedPrismFocusRequest(args.source_run, analysis_contract=args.analysis_contract))


def _run_ip_prism_aperture(args) -> int:
    from msplatform.inputs.ip_prism_aperture import RecordedPrismApertureRequest

    return _publish_ip_prism_analysis(args, RecordedPrismApertureRequest(args.request))


def _run_ip_prism_distance_observations(args) -> int:
    from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest

    return _publish_ip_prism_analysis(args, RecordedPrismDistanceObservationsRequest(args.source_run))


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


def _run_sds_collision_source(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
    from msplatform.storage import ArtifactStore

    request = SDSCollisionSourceRequest(source_reference_path=args.source_reference,
                                        interface_path=args.interface, output_dir=args.output_dir)
    receipt = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()))
    print(json.dumps({**receipt, "manifest": str(receipt["manifest"])},
                     ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _run_sds_preparation(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
    from msplatform.storage import ArtifactStore

    common = dict(output_dir=args.output_dir, resolved_path=args.resolved, numerics_path=args.numerics,
                  science_path=args.science, interface_path=args.interface, environment_path=args.environment,
                  placement_path=args.placement, simion_exe=args.simion_exe)
    if args.command == "sds-prepare-collisionless":
        request = C0InputPreparationRequest(**common)
    else:
        request = SDSUniformInputPreparationRequest(
            **common, gas_science_path=args.gas_science, source_spec_path=args.source_spec,
            uniform_spec_path=args.uniform_spec, collision_sds_dir=args.collision_sds_dir,
            source_to_device_path=args.source_to_device,
        )
    options = {"artifact_store": ArtifactStore(args.artifact_root.absolute())} if args.artifact_root else {}
    receipt = calculate(request, **options)
    print(json.dumps(receipt, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _add_sds_preparation_commands(commands) -> None:
    collisionless = commands.add_parser("sds-prepare-collisionless", help="prepare the fixed dual-cone C0 input files")
    uniform = commands.add_parser("sds-prepare-uniform", help="prepare the explicit uniform-rear SDS input files")
    for parser in (collisionless, uniform):
        for option in ("output-dir", "resolved", "numerics", "science", "interface", "environment"):
            parser.add_argument("--" + option, type=Path, required=True)
        for option in ("placement", "simion-exe", "artifact-root"):
            parser.add_argument("--" + option, type=Path)
        parser.set_defaults(handler=_run_sds_preparation)
    for option in ("gas-science", "source-spec", "uniform-spec", "collision-sds-dir"):
        uniform.add_argument("--" + option, type=Path, required=True)
    uniform.add_argument("--source-to-device", type=Path)


def _run_oa_source_diagnostic(args) -> int:
    from contextlib import ExitStack

    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_source_assessment import (
        OaAxialFocusabilityRequest, OaRealFieldSelectionRequest, OaSourceAssessmentRequest,
        OaSourceConditionComparisonRequest, parse_axial_designs,
    )
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.io.strict_json import parse_json_object
    from msplatform.storage import ArtifactStore

    with ExitStack() as held:
        if args.command == 'oa-source-assess':
            request = OaSourceAssessmentRequest(
                file_record(args.state_table.resolve(strict=True), 'required_evidence'), args.source_id, args.cohort_salt,
                args.mother_particle_count, args.time_series_sample_index, args.bootstrap_replicates, args.bootstrap_seed,
            )
        elif args.command == 'oa-source-compare':
            request = OaSourceConditionComparisonRequest(args.first_run_id, args.second_run_id)
        elif args.command == 'oa-recorded-field-selection':
            request = OaRealFieldSelectionRequest(args.source_run_id,
                file_record(args.pool.resolve(strict=True), 'required_evidence'),
                file_record(args.paired_observations.resolve(strict=True), 'required_evidence'),
                tuple(args.state_scale))
        else:
            designs = args.designs.resolve(strict=True)
            held.enter_context(guarded_input_records((file_record(designs, 'required_evidence'),)))
            author = parse_json_object(designs.read_bytes(), source=str(designs))
            request = OaAxialFocusabilityRequest(
                args.first_run_id, args.second_run_id, parse_axial_designs(author), author['mass_to_charge_th'],
                bootstrap_replicates=args.bootstrap_replicates, bootstrap_seed=args.bootstrap_seed,
                claim_target=args.claim_target,
            )
        result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()), budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


def _add_oa_source_diagnostic_parsers(commands):
    source = commands.add_parser('oa-source-assess', help='diagnose an explicit recorded pre-pulse source')
    source.add_argument('--state-table', type=Path, required=True)
    for field in ('source-id', 'cohort-salt'):
        source.add_argument('--' + field, required=True)
    source.add_argument('--mother-particle-count', type=int, required=True)
    source.add_argument('--time-series-sample-index', type=int)
    pair = commands.add_parser('oa-source-compare', help='compare two published source diagnoses')
    field_selection = commands.add_parser('oa-recorded-field-selection',
                                           help='rank fields with published source covariance and recorded trajectory pairs')
    field_selection.add_argument('--source-run-id', required=True)
    field_selection.add_argument('--pool', type=Path, required=True)
    field_selection.add_argument('--paired-observations', type=Path, required=True)
    field_selection.add_argument('--state-scale', type=float, nargs=6, required=True,
                                 metavar=('X', 'Y', 'Z', 'VX', 'VY', 'VZ'))
    focus = commands.add_parser('oa-axial-focusability', help='evaluate declared axial designs on two recorded sources')
    focus.add_argument('--designs', type=Path, required=True)
    focus.add_argument('--claim-target', choices=('source_weighted_focus_prediction', 'additional_control_direction'),
                       default='source_weighted_focus_prediction')
    for action in (source, focus):
        action.add_argument('--bootstrap-replicates', type=int, default=200)
        action.add_argument('--bootstrap-seed', type=int, default=20260825)
    for action in (pair, focus):
        action.add_argument('--first-run-id', required=True)
        action.add_argument('--second-run-id', required=True)
    for action in (source, pair, focus, field_selection):
        action.add_argument('--artifact-root', type=Path, required=True)
        action.add_argument('--reserve-bytes', type=int, required=True)
        action.set_defaults(handler=_run_oa_source_diagnostic)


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


def _recorded_report_output(path, source_paths):
    output = path.resolve()
    if any(output.is_relative_to(source.resolve().parent) for source in source_paths if source is not None):
        raise ValueError("the report must be written outside its recorded source directories")
    return output


def _run_oa_recorded_axis_compare(args) -> int:
    from msplatform.applications.oa_recorded_axis import compare_recorded_axis_sources
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record

    sources = {
        "square_manifest": args.square_manifest,
        "cylindrical_manifest": args.cylindrical_manifest,
        "square_trajectory_manifest": args.square_trajectory_manifest,
        "cylindrical_trajectory_manifest": args.cylindrical_trajectory_manifest,
    }
    output = _recorded_report_output(args.output, sources.values())
    report = compare_recorded_axis_sources(
        **{name: file_record(path, "required_evidence") if path is not None else None
           for name, path in sources.items()}
    )
    write_json_atomic(output, report)
    print(f"OA_RECORDED_AXIS_REPORT={output}")
    return 0


def _run_oa_recorded_c3_compare(args) -> int:
    from msplatform.applications.oa_recorded_c3 import compare_recorded_c3_sources
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record

    def paths_by_scale(items):
        paths = {}
        for item in items:
            label, separator, path = item.partition("=")
            if not separator or not path:
                raise ValueError("recorded C3 manifests require SCALE=PATH")
            scale = float(label)
            if scale not in (-2, -1, 0, 1, 2) or scale in paths:
                raise ValueError("recorded C3 manifest scales must be distinct members of -2, -1, 0, 1, 2")
            paths[scale] = Path(path)
        return paths

    flights = paths_by_scale(args.flight_manifest)
    axes = paths_by_scale(args.axis_manifest or ())
    output = _recorded_report_output(args.output, (*flights.values(), *axes.values()))
    report = compare_recorded_c3_sources(
        flight_manifests={scale: file_record(path, "required_evidence") for scale, path in flights.items()},
        axis_manifests={scale: file_record(path, "required_evidence") for scale, path in axes.items()} or None,
        bootstrap_seed=args.bootstrap_seed,
        bootstrap_replicates=args.bootstrap_replicates,
        axis_reference_derivative_ns_per_h=args.axis_reference_derivative_ns_per_h,
        dt_us_values=tuple(args.axis_reference_dt_us or (1e-4, 5e-5, 2.5e-5)),
    )
    write_json_atomic(output, report)
    print(f"OA_RECORDED_C3_REPORT={output}")
    return 0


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


def _add_layout_verification_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("root", type=Path, help="artifact total root, above owner collections")
    parser.add_argument("--historical", action="store_true", help="inspect only read-only projects/common history")
    parser.add_argument("--verify-hashes", action="store_true")
    parser.add_argument("--archived-releases-only", action="store_true")
    parser.add_argument("--project")
    parser.add_argument("--repository-root", type=Path)
    parser.add_argument("--cache-entry", type=Path)
    parser.add_argument("--expected-cache-role")
    parser.add_argument("--expected-cache-key")
    parser.add_argument("--expected-cache-owner")
    parser.add_argument("--expected-cache-owner-kind", choices=("component", "assembly"))
    parser.add_argument("--allow-noncurrent-generation", action="store_true")


def _run_layout_verification(args, parser: argparse.ArgumentParser) -> int:
    from msplatform.applications.artifact_layout_verification import LayoutUsageError, run_layout_verification

    try:
        result = run_layout_verification(root=args.root, historical=args.historical, verify_hashes=args.verify_hashes,
            archived_releases_only=args.archived_releases_only, project=args.project, repository_root=args.repository_root,
            cache_entry=args.cache_entry, expected_cache_role=args.expected_cache_role,
            expected_cache_key=args.expected_cache_key, expected_cache_owner=args.expected_cache_owner,
            expected_cache_owner_kind=args.expected_cache_owner_kind,
            allow_noncurrent_generation=args.allow_noncurrent_generation)
    except LayoutUsageError as error:
        parser.error(str(error))
    if result["kind"] == "cache":
        print(f"CACHE_ENTRY=PASS ROLE={result['role']} KEY={result['key']} HASHES={result['verify_hashes']}")
    elif result["kind"] == "formal":
        print(f"FORMAL_ASSET_LAYOUT=PASS PROJECTS={result['projects']} HASHES={result['verify_hashes']} SCOPE={result['scope']}")
    else:
        print(f"ARTIFACT_LAYOUT=PASS PROJECTS={result['projects']} RUNS={result['runs']} "
              f"ARCHIVES={result['archives']} HASHES={result['verify_hashes']} SCOPE={result['scope']}")
    return 0


def _run_oa_recorded_locked_prediction(args) -> int:
    from msplatform.applications.oa_recorded_locked_prediction import compare_recorded_locked_prediction
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record

    flights = {}
    for item in args.flight_manifest:
        direction, separator, path = item.partition("=")
        if not separator or not path or direction in flights:
            raise ValueError("locked prediction requires distinct DIRECTION=PATH flight manifests")
        flights[direction] = Path(path)
    output = _recorded_report_output(args.output, (args.c3_report, args.case, *flights.values()))
    report = compare_recorded_locked_prediction(
        c3_report=file_record(args.c3_report, "required_evidence"), case=file_record(args.case, "required_evidence"),
        flight_manifests={direction: file_record(path, "required_evidence") for direction, path in flights.items()},
    )
    verified_c3 = (Path(record["path"]) for group in report["c3_sources"].values() for record in group.values())
    output = _recorded_report_output(output, verified_c3)
    write_json_atomic(output, report)
    print(f"OA_RECORDED_LOCKED_PREDICTION_REPORT={output}")
    return 0


def _add_dual_cone_projection_arguments(parser: argparse.ArgumentParser) -> None:
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--source-manifest", type=Path, help="Current Store trajectory manifest (HDF5/Parquet)")
    scope.add_argument("--placement", type=Path, help="Historical raw data: frozen device-to-workbench pose JSON")
    scope.add_argument("--historical-translation-only", action="store_true",
                       help="Explicitly read historical offset-only workbench data")
    parser.add_argument("--artifact-root", type=Path, help="Owning ArtifactStore for a current trajectory")
    parser.add_argument("--trajectory", type=Path, help="Historical raw trajectory CSV")
    parser.add_argument("--final-state", type=Path, help="Historical raw terminal CSV")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--geometry", type=Path)
    parser.add_argument("--numerics", type=Path)


def _run_dual_cone_projection(args) -> int:
    from msplatform.compute.trajectory_analysis import project_dual_cone_trajectory

    path = project_dual_cone_trajectory(output=args.output, manifest_path=args.source_manifest,
        artifact_root=args.artifact_root, trajectory=args.trajectory, final_state=args.final_state,
        placement=args.placement, geometry=args.geometry, numerics=args.numerics,
        historical_translation_only=args.historical_translation_only)
    print(f"SIMION_TRAJECTORY_PROJECTION=PASS PATH={path}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    """Build the single installed CLI and its actual capability subcommands."""
    parser = argparse.ArgumentParser(prog="msplatform")
    commands = parser.add_subparsers(dest="command", required=True)
    layout_verification = commands.add_parser("verify-artifact-layout", help="verify current artifact inventory or explicit read-only history (not ArtifactStore)")
    _add_layout_verification_arguments(layout_verification)
    layout_verification.set_defaults(handler=lambda args: _run_layout_verification(args, layout_verification))
    truncation = commands.add_parser("oa-truncation", help="compare truncation in two recorded OA detector tables")
    for field in ("left", "right", "settings", "artifact-root"):
        truncation.add_argument("--" + field, type=Path, required=True)
    truncation.add_argument("--reserve-bytes", type=int, required=True)
    truncation.add_argument("--geometry", type=Path)
    truncation.add_argument("--left-label", default="COMSOL")
    truncation.add_argument("--right-label", default="SIMION")
    truncation.add_argument("--mass", type=float, default=524.0)
    truncation.set_defaults(handler=_run_oa_truncation)
    _add_oa_ion11_source_parser(commands)
    _add_oa_peak_parsers(commands)
    projection = commands.add_parser("dual-cone-trajectory-projection", help="plot a recorded dual-cone SIMION trajectory")
    _add_dual_cone_projection_arguments(projection)
    projection.set_defaults(handler=_run_dual_cone_projection)
    _add_assembly_parsers(commands)
    _add_oa_three_zone_design_parsers(commands)
    _add_oa_source_diagnostic_parsers(commands)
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
    recorded_axis = commands.add_parser("oa-recorded-axis-compare", help="compare recorded square and cylindrical axis fields")
    for field in ("square-manifest", "cylindrical-manifest", "output"):
        recorded_axis.add_argument(f"--{field}", type=Path, required=True)
    for field in ("square-trajectory-manifest", "cylindrical-trajectory-manifest"):
        recorded_axis.add_argument(f"--{field}", type=Path)
    recorded_axis.set_defaults(handler=_run_oa_recorded_axis_compare)
    recorded_c3 = commands.add_parser("oa-recorded-c3-compare", help="compare five recorded C3 control points")
    recorded_c3.add_argument("--flight-manifest", action="append", required=True, metavar="SCALE=PATH")
    c3_reference = recorded_c3.add_mutually_exclusive_group()
    c3_reference.add_argument("--axis-manifest", action="append", metavar="SCALE=PATH")
    c3_reference.add_argument("--axis-reference-derivative-ns-per-h", type=float)
    recorded_c3.add_argument("--axis-reference-dt-us", action="append", type=float)
    recorded_c3.add_argument("--bootstrap-seed", type=int, default=20260825)
    recorded_c3.add_argument("--bootstrap-replicates", type=int, default=400)
    recorded_c3.add_argument("--output", type=Path, required=True)
    recorded_c3.set_defaults(handler=_run_oa_recorded_c3_compare)
    locked = commands.add_parser("oa-recorded-locked-prediction", help="compare three recorded C4 locked flights")
    for field in ("c3-report", "case", "output"):
        locked.add_argument(f"--{field}", type=Path, required=True)
    locked.add_argument("--flight-manifest", action="append", required=True, metavar="DIRECTION=PATH")
    locked.set_defaults(handler=_run_oa_recorded_locked_prediction)
    for suffix in ("pre-pulse", "full-flight"):
        aperture = commands.add_parser(f"oa-recorded-aperture-{suffix}",
                                       help=f"compare the recorded {suffix} aperture observations")
        aperture.add_argument("--campaign", type=Path, required=True)
        aperture.add_argument("--source-manifest", action="append", required=True, metavar="RUN_ID=PATH")
        aperture.add_argument("--axial-width-threshold-mm", type=float, default=4.0)
        aperture.add_argument("--output", type=Path, required=True)
        aperture.set_defaults(handler=_run_oa_recorded_aperture)
    sds = commands.add_parser("sds-collision-source", help="project a published gas field for SIMION SDS")
    for option in ("source-reference", "interface", "output-dir", "artifact-root"):
        sds.add_argument("--" + option, type=Path, required=True)
    sds.set_defaults(handler=_run_sds_collision_source)
    _add_sds_preparation_commands(commands)
    wehnelt = commands.add_parser("wehnelt-build-only", help="build and cold-reopen the unsolved Wehnelt model")
    wehnelt.add_argument("--baseline", type=Path, required=True)
    wehnelt.add_argument("--numerical-modes", type=Path, required=True)
    wehnelt.add_argument("--particle-count", type=int, required=True)
    wehnelt.add_argument("--execution-environment", type=Path, required=True)
    wehnelt.add_argument("--environment-profile", required=True)
    wehnelt.add_argument("--workspace", type=Path, required=True)
    wehnelt.add_argument("--artifact-root", type=Path, required=True)
    wehnelt.set_defaults(handler=_run_wehnelt_build_only)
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
    pulse = commands.add_parser("paired-accelerator-pulse", help="prepare or compare one paired finite-pulse diagnostic")
    pulse.add_argument("request", type=Path)
    pulse.add_argument("--mode", choices=("prepare", "execute"), required=True)
    pulse.add_argument("--execution-environment", type=Path, required=True)
    pulse.add_argument("--profile", required=True)
    pulse.add_argument("--workspace", type=Path, required=True)
    pulse.add_argument("--artifact-root", type=Path, required=True)
    pulse.add_argument("--run-id", required=True)
    pulse.add_argument("--reserve-bytes", type=int, required=True)
    pulse.add_argument("--predecessor-manifest", type=Path)
    pulse.add_argument("--execution-budget", type=Path)
    pulse.add_argument("--authorize-solver", action="store_true")
    pulse.set_defaults(handler=_run_paired_accelerator_pulse)
    compensation = commands.add_parser("reflectron-compensate", help="prepare corrected ring drives from a published axis fit")
    for name in ("author", "axis-samples", "execution-environment", "workspace", "artifact-root"):
        compensation.add_argument("--" + name, type=Path, required=True)
    for name in ("instance-id", "output-name", "profile"):
        compensation.add_argument("--" + name, required=True)
    compensation.set_defaults(handler=_run_reflectron_compensation)
    comparison = commands.add_parser("reflectron-compare", help="compare two published reflectron runs")
    comparison.add_argument("request", type=Path)
    comparison.add_argument("--artifact-root", type=Path, required=True)
    comparison.set_defaults(handler=_run_reflectron_compensation)
    _add_ion_processor_parsers(commands)
    gas_flow = commands.add_parser("gas-flow", help="solve or re-export the explicit dual-cone gas model")
    for name in ("baseline", "geometry", "science", "numerics", "environment"):
        gas_flow.add_argument("--" + name, type=Path, required=True)
    gas_flow.add_argument("--deployment", type=Path, required=True)
    gas_flow.add_argument("--workspace", type=Path, required=True)
    gas_flow.add_argument("--artifact-root", type=Path, required=True)
    gas_flow.add_argument("--engineering-profile", required=True)
    gas_flow.add_argument("--run-id")
    gas_flow.add_argument("--resume-reference", type=Path)
    validate = commands.add_parser("validate", help="resolve SI inputs and check supported capabilities")
    validate.add_argument("trace_input")
    validate.add_argument("--artifact-root", help="Store holding explicitly referenced native evidence")
    run = commands.add_parser("run", help="trace a captured input and publish complete evidence")
    run.add_argument("trace_input")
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
    _add_rf_stationary_parser(commands)
    _add_rf_mass_filter_parser(commands)
    _add_rf_transport_request_parsers(commands)
    _add_rf_analysis_parsers(commands)
    _add_oa_two_zone_parser(commands)
    _add_mr_request_parsers(commands)
    _add_oa_diagnostics_and_recovery_parsers(commands)
    _add_simion_layout_registration_parser(commands)
    return parser


def _add_assembly_parsers(commands) -> None:
    compile_plan = commands.add_parser("assembly-compile", help="compile an explicit current assembly composition")
    for name in ("composition", "components", "source-root", "plan-output"):
        compile_plan.add_argument("--" + name, type=Path, required=True)
    compile_plan.add_argument("--local-scope", type=Path)
    compile_plan.add_argument("--artifact-root", type=Path)
    compile_plan.set_defaults(handler=_run_assembly)

    verify_plan = commands.add_parser("assembly-verify", help="verify a current assembly plan and its sources")
    verify_plan.add_argument("--plan", type=Path, required=True)
    verify_plan.add_argument("--source-root", type=Path)
    verify_plan.add_argument("--artifact-root", type=Path)
    verify_plan.set_defaults(handler=_run_assembly)

    check_connection = commands.add_parser("connection-validate", help="validate an explicit component port connection")
    for name in ("registry", "source-root", "output"):
        check_connection.add_argument("--" + name, type=Path, required=True)
    check_connection.add_argument("--profile-id", required=True)
    check_connection.add_argument("--artifact-root", type=Path)
    check_connection.set_defaults(handler=_run_port_connection)

    verify_connection = commands.add_parser("connection-verify", help="verify a connection report and its bound sources")
    verify_connection.add_argument("--report", type=Path, required=True)
    verify_connection.add_argument("--source-root", type=Path, required=True)
    verify_connection.add_argument("--artifact-root", type=Path)
    verify_connection.set_defaults(handler=_run_port_connection)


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


def _run_oa_peak(args) -> int:
    from msplatform.compute.api import calculate
    from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest
    from msplatform.inputs.oa_peak_single import OaPeakSingleRequest, OaPeakSimionRecordingRequest
    from msplatform.storage import ArtifactStore

    operation = args.peak_operation
    if operation == "compare":
        request = OaPeakComparisonRequest(args.left, args.right, args.mass, args.left_label, args.right_label,
            args.require_paired_particle_ids, args.bootstrap_resamples, args.bootstrap_seed, args.contract)
    else:
        column_overrides = {key: value for key, value in {
            "particle_id": args.particle_id_column, "tof_us": args.tof_column, "event": args.event_column,
            "pa_instance": args.pa_instance_column, "detector_x_mm": args.x_column,
            "detector_y_mm": args.y_column, "detector_z_mm": args.z_column,
        }.items() if value is not None}
        options = dict(input=args.input, nominal_mass_da=args.mass,
                       detector_center_x_mm=args.detector_center_x_mm,
                       detector_center_y_mm=args.detector_center_y_mm,
                       column_overrides=column_overrides, declared_event=args.declared_event,
                       export_detected_observations=args.export_detected_observations)
        if operation == "single":
            request = OaPeakSingleRequest(**options, label=args.label)
        else:
            request = OaPeakSimionRecordingRequest(**options, expected_particles=args.expected_particles,
                expected_pa_instance=args.expected_pa_instance, expected_detector_z_mm=args.expected_detector_z_mm,
                detector_radius_mm=args.detector_radius_mm, program_state=args.program_state)
    result = calculate(request, artifact_store=ArtifactStore(args.artifact_root.absolute()),
                       budget_bytes=args.reserve_bytes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
    return 0 if result['status'] == 'PASS' else 1


def _add_oa_peak_parsers(commands) -> None:
    peak = commands.add_parser("oa-peak", help="analyze recorded OA detector peaks and comparisons")
    selections = peak.add_subparsers(dest="peak_operation", required=True)
    single = selections.add_parser("single", help="analyze one particle table")
    single.add_argument("--label")
    recording = selections.add_parser("simion-recording", help="analyze and audit a SIMION recording")
    for field in ("expected-particles", "expected-pa-instance"):
        recording.add_argument("--" + field, type=int, required=True)
    for field in ("expected-detector-z-mm", "detector-radius-mm"):
        recording.add_argument("--" + field, type=float, required=True)
    recording.add_argument("--program-state", choices=("on", "off"), default="on")
    for selection in (single, recording):
        selection.add_argument("input", type=Path)
        for field in ("detector-center-x-mm", "detector-center-y-mm"):
            selection.add_argument("--" + field, type=float)
        for field in ("particle-id-column", "tof-column", "event-column", "pa-instance-column", "x-column",
                      "y-column", "z-column", "declared-event"):
            selection.add_argument("--" + field)
        selection.add_argument("--export-detected-observations", action="store_true")

    comparison = selections.add_parser("compare", help="compare two recorded detector tables")
    comparison.add_argument("left", type=Path)
    comparison.add_argument("right", type=Path)
    comparison.add_argument("--left-label", default="left")
    comparison.add_argument("--right-label", default="right")
    comparison.add_argument("--require-paired-particle-ids", action="store_true")
    comparison.add_argument("--bootstrap-resamples", type=int, default=0)
    comparison.add_argument("--bootstrap-seed", type=int, default=20260715)
    comparison.add_argument("--contract", type=Path)
    for selection in (single, recording, comparison):
        selection.add_argument("--artifact-root", type=Path, required=True)
        selection.add_argument("--reserve-bytes", type=int, required=True)
        selection.add_argument("--mass", type=float, required=True)
        selection.set_defaults(handler=_run_oa_peak)


def _run_oa_ion11_source(args) -> int:
    from msplatform.applications.oa_design import prepare_oa_ion11_source

    widths = tuple(args.half_width_mm if value is None else value for value in (
        args.half_width_x_mm, args.half_width_y_mm, args.half_width_z_mm))
    result = prepare_oa_ion11_source(source_path=args.output, particle_count=args.particle_count, mass_amu=args.mass_amu,
        charge=args.charge, energy_mean_ev=args.energy_mean_ev, energy_std_ev=args.energy_std_ev,
        half_width_xyz_mm=widths, center_xyz_mm=(args.center_x_mm, args.center_y_mm, args.center_z_mm), seed=args.seed,
        allow_nonstandard_diagnostic_count=args.allow_nonstandard_diagnostic_count, validate_existing=args.validate_existing,
        validation_report=args.validation_report)
    if args.validate_existing:
        print(f"validated={args.output.resolve()} N={args.particle_count} sha256={result['source_sha256']}")
    else:
        print(f"generated={args.output.resolve()} N={args.particle_count} mass_amu={args.mass_amu} charge={args.charge} seed={args.seed}")
    return 0


def _add_oa_ion11_source_parser(commands) -> None:
    source = commands.add_parser("oa-ion11-source", help="generate or verify a deterministic OA SIMION ION11 source")
    source.add_argument("--particle-count", type=int, default=100)
    source.add_argument("--mass-amu", type=float, default=524, help="particle mass in amu")
    source.add_argument("--charge", type=int, default=1, help="signed charge in elementary-charge units")
    source.add_argument("--energy-mean-ev", type=float, default=5, help="Gaussian mean kinetic energy in eV")
    source.add_argument("--energy-std-ev", type=float, default=0.4)
    source.add_argument("--half-width-mm", type=float, default=0.5)
    for axis, center in (("x", -48.8), ("y", 0.0), ("z", -18.42918680341103)):
        source.add_argument(f"--half-width-{axis}-mm", type=float)
        source.add_argument(f"--center-{axis}-mm", type=float, default=center)
    source.add_argument("--seed", type=int, default=20260713)
    source.add_argument("--output", type=Path, required=True)
    source.add_argument("--allow-nonstandard-diagnostic-count", action="store_true")
    source.add_argument("--validate-existing", action="store_true")
    source.add_argument("--validation-report", type=Path)
    source.set_defaults(handler=_run_oa_ion11_source)


def _run_assembly(args) -> int:
    from msplatform.applications.assembly import verify_assembly_plan_file, write_assembly_plan

    if args.command == "assembly-compile":
        path = write_assembly_plan(args.composition, args.components, args.source_root, args.plan_output,
                                   local_scope_path=args.local_scope, artifact_root=args.artifact_root)
        print(path)
    else:
        verify_assembly_plan_file(args.plan, source_root=args.source_root, artifact_root=args.artifact_root)
        print("ASSEMBLY_PLAN_VERIFIED=PASS")
    return 0


def _run_port_connection(args) -> int:
    from msplatform.applications.connection import verify_port_connection_file, write_port_connection_validation

    if args.command == "connection-validate":
        path = write_port_connection_validation(args.registry, args.profile_id, args.output, args.source_root,
                                                artifact_root=args.artifact_root)
        print(path)
    else:
        verify_port_connection_file(args.report, source_root=args.source_root, artifact_root=args.artifact_root)
        print("PORT_CONNECTION_VERIFIED=PASS")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Execute one explicit public capability through the single CLI."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if hasattr(args, "handler"):
            return args.handler(args)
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
            from msplatform.compute.trace_input import validate_trace_path
            output = validate_trace_path(args.trace_input, context=context, artifact_root=args.artifact_root)
        elif args.command == "run":
            from msplatform.compute.trace_input import calculate_trace_input
            controls = {}
            if args.tracing_execution is not None:
                from msplatform.io.strict_json import load_json_object
                controls["tracing_execution"] = load_json_object(args.tracing_execution)
            output = calculate_trace_input(args.trace_input, artifact_root=args.artifact_root,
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
