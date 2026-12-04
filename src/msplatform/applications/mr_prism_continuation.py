"""Admit coverage evidence and calculate its single-topology voltage continuation."""
from __future__ import annotations
import argparse
from dataclasses import asdict
import json
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof import prism_voltage_continuation as _science

if TYPE_CHECKING:
    from msplatform.execution.context import ExecutionContext
    from msplatform.storage import ArtifactStore



_CONTINUATION_SOURCES = ('applications/mr_prism_continuation.py', 'results/mr_prism_records.py', 'results/mr_physical_model.py', 'components/multi_reflection_tof/prism_voltage_continuation.py', 'adapters/simion/native_completion.py')
_CONTINUATION_OPTIONS = (
    ('AngleToleranceDeg','angle-tolerance-deg','angle_tolerance_deg'),
    ('PositiveMirrorTurnYToleranceMm','positive-turn-y-tolerance-mm','positive_mirror_turn_y_tolerance_mm'),
    ('P2RootToleranceV','p2-root-tolerance-v','p2_root_tolerance_v'),
    ('InitialP1StepV','initial-p1-step-v','initial_p1_step_v'),
    ('MinimumP1StepV','minimum-p1-step-v','minimum_p1_step_v'),
    ('MaximumP1StepV','maximum-p1-step-v','maximum_p1_step_v'),
    ('P1StepGrowthFactor','p1-step-growth-factor','p1_step_growth_factor'),
    ('P2InitialHalfWidthV','p2-initial-half-width-v','p2_initial_half_width_v'),
    ('P2BracketExpansionFactor','p2-bracket-expansion-factor','p2_bracket_expansion_factor'),
    ('P2BracketMaximumExpansions','p2-bracket-maximum-expansions','p2_bracket_maximum_expansions'),
    ('MaximumInnerIterations','maximum-inner-iterations','maximum_inner_iterations'),
    ('MaximumOuterIterations','maximum-outer-iterations','maximum_outer_iterations'),
    ('MaximumTransportEvaluations','maximum-transport-evaluations','maximum_transport_evaluations'),
    ('MaximumNodesPerDirection','maximum-nodes-per-direction','maximum_nodes_per_direction'),
)
_SELECTION_OPTIONS = (
    ('ExpectedTopologySignatureSha256','expected-topology-signature-sha256'),
    ('InitialP1V','initial-p1-v'), ('InitialP2LowerV','initial-p2-lower-v'),
    ('InitialP2UpperV','initial-p2-upper-v'), ('P1MinimumV','p1-min-v'),
    ('P1MaximumV','p1-max-v'), ('P2MinimumV','p2-min-v'), ('P2MaximumV','p2-max-v'),
)


def _continuation_inputs(arguments):
    from msplatform.adapters.simion.native_completion import retention_api
    from msplatform.execution.manifest_verification import verify_run_manifest
    from msplatform.io.manifest_records import file_record
    from msplatform.results.mr_prism_records import read_prism_records
    from msplatform.applications.mr_prism_coverage import _action_record, _read_action_json
    manifest_path = Path(arguments['CoverageRunManifest']).resolve(strict=True)
    verify_run_manifest(manifest_path, require_status='success', require_project='multi_reflection_tof',
                        retention_api=retention_api)
    manifest = _read_action_json(manifest_path)
    if (manifest.get('mode') != 'two_prism_segmented_voltage_branch_coverage'
            or manifest.get('status') != 'success' or not isinstance(manifest.get('inputs'), dict)):
        raise ValueError('Parent run must be a successful two-prism segmented coverage run.')
    identity = read_prism_records(manifest_path, require_current=True)
    selected = {'parent_coverage_run_manifest': (file_record(manifest_path, 'required_evidence'), 'parent_coverage_run_manifest.json'),
                'parent_coverage_summary': (identity['summary_record'], 'parent_coverage_summary.json'),
                'physical_model': (identity['model_record'], 'mr_physical_model_v2.json')}
    names = ['accelerator_exit_observation', 'accelerator_exit_source_receipt']
    names += ['parent_fixed_mirror_stripe_run_manifest'] if 'parent_fixed_mirror_stripe_run_manifest' in manifest['inputs'] else ['parent_exact_k_run_manifest', 'parent_stripe_seed_run_manifest']
    for key in names:
        selected[key] = (_action_record(manifest['inputs'][key], manifest_path.parent), key + '.json')
    return selected


