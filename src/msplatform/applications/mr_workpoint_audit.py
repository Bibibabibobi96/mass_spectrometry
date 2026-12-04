"""Audit sealed MR fixed-grid observations through the existing bounded Jacobian science."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
from typing import Any, Mapping
import numpy as np

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path
from msplatform.execution.retention import verify_record
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.operating_authority import load_object as _load_object, finite as _finite
from msplatform.components.multi_reflection_tof.workpoint_math import (
    UNKNOWN_NAMES, RESIDUAL_NAMES, solve_linearized_step, solve_with_jacobian,
    resolve_active_stripe_axes, resolve_numerics, workpoint_transport_invariants,
)
from msplatform.applications.mr_workpoint_observation import read_trial_observation



def audit_transported(
    definition: Mapping[str, Any],
    contract: Mapping[str, Any],
    contract_path: Path,
    freeze_dir: Path | None,
) -> dict[str, Any]:
    """Transport a prior audited fine-grid Jacobian to one compatible baseline."""
    allowed = {"schema_version", "role", "contract", "baseline_manifest", "prior_workpoint_manifest"}
    if set(definition) != allowed:
        raise ModelContractError("transport definition only binds contract, baseline, and prior audit")
    baseline = read_trial_observation(
        Path(definition["baseline_manifest"]),
        freeze_dir / "baseline" if freeze_dir else None,
    )
    prior_manifest_path = Path(definition["prior_workpoint_manifest"])
    prior_manifest = _load_object(prior_manifest_path)
    if (prior_manifest.get("status") != "success"
            or prior_manifest.get("project") != "multi_reflection_tof"
            or prior_manifest.get("mode") != "downstream_fixed_grid_workpoint"):
        raise ModelContractError("prior Jacobian must come from a successful downstream workpoint run")
    prior_records = [
        record for record in prior_manifest.get("outputs", [])
        if record_path(record, base_dir=prior_manifest_path.parent).name == "downstream_fixed_grid_workpoint.json"
    ]
    if len(prior_records) != 1:
        raise ModelContractError("prior workpoint manifest must bind one workpoint audit")
    verify_record("prior_workpoint_audit", prior_records[0], base_dir=prior_manifest_path.parent)
    prior_path = record_path(prior_records[0], base_dir=prior_manifest_path.parent)
    prior = _load_object(prior_path)
    if (prior.get("role") != "mrtof_downstream_fixed_grid_workpoint_audit"
            or prior.get("status") != "linearized_candidate_step"
            or prior.get("unknown_names") != list(UNKNOWN_NAMES)
            or prior.get("residual_names") != list(RESIDUAL_NAMES)):
        raise ModelContractError("prior workpoint audit is not an eligible four-variable Jacobian source")
    if freeze_dir is not None:
        freeze_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(prior_path, freeze_dir / "prior_workpoint_audit.json")
        shutil.copyfile(prior_manifest_path, freeze_dir / "prior_workpoint_manifest.json")
    prior_baseline = read_trial_observation(
        Path(prior["baseline_manifest"]),
        freeze_dir / "prior_baseline" if freeze_dir else None,
    )
    prior_invariants = workpoint_transport_invariants(prior_baseline)
    current_invariants = workpoint_transport_invariants(baseline)
    if prior_invariants != current_invariants:
        changed = [name for name in prior_invariants if prior_invariants[name] != current_invariants[name]]
        raise ModelContractError(f"prior Jacobian changes transport invariants: {changed}")
    target_k = _finite(contract["nominal"]["target_drift_period_ratio"], "target K")
    if (baseline["frozen_problem"]["targets"]["target_drift_period_ratio"] != target_k
            or prior.get("target_drift_period_ratio") != target_k):
        raise ModelContractError("contract target K differs from transported Jacobian inputs")
    numerics = resolve_numerics(contract, baseline)
    if resolve_active_stripe_axes(contract["downstream_fixed_grid_workpoint_profile"]) != (0, 1):
        raise ModelContractError("single active Stripe requires the staged controller, not a transported four-axis model")
    result = solve_with_jacobian(
        baseline,
        prior["physical_jacobian_rows"],
        **{key: value for key, value in numerics.items() if key != "active_stripe_axes"},
    )
    source_baseline = np.asarray(prior["baseline_voltages_v"], dtype=float)
    target_baseline = np.asarray(baseline["voltages_v"], dtype=float)
    source_trust = np.asarray(prior["resolved_numerics"]["maximum_abs_step_v"], dtype=float)
    transport_offset = target_baseline - source_baseline
    return {
        "schema_version": 1,
        "role": "mrtof_downstream_fixed_grid_workpoint_audit",
        "status": "transported_linearized_candidate_step",
        "qualification": "transported_fine_grid_jacobian_seed__requires_one_real_center_flight_confirmation",
        "target_drift_period_ratio": target_k,
        "contract_sha256": file_sha256(contract_path),
        "native_bank_identity": baseline["frozen_problem"].get("native_bank_identity"),
        "resolved_numerics": numerics,
        "baseline_manifest": baseline["manifest"],
        "prior_workpoint_manifest": str(prior_manifest_path.resolve()),
        "prior_workpoint_manifest_sha256": file_sha256(prior_manifest_path),
        "prior_workpoint_audit": str(prior_path.resolve()),
        "prior_workpoint_audit_sha256": file_sha256(prior_path),
        "prior_baseline_manifest": prior_baseline["manifest"],
        "transport_invariants": current_invariants,
        "jacobian_use": "transported_local_approximation",
        "transport_offset_from_source_baseline_v": transport_offset.tolist(),
        "source_trust_radius_v": source_trust.tolist(),
        "outside_source_trust_radius": bool(np.any(np.abs(transport_offset) > source_trust)),
        "requires_real_center_flight_confirmation": True,
        "allowed_changed_state": {
            "source_position_project_mm": {
                "prior": prior_baseline["frozen_problem"]["source_position_project_mm"],
                "current": baseline["frozen_problem"]["source_position_project_mm"],
            },
            "source_direction_project": {
                "prior": prior_baseline["frozen_problem"]["source_direction_project"],
                "current": baseline["frozen_problem"]["source_direction_project"],
            },
            "accelerator_pulse": {
                "prior": prior_baseline["frozen_problem"]["accelerator_pulse"],
                "current": baseline["frozen_problem"]["accelerator_pulse"],
            },
            "fly2_sha256": {
                "prior": prior_baseline["frozen_problem"]["fly2_sha256"],
                "current": baseline["frozen_problem"]["fly2_sha256"],
            },
        },
        "consumed_trials": [{
            key: baseline[key] for key in ("manifest", "manifest_sha256", "consumer_projection")
        }],
        **result,
    }


def audit(definition_path: Path, freeze_dir: Path | None = None) -> dict[str, Any]:
    """Audit five immutable trials under one contract-owned numerical profile."""
    definition = _load_object(definition_path)
    role = definition.get("role")
    if definition.get("schema_version") != 1 or role not in {
        "mrtof_downstream_fixed_grid_workpoint_definition",
        "mrtof_downstream_transported_jacobian_definition",
    }:
        raise ModelContractError("invalid downstream workpoint definition role")
    contract_path = Path(definition["contract"])
    contract = _load_object(contract_path)
    if role == "mrtof_downstream_transported_jacobian_definition":
        return audit_transported(definition, contract, contract_path, freeze_dir)
    if set(definition) != {"schema_version", "role", "contract", "baseline_manifest", "perturbation_manifests"}:
        raise ModelContractError("definition only transports contract and trial paths; numerical overrides are forbidden")
    baseline = read_trial_observation(Path(definition["baseline_manifest"]), freeze_dir / "baseline" if freeze_dir else None)
    perturbation_map = definition.get("perturbation_manifests")
    if not isinstance(perturbation_map, dict) or set(perturbation_map) != set(UNKNOWN_NAMES):
        raise ModelContractError("definition must bind one perturbation manifest per downstream voltage")
    target_k = _finite(contract["nominal"]["target_drift_period_ratio"], "target K")
    if baseline["frozen_problem"]["targets"]["target_drift_period_ratio"] != target_k:
        raise ModelContractError("contract target K differs from the frozen trials")
    perturbations = [read_trial_observation(Path(perturbation_map[name]), freeze_dir / name if freeze_dir else None)
                     for name in UNKNOWN_NAMES]
    numerics = resolve_numerics(contract, baseline)
    if resolve_active_stripe_axes(contract["downstream_fixed_grid_workpoint_profile"]) != (0, 1):
        raise ModelContractError("single active Stripe requires the staged controller, not a full four-axis audit")
    result = solve_linearized_step(
        baseline, perturbations,
        **{key: value for key, value in numerics.items() if key != "active_stripe_axes"},
    )
    stripes = result["proposed_voltages_v"][:2]
    seed = contract["dual_stripe_l0"]["operating_seed_search"]
    energy = baseline["frozen_problem"]["selected_axial_energy_per_charge_v"]
    if (min(map(abs, stripes)) / max(map(abs, stripes)) < seed["minimum_bias_magnitude_ratio"]
            or abs(stripes[0] - stripes[1]) < energy * seed["minimum_bias_separation_fraction_of_nominal_energy"]):
        raise ModelContractError("proposed Stripe pair violates the seed nondegeneracy rules")
    return {
        "schema_version": 1,
        "role": "mrtof_downstream_fixed_grid_workpoint_audit",
        "status": "linearized_candidate_step",
        "qualification": "linearized_candidate_proposal__requires_real_flight_confirmation_on_reused_response_fields",
        "target_drift_period_ratio": target_k,
        "contract_sha256": file_sha256(contract_path),
        "native_bank_identity": baseline["frozen_problem"].get("native_bank_identity"),
        "resolved_numerics": numerics,
        "consumed_trials": [
            {key: trial[key] for key in ("manifest", "manifest_sha256", "consumer_projection")}
            for trial in (baseline, *perturbations)
        ],
        "baseline_manifest": baseline["manifest"],
        "perturbation_manifests": {
            name: str(Path(perturbation_map[name]).resolve()) for name in UNKNOWN_NAMES
        },
        **result,
    }


def _hold_trial_sources(stack, manifests: list[Path]) -> int:
    """Preserve the original terminal byte and all present recorded read handles."""
    from msplatform.execution.file_lock import shared_process_file_lock
    from msplatform.execution.terminal_publication import TERMINAL_LOCK_NAME
    from msplatform.io.file_identity import held_read_file
    from msplatform.io.manifest_records import require_completed_terminal_publication
    count = 0
    for manifest_path in manifests:
        stack.enter_context(shared_process_file_lock(manifest_path.parent / TERMINAL_LOCK_NAME))
        count += 1
        require_completed_terminal_publication(manifest_path)
        stack.enter_context(held_read_file(manifest_path))
        count += 1
        manifest = _load_object(manifest_path)
        for record in [*manifest['outputs'], *manifest['inputs'].values(), manifest['run_config']]:
            value = record if isinstance(record, str) else record['path']
            path = Path(value)
            if not path.is_absolute():
                path = manifest_path.parent / path
            if path.is_file():
                stack.enter_context(held_read_file(path))
                count += 1
    return count


_IMPLEMENTATIONS = (
    'applications/mr_workpoint_audit.py', 'applications/mr_workpoint_observation.py',
    'applications/static_field_binding.py', 'assembly/models/oa_mr_flight.py',
    'components/multi_reflection_tof/workpoint_math.py',
    'components/multi_reflection_tof/operating_authority.py',
    'components/multi_reflection_tof/joint_mirror_stripe_l0.py',
    'components/multi_reflection_tof/prism_workpoint_math.py',
    'components/multi_reflection_tof/physical_model.py', 'io/file_identity.py',
    'execution/retention.py', 'io/manifest_records.py',
)


def _fixed_grid_action(session, *, arguments, contract: Path, source_guard_count: int, limits) -> dict:
    from importlib.resources import files
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution import powershell_action as transport
    from msplatform.execution.processes import ProcessExecutionError
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record
    failure_stage = 'freeze_inputs'
    summary_path = session.artifact_run_dir / 'summary.json'
    try:
        capacity = arguments.get('CapacityWorkflowSession')
        if capacity is not None and (capacity.get('status') != 'active'
                or capacity.get('lease_id') != session.capacity_session['lease_id']):
            raise ValueError('Fixed-grid Store capacity identity differs.')
        startup = session.declare_file(session.result_dir / 'artifact_capacity_gate_startup.json', 'required_evidence')
        write_json_atomic(startup, dict(session=session.capacity_session, source_guard_count=source_guard_count, owner='parent_store'))
        frozen_contract = session.declare_file(session.input_dir / 'contract.json', 'required_evidence')
        session.add_input('contract.json', freeze_file(contract, frozen_contract, retention_role='required_evidence'))
        prior = bool(str(arguments.get('PriorWorkpointManifest') or '').strip())
        definition = dict(schema_version=1,
            role='mrtof_downstream_transported_jacobian_definition' if prior else 'mrtof_downstream_fixed_grid_workpoint_definition',
            contract=str(frozen_contract), baseline_manifest=str(Path(arguments['BaselineManifest']).resolve(strict=True)))
        if prior:
            definition['prior_workpoint_manifest'] = str(Path(prior).resolve(strict=True))
        else:
            definition['perturbation_manifests'] = dict(zip(UNKNOWN_NAMES,
                (str(Path(arguments[name]).resolve(strict=True)) for name in _PERTURBATION_ARGUMENTS), strict=True))
        definition_path = session.declare_file(session.input_dir / 'workpoint_definition.json', 'required_evidence')
        write_json_atomic(definition_path, definition)
        session.add_input(definition_path.name, file_record(definition_path, 'required_evidence'))
        sources = []
        # The common owner's nested authority directory is not a worker input.
        frozen_inputs = [frozen_contract, definition_path]
        for relative in _IMPLEMENTATIONS:
            source = Path(str(files('msplatform').joinpath(relative))).resolve(strict=True)
            destination = session.declare_file(session.input_dir / source.name, 'required_evidence')
            session.add_input(destination.name, freeze_file(source, destination, retention_role='required_evidence'))
            sources.append(source)
            frozen_inputs.append(destination)
        config = _load_object(session.run_config)
        config['parameters'] = dict(solver_execution='none', consumer_projection_id='mrtof_downstream_workpoint_observation',
            consumed_scope='run_config_and_two_trial_json_outputs__not_full_PA_verification',
            numerical_authority='contract.downstream_fixed_grid_workpoint_profile',
            jacobian_source='transported_prior_fine_grid_audit' if prior else 'four_same_problem_perturbation_flights')
        write_json_atomic(session.run_config, config)
        failure_stage = 'audit_five_trials'
        proposal_path = session.declare_file(session.result_dir / 'downstream_fixed_grid_workpoint.json', 'required_evidence')
        session.run_process('fixed_grid_action', executable=session.context.python_executable,
            arguments=['-I', '-B', '-m', 'msplatform.applications.mr_workpoint_audit', '--definition', str(definition_path),
                '--output', str(proposal_path), '--freeze-input-dir', str(session.input_dir / 'trials')],
            role='GATE', stage='mr_native_condition', limits=limits,
            immutable_input_records=[file_record(path.resolve(strict=True), 'required_evidence')
                for path in [*sources, *frozen_inputs]])
        for index, path in enumerate((p for p in (session.input_dir / 'trials').rglob('*') if p.is_file()), 1):
            session.add_input(f'trial_projection_{index:02d}', file_record(path, 'required_evidence'))
        proposal = _load_object(proposal_path)
        config = _load_object(session.run_config)
        config['parameters'].update(consumed_trials=proposal['consumed_trials'], resolved_numerics=proposal['resolved_numerics'])
        write_json_atomic(session.run_config, config)
        summary = dict(schema_version=1, role='mrtof_downstream_fixed_grid_workpoint_summary', status='success',
            **{name: proposal[name] for name in ('qualification','target_drift_period_ratio','classification','proposed_voltages_v','trust_scale')},
            jacobian_use=proposal.get('jacobian_use', 'measured_same_problem_forward_stencil'),
            required_next_action='reuse_response_fields_and_validate_proposal_with_real_center_flight')
        write_json_atomic(summary_path, summary)
        result = transport.result(session, summary, 'success')
        result['required_output_paths'].append(proposal_path)
        return result
    except BaseException as failure:
        summary = dict(schema_version=1, role='mrtof_downstream_fixed_grid_workpoint_summary', status='failed',
            failure_stage=failure_stage, reason='Downstream fixed-grid workpoint audit failed.' if isinstance(failure, ProcessExecutionError) else str(failure))
        write_json_atomic(summary_path, summary)
        if isinstance(failure, ProcessExecutionError):
            return transport.result(session, summary, 'failed')
        failure.failure_output_paths = transport.declare_files(session)
        raise


_PERTURBATION_ARGUMENTS = ('Stripe1PerturbationManifest','Stripe2PerturbationManifest','Prism1PerturbationManifest','Prism2PerturbationManifest')


def execute_fixed_grid(context, *, artifact_store, run_id: str, arguments: Mapping[str, Any],
                       policy, retention, limits, committed_new_bytes: int) -> dict:
    """Admit cold sources and run the fixed operation within its parent Store."""
    from contextlib import ExitStack
    from functools import partial
    from importlib.resources import files
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import file_record
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    required = {'BaselineManifest','RunId','WorkspaceRoot','ArtifactRoot','PythonExe'}
    allowed = required | set(_PERTURBATION_ARGUMENTS) | {'PriorWorkpointManifest','CapacityWorkflowSession','ContractPath'}
    prior = bool(str(arguments.get('PriorWorkpointManifest') or '').strip())
    perturbations = [bool(str(arguments.get(name) or '').strip()) for name in _PERTURBATION_ARGUMENTS]
    if not required <= set(arguments) or set(arguments) - allowed:
        raise ValueError('Fixed-grid action requires its exact scientific arguments')
    if prior and any(perturbations) or not prior and not all(perturbations):
        raise ValueError('Supply either PriorWorkpointManifest or all four perturbation manifests.')
    if arguments['RunId'] != run_id or Path(arguments['PythonExe']).resolve() != context.python_executable.resolve():
        raise ValueError('Fixed-grid action differs from its Store/tool identity')
    manifest_paths = [Path(arguments['BaselineManifest']).resolve(strict=True),
        *([Path(arguments['PriorWorkpointManifest']).resolve(strict=True)] if prior else
          [Path(arguments[name]).resolve(strict=True) for name in _PERTURBATION_ARGUMENTS])]
    contract = Path(arguments.get('ContractPath') or str(files('msplatform.components.multi_reflection_tof').joinpath('config/mr_physical_model_v2.json'))).resolve(strict=True)
    with ExitStack() as stack:
        count = _hold_trial_sources(stack, manifest_paths)
        contract_record = file_record(contract, 'required_evidence')
        stack.enter_context(guarded_file_identity(contract, expected_bytes=contract_record['bytes'], expected_sha256=contract_record['sha256']))
        records = [file_record(path, 'required_evidence') for path in manifest_paths]
        return run_managed_stage(context,
            descriptor=dict(project='multi_reflection_tof', mode='downstream_fixed_grid_workpoint', software=['Python 3.11','NumPy']),
            run_id=run_id, payload=dict(store_managed=True, scientific_child='downstream_fixed_grid_workpoint'),
            committed_new_bytes=committed_new_bytes, commitment_inputs=[policy, contract_record, *records], retention=retention,
            expected_operation_ids=['fixed_grid_action'], operation_dependencies={},
            action=partial(_fixed_grid_action, arguments=arguments, contract=contract, source_guard_count=count, limits=limits),
            action_record=file_record(Path(__file__), 'required_evidence'), protected_paths=[contract, *manifest_paths],
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--definition", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--freeze-input-dir", type=Path)
    args = parser.parse_args()
    result = audit(args.definition, args.freeze_input_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"MRTOF_DOWNSTREAM_FIXED_GRID_WORKPOINT={result['status']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
