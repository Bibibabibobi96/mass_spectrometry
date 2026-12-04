"""Publish the original measured prism report inside the existing parent Store.

No new fit, field, flight or workpoint controller is calculated here. The exact
already-produced decision is preserved by the same native-stage publication owner.
"""
from __future__ import annotations

from functools import partial
import json
import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.execution.powershell_action import result
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.io.manifest_records import file_record, guarded_input_records, require_completed_terminal_publication
from msplatform.results import mr_prism_model as records_owner

_INPUTS = {
    'baseline_manifest': 'BaselineManifest', 'workpoint_contract': 'WorkpointContractPath',
    'p1_child_manifest': 'Prism1ChildManifest', 'p2_child_manifest': 'Prism2ChildManifest',
    'controller_source': 'ControllerSourcePath', 'controller_state_source': 'ControllerStateSourcePath',
    'controller_transport_source': 'ControllerTransportSourcePath',
}


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ModelContractError('Prism model source must be a JSON object')
    return value


def _admit(arguments: Mapping[str, Any], selected: Mapping[str, Mapping[str, Any]]) -> None:
    decision = _read(Path(selected['measured_decision']['path']))
    anchor = Path(selected['baseline_manifest']['path'])
    if (decision.get('schema_version') != 1 or decision.get('role') != 'mrtof_prism_preclosure_decision'
            or decision.get('status') != 'proposed'
            or decision.get('model_representation') == 'transported_local_approximation'
            or decision.get('full_workpoint_qualified') is not False):
        raise ModelContractError('Prism report requires the original measured proposed P model, not qualification or a transported fit')
    if Path(str(decision.get('anchor_manifest', ''))).resolve() != anchor:
        raise ModelContractError('Prism decision anchor differs from its selected source')
    matrix = decision.get('physical_jacobian_rows')
    if (not isinstance(matrix, list) or len(matrix) != 2
            or any(not isinstance(row, list) or len(row) != 2 for row in matrix)
            or any(not math.isfinite(float(value)) for row in matrix for value in row)):
        raise ModelContractError('Prism report requires a finite measured 2x2 model')
    declared = decision.get('measured_model_sources')
    if not isinstance(declared, Mapping) or set(declared) != {'baseline_manifest','p1_child_manifest','p2_child_manifest'}:
        raise ModelContractError('Fresh prism model must bind the actual measured anchor and column source records')
    for name, record in declared.items():
        expected = selected[name]
        if (not isinstance(record, Mapping) or Path(str(record.get('path',''))).resolve() != Path(expected['path'])
                or record.get('bytes') != expected['bytes']
                or str(record.get('sha256','')).upper() != expected['sha256'].upper()):
            raise ModelContractError('Prism measured column source identity differs: ' + name)
    manifests = [Path(selected[name]['path']) for name in ('baseline_manifest','p1_child_manifest','p2_child_manifest')]
    if len(set(manifests)) != 3:
        raise ModelContractError('Prism report requires distinct anchor and two measured columns')
    for source in manifests:
        require_completed_terminal_publication(source)
        manifest = _read(source)
        if (manifest.get('schema_version') != 2 or manifest.get('status') != 'success'
                or (manifest.get('project'), manifest.get('mode')) not in {
                    ('instrument_assembly','oa_mr'), ('multi_reflection_tof','finite_3d_two_prism_voltage_trial')}):
            raise ModelContractError('Prism report sources must be successful recorded flight manifests')
    policy = decision.get('prism_controller_policy')
    if policy is not None:
        if 'prism_controller_policy' not in selected or not isinstance(policy, Mapping):
            raise ModelContractError('Prism decision controller policy is not selected')
        expected = selected['prism_controller_policy']
        if (Path(str(policy.get('path', ''))).resolve() != Path(expected['path'])
                or str(policy.get('sha256','')).upper() != expected['sha256'].upper()):
            raise ModelContractError('Prism decision controller policy differs from its selected source')
    elif arguments.get('PrismControllerPolicyPath'):
        raise ModelContractError('Selected controller policy is absent from the measured decision')


def _publish(session, *, selected):
    # Keep registered original paths: the unchanged decision points to its real
    # anchor, whose admitted observation is reused by the scientific controller.
    # No second copy of the parent's already-frozen contract/controller is made.
    for name, record in selected.items():
        session.add_input(name, record)
    config = _read(session.run_config)
    config['parameters'] = dict(control_stage='prism_preclosure', measured_model_only=True, full_workpoint_qualified=False)
    write_json_atomic(session.run_config, config)
    decision_path = session.result_dir / 'prism_preclosure_decision.json'
    decision = session.declare_file(decision_path, classify_file(decision_path))
    freeze_file(Path(selected['measured_decision']['path']), decision, retention_role='required_evidence')
    summary = dict(schema_version=1, role='mrtof_prism_model_summary', status='success', full_workpoint_qualified=False)
    summary_path = session.declare_file(session.artifact_run_dir / 'summary.json', 'required_evidence')
    write_json_atomic(summary_path, summary)
    return result(session, summary, 'success')


def execute_model(context, *, artifact_store, run_id: str, arguments: Mapping[str, Any],
                  policy: Mapping[str, Any], retention: Mapping[str, Any],
                  limits: Mapping[str, Any], committed_new_bytes: int) -> dict:
    """Seal one caller-selected measured report; launch no process or lifecycle."""
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('Prism model publication requires its existing parent Store scope')
    if arguments.get('RunId') != run_id:
        raise ValueError('Prism model RunId differs from its Store identity')
    selected = {name: file_record(Path(arguments[parameter]).resolve(strict=True), 'required_evidence')
                for name, parameter in _INPUTS.items()}
    selected['measured_decision'] = file_record(Path(arguments['DecisionPath']).resolve(strict=True), 'required_evidence')
    if arguments.get('PrismControllerPolicyPath'):
        selected['prism_controller_policy'] = file_record(Path(arguments['PrismControllerPolicyPath']).resolve(strict=True), 'required_evidence')
    sources = [*selected.values(), file_record(Path(__file__), 'required_evidence'),
               file_record(Path(records_owner.__file__), 'required_evidence')]
    with guarded_input_records(sources):
        _admit(arguments, selected)
        return run_managed_stage(context, artifact_store=artifact_store,
            descriptor=dict(project='multi_reflection_tof', mode='prism_preclosure_analysis', software=['Python 3.11','NumPy']),
            run_id=run_id, payload=dict(store_managed=True, scientific_child='prism_preclosure_analysis'),
            committed_new_bytes=committed_new_bytes, commitment_inputs=[policy, *sources], retention=retention,
            expected_operation_ids=(), operation_dependencies={}, action=partial(_publish, selected=selected),
            action_record=file_record(Path(__file__), 'required_evidence'),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api)