def _continuation_action(session, *, arguments, limits, source_records):
    from contextlib import ExitStack
    from msplatform.applications.mr_prism_coverage import (
        _PRISM_SOURCES, _authority_arguments, _failed_action, _freeze_action_inputs,
        _run_analysis, _transport_arguments, _transport_parameters,
    )
    stage = 'verify_parent_coverage'
    try:
        selection = [arguments.get(name) for name, _ in _SELECTION_OPTIONS]
        count = sum(value is not None and value != '' for value in selection)
        if count not in (0, 8):
            raise ValueError('Explicit continuation selection requires topology, bracket, and all voltage bounds.')
        automatic = count == 0
        solve_mode = arguments.get('SolveMode', 'angle_then_y')
        if solve_mode not in ('angle_then_y', 'y_then_angle_diagnostic'):
            raise ValueError('Unsupported continuation solve mode')
        selected = _continuation_inputs(arguments)
        stage = 'freeze_inputs'
        with ExitStack() as stack:
            frozen, records = _freeze_action_inputs(session, selected, (*_PRISM_SOURCES, *_CONTINUATION_SOURCES), stack)
            argv = ['--contract', str(frozen['physical_model']),
                    '--accelerator-exit-observation', str(frozen['accelerator_exit_observation']),
                    '--accelerator-exit-source-receipt', str(frozen['accelerator_exit_source_receipt']),
                    '--coverage-summary', str(frozen['parent_coverage_summary']),
                    '--source-receipt-output', str(session.result_dir / 'accelerator_exit_transport_source.json'),
                    '--output', str(session.artifact_run_dir / 'summary.json'),
                    '--expected-observation-sha256', selected['accelerator_exit_observation'][0]['sha256'].lower(),
                    '--solve-mode', solve_mode]
            argv += [value for parameter, option, _ in _CONTINUATION_OPTIONS for value in ('--' + option, str(arguments[parameter]))]
            argv += _transport_arguments(arguments) + _authority_arguments(frozen)
            if automatic:
                argv += ['--auto-select-initial-bracket']
            else:
                argv += [value for (parameter, option), selected_value in zip(_SELECTION_OPTIONS, selection, strict=True)
                         for value in ('--' + option, str(selected_value).lower() if parameter == 'ExpectedTopologySignatureSha256' else str(selected_value))]
            parameters = dict(
                selection_mode='coverage_auto' if automatic else 'explicit',
                expected_topology_signature_sha256=None if automatic else str(selection[0]).lower(),
                solve_mode=solve_mode,
                initial_bracket_v=None if automatic else dict(p1=selection[1], p2=selection[2:4]),
                p1_bounds_v=None if automatic else selection[4:6], p2_bounds_v=None if automatic else selection[6:8],
                continuation={key: arguments[parameter] for parameter, _, key in _CONTINUATION_OPTIONS},
                transport_numerics=_transport_parameters(arguments),
                stage_a_maximum_reduced_time_mm_per_sqrt_v=arguments['StageAMaximumReducedTimeMmPerSqrtV'],
                stage_b_maximum_reduced_time_mm_per_sqrt_v=arguments['StageBMaximumReducedTimeMmPerSqrtV'],
                solver_execution='none', qualification='solver_neutral_single_topology_branch_continuation_only__not_a_3d_voltage_solution')
            stage = 'segmented_voltage_continuation'
            return _run_analysis(session, module=__name__, operation='continuation_action', argv=argv,
                                 parameters=parameters, limits=limits, records=[*source_records, *records])
    except BaseException as failure:
        _failed_action(session, 'mrtof_two_prism_segmented_voltage_branch_continuation', stage, failure)
        from msplatform.execution.processes import ProcessExecutionError
        if isinstance(failure, ProcessExecutionError):
            from msplatform.execution.powershell_action import result
            from msplatform.applications.mr_prism_coverage import _read_action_json
            return result(session, _read_action_json(session.artifact_run_dir / 'summary.json'), 'failed')
        raise

def execute_continuation(context: ExecutionContext, *, artifact_store: ArtifactStore, run_id: str,
                     arguments: Mapping[str, Any], policy: Mapping[str, Any], retention: Mapping[str, Any],
                     limits: Mapping[str, Any], committed_new_bytes: int) -> dict:
    """Launch this measured prism calculation in its existing parent Store scope."""
    from functools import partial
    from msplatform.execution import powershell_action as transport
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage
    from msplatform.io.manifest_records import file_record

    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    if arguments.get('RunId') != run_id:
        raise ValueError('MR prism action RunId differs from its Store identity')
    action_record = file_record(Path(__file__), 'required_evidence')
    records = [*transport.argument_file_records(arguments),
               file_record(Path(__file__), 'required_evidence'), action_record]
    return run_managed_stage(context,
        descriptor=dict(project='multi_reflection_tof', mode='two_prism_segmented_voltage_branch_continuation', software=['Python 3.11', 'SciPy']),
        run_id=run_id, payload=dict(store_managed=True, scientific_child='two_prism_segmented_voltage_branch_continuation'),
        committed_new_bytes=committed_new_bytes,
        commitment_inputs=[policy, *records],
        retention=retention, expected_operation_ids=['continuation_action'], operation_dependencies={},
        action=partial(_continuation_action, arguments=arguments, limits=limits, source_records=records),
        action_record=action_record,
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
        artifact_store=artifact_store)


def main() -> None:
    from msplatform.io.file_identity import file_sha256
    from msplatform.execution.host_resource_python import ensure_heavy_entry
    from msplatform.applications.mr_prism_source import (
        materialize_accelerator_exit_transport_source,
    )
    from msplatform.components.multi_reflection_tof.segmented_transport import (
        TransportNumerics,
    )
    from msplatform.components.multi_reflection_tof.prism_workpoint_math import (
        natural_two_prism_scales,
    )
    from msplatform.applications.mr_prism_coverage import (
        _evaluate,
        _initialize_worker,
        load_segmented_operating_authority,
        validate_accelerator_exit_source_binding,
    )

    ensure_heavy_entry(
        "msplatform.applications.mr_prism_continuation",
        role="GATE", stage="theory_compute",
    )
    parser = argparse.ArgumentParser()
    for name in (
        "contract",
        "accelerator-exit-observation", "accelerator-exit-source-receipt",
        "coverage-summary", "source-receipt-output", "output",
    ):
        parser.add_argument(f"--{name}", type=Path, required=True)
    authority = parser.add_mutually_exclusive_group(required=True)
    authority.add_argument("--exact-k-manifest", type=Path)
    authority.add_argument("--fixed-mirror-stripe-manifest", type=Path)
    parser.add_argument("--stripe-seed-manifest", type=Path)
    parser.add_argument("--expected-observation-sha256", required=True)
    parser.add_argument("--auto-select-initial-bracket", action="store_true")
    parser.add_argument("--expected-topology-signature-sha256")
    parser.add_argument(
        "--solve-mode",
        choices=("angle_then_y", "y_then_angle_diagnostic"),
        default="angle_then_y",
    )
    for name in (
        "initial-p1-v", "initial-p2-lower-v", "initial-p2-upper-v",
        "p1-min-v", "p1-max-v", "p2-min-v", "p2-max-v",
    ):
        parser.add_argument(f"--{name}", type=float)
    for name in (
        "angle-tolerance-deg", "positive-turn-y-tolerance-mm", "p2-root-tolerance-v",
        "initial-p1-step-v", "minimum-p1-step-v", "maximum-p1-step-v",
        "p1-step-growth-factor", "p2-initial-half-width-v",
        "p2-bracket-expansion-factor", "relative-tolerance", "absolute-tolerance",
        "max-step", "root-time-tolerance", "boundary-root-tolerance",
        "momentum-tolerance", "normal-energy-tolerance",
        "stage-a-maximum-reduced-time", "stage-b-maximum-reduced-time",
    ):
        parser.add_argument(f"--{name}", type=float, required=True)
    for name in (
        "p2-bracket-maximum-expansions", "maximum-inner-iterations",
        "maximum-outer-iterations", "maximum-transport-evaluations",
        "maximum-nodes-per-direction", "event-samples-per-step", "maximum-steps",
    ):
        parser.add_argument(f"--{name}", type=int, required=True)
    args = parser.parse_args()

    coverage = json.loads(args.coverage_summary.read_text(encoding="utf-8-sig"))
    if (
        not isinstance(coverage, dict)
        or coverage.get("schema_version") != 1
        or coverage.get("role") != "mrtof_two_prism_segmented_voltage_branch_coverage"
        or coverage.get("status") != "coverage_complete"
    ):
        raise ModelContractError("coverage summary identity is invalid")
    selection_values = (
        args.expected_topology_signature_sha256,
        args.initial_p1_v, args.initial_p2_lower_v, args.initial_p2_upper_v,
        args.p1_min_v, args.p1_max_v, args.p2_min_v, args.p2_max_v,
    )
    if args.auto_select_initial_bracket:
        if any(value is not None for value in selection_values):
            raise ModelContractError(
                "automatic continuation selection forbids explicit topology, bracket, or bounds"
            )
        selection = _science.select_coverage_continuation_seed(coverage)
    else:
        if any(value is None for value in selection_values):
            raise ModelContractError(
                "explicit continuation selection requires topology, bracket, and voltage bounds"
            )
        selection = {
            "selection_mode": "explicit",
            "topology_signature_sha256": args.expected_topology_signature_sha256,
            "initial_p1_v": args.initial_p1_v,
            "initial_p2_lower_v": args.initial_p2_lower_v,
            "initial_p2_upper_v": args.initial_p2_upper_v,
            "p1_bounds_v": [args.p1_min_v, args.p1_max_v],
            "p2_bounds_v": [args.p2_min_v, args.p2_max_v],
        }
    expected_signature = str(selection["topology_signature_sha256"])
    initial_p1_v = float(selection["initial_p1_v"])
    initial_p2_bracket_v = (
        float(selection["initial_p2_lower_v"]),
        float(selection["initial_p2_upper_v"]),
    )
    p1_bounds_v = tuple(float(value) for value in selection["p1_bounds_v"])
    p2_bounds_v = tuple(float(value) for value in selection["p2_bounds_v"])
    branch_ids = {
        branch.get("topology_signature_sha256")
        for branch in coverage.get("coverage", {}).get("combined", {}).get("branches", [])
        if isinstance(branch, dict)
    }
    if expected_signature not in branch_ids:
        raise ModelContractError("expected topology signature is absent from coverage")
    expected_inputs = coverage.get("inputs", {})
    for label, path, expected in (
        ("contract", args.contract, expected_inputs.get("contract_sha256")),
        ("accelerator exit observation", args.accelerator_exit_observation, expected_inputs.get("accelerator_exit_observation_sha256")),
        ("accelerator exit source receipt", args.accelerator_exit_source_receipt, expected_inputs.get("accelerator_exit_source_receipt", {}).get("sha256")),
    ):
        if file_sha256(path).lower() != str(expected).lower():
            raise ModelContractError(f"{label} differs from the coverage input")
    authority_path = (
        args.fixed_mirror_stripe_manifest
        if args.fixed_mirror_stripe_manifest is not None
        else args.exact_k_manifest
    )
    expected_authority_sha = expected_inputs.get(
        "operating_authority_manifest_sha256",
        expected_inputs.get("exact_k_manifest_sha256"),
    )
    if file_sha256(authority_path).lower() != str(expected_authority_sha).lower():
        raise ModelContractError("operating authority differs from the coverage input")
    if args.fixed_mirror_stripe_manifest is None:
        if args.stripe_seed_manifest is None:
            raise ModelContractError("legacy continuation requires its Stripe manifest")
        if file_sha256(args.stripe_seed_manifest).lower() != str(
            expected_inputs.get("stripe_seed", {}).get("manifest_sha256")
        ).lower():
            raise ModelContractError("Stripe manifest differs from the coverage input")
    elif args.stripe_seed_manifest is not None:
        raise ModelContractError(
            "fixed mirror/Stripe continuation forbids a second Stripe manifest"
        )
    (
        managed, stripe_biases, slow_energy, target_tangent_ratio,
        stripe_identity, operating_authority_kind, _,
    ) = load_segmented_operating_authority(
        contract_path=args.contract,
        exact_k_manifest_path=args.exact_k_manifest,
        stripe_seed_manifest_path=args.stripe_seed_manifest,
        fixed_mirror_stripe_manifest_path=args.fixed_mirror_stripe_manifest,
    )
    species = managed.contract.get("particle_source", {}).get("species", {})
    mass = float(species.get("mass_th"))
    charge = species.get("charge_e")
    if not math.isfinite(mass) or type(charge) is not int or charge == 0:
        raise ModelContractError("contract species is invalid")
    source, source_receipt = materialize_accelerator_exit_transport_source(
        observation_path=args.accelerator_exit_observation,
        expected_observation_sha256=args.expected_observation_sha256,
        expected_particle_mass_th=mass, expected_charge_state=charge,
        receipt_path=args.source_receipt_output,
    )
    source_binding = validate_accelerator_exit_source_binding(
        source_receipt_path=args.accelerator_exit_source_receipt,
        source_handoff_receipt=source_receipt, managed=managed,
        observation_path=(
            args.accelerator_exit_observation
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
        expected_slow_energy_per_charge_v=(
            slow_energy
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
        expected_target_k=(
            float(managed.contract["nominal"]["target_drift_period_ratio"])
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
        expected_accelerator_y_anchor_mm=(
            float(managed.contract["accelerator"]["focus_y_anchor"]["project_y_mm"])
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
    )
    prism_ids = (
        int(managed.contract["prism_transport"]["first_prism"]["electrode_id"]),
        int(managed.contract["prism_transport"]["second_prism"]["electrode_id"]),
    )
    numerics = TransportNumerics(
        args.relative_tolerance, args.absolute_tolerance, args.max_step,
        args.event_samples_per_step, args.root_time_tolerance,
        args.boundary_root_tolerance, args.momentum_tolerance,
        args.normal_energy_tolerance, args.maximum_steps,
    )
    _, residual_scales = natural_two_prism_scales(managed.contract)
    angle_ratio_tolerance = _science.tangent_ratio_tolerance_from_angle_degrees(
        target_tangent_ratio, args.angle_tolerance_deg,
    )
    context = {
        "contract": managed.contract, "source": source, "mass": mass, "charge": charge,
        "mirror_design": managed.design, "axial_energy": managed.axial_energy_per_charge_v,
        "slow_energy": slow_energy, "stripe_biases": stripe_biases, "prism_ids": prism_ids,
        "target_tangent_ratio": target_tangent_ratio,
        "numerics": numerics, "stage_a": args.stage_a_maximum_reduced_time,
        "stage_b": args.stage_b_maximum_reduced_time,
        "residual_scales": tuple(residual_scales),
    }
    controls = _science.ContinuationControls(
        p1_bounds_v=p1_bounds_v,
        p2_bounds_v=p2_bounds_v,
        angle_ratio_tolerance=angle_ratio_tolerance,
        positive_turn_y_tolerance_mm=args.positive_turn_y_tolerance_mm,
        p2_root_tolerance_v=args.p2_root_tolerance_v,
        initial_p1_step_v=args.initial_p1_step_v,
        minimum_p1_step_v=args.minimum_p1_step_v,
        maximum_p1_step_v=args.maximum_p1_step_v,
        p1_step_growth_factor=args.p1_step_growth_factor,
        p2_initial_half_width_v=args.p2_initial_half_width_v,
        p2_bracket_expansion_factor=args.p2_bracket_expansion_factor,
        p2_bracket_maximum_expansions=args.p2_bracket_maximum_expansions,
        maximum_inner_iterations=args.maximum_inner_iterations,
        maximum_outer_iterations=args.maximum_outer_iterations,
        maximum_transport_evaluations=args.maximum_transport_evaluations,
        maximum_nodes_per_direction=args.maximum_nodes_per_direction,
    )
    accelerator_geometry_authority = coverage.get("frozen_state", {}).get("accelerator_geometry_authority")
    if not isinstance(accelerator_geometry_authority, dict):
        raise ModelContractError("new continuation geometry requires complete frozen OA authority in coverage")
    context["accelerator_geometry_authority"] = accelerator_geometry_authority
    _initialize_worker(context)
    continuation = (
        _science.continue_angle_zero_branch
        if args.solve_mode == "angle_then_y"
        else _science.continue_y_zero_branch
    )
    result = continuation(
        _evaluate,
        expected_signature_sha256=expected_signature,
        initial_p1_v=initial_p1_v,
        initial_p2_bracket_v=initial_p2_bracket_v,
        controls=controls,
    )
    output = {
        "schema_version": 1,
        "role": "mrtof_two_prism_segmented_voltage_branch_continuation",
        "status": "continuation_complete",
        "qualification": "solver_neutral_single_topology_branch_continuation_only__not_a_3d_voltage_solution",
        "inputs": {
            "coverage_summary_sha256": file_sha256(args.coverage_summary).lower(),
            "contract_sha256": file_sha256(args.contract).lower(),
            "operating_authority_kind": operating_authority_kind,
            "operating_authority_manifest_sha256": file_sha256(authority_path).lower(),
            "stripe_seed": stripe_identity,
            "accelerator_exit_source_receipt": source_binding,
            "materialized_source_receipt_sha256": file_sha256(args.source_receipt_output).lower(),
        },
        "controls": {
            "coverage_initial_selection": selection,
            "solve_mode": args.solve_mode,
            "angle_tolerance_deg": args.angle_tolerance_deg,
            "derived_angle_ratio_tolerance": angle_ratio_tolerance,
            "continuation": asdict(controls),
            "transport_numerics": asdict(numerics),
        },
        "continuation": result,
        "limitations": [
            "Only the frozen event signature is traced; termination does not prove global nonexistence.",
            "The projected y-z hard-boundary model does not qualify finite-3D transmission or resolution.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        "MRTOF_TWO_PRISM_SEGMENTED_CONTINUATION=PASS "
        f"nodes={len(result['nodes'])} evaluations={result['transport_evaluation_count']}"
    )


if __name__ == "__main__":
    main()
