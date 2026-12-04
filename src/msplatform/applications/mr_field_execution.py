"""Execute one explicitly selected MR field provider in the active Store scope."""
from __future__ import annotations

from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal, Mapping
import json

from msplatform.execution import powershell_action as _powershell
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore


def run_provider(context: ExecutionContext, *, artifact_store: ArtifactStore,
                 kind: Literal['field_comsol', 'field_simion'], arguments: Mapping[str, Any],
                 policy: Mapping[str, Any], limits: Mapping[str, Any]) -> dict:
    """Admit the current request and launch its fixed native action, once."""
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    if kind == 'field_comsol':
        from msplatform.applications import mr_corridor_field as provider
        resource = 'adapters/comsol/launcher/run_corridor_field_provider.ps1'
        mode, software = 'same_mesh_ps_field_provider', ['COMSOL=6.4', 'MATLAB=R2025b', 'Python 3.11']
        required = {'WorkspaceRoot', 'ArtifactRoot'}
    elif kind == 'field_simion':
        from msplatform.applications import mr_native_field as provider
        resource = 'adapters/simion/resources/run_native_static_field_provider.ps1'
        mode, software = 'native_static_field_provider', ['SIMION 2020', 'Python 3.11']
        required = {'HostContextJson'}
    else:
        raise ValueError('Unknown MR field provider kind')
    required |= {'RequestPath', 'RunId', 'Approved', 'PythonExe'}
    if set(arguments) != required or arguments['Approved'] is not True:
        raise ValueError('MR field child requires its exact approved action arguments')
    script = Path(str(files('msplatform').joinpath(resource))).resolve(strict=True)
    request_path = Path(arguments['RequestPath']).resolve(strict=True)
    request_record = file_record(request_path, 'required_evidence')
    with guarded_file_identity(request_path, expected_bytes=request_record['bytes'],
                               expected_sha256=request_record['sha256']):
        plan = provider.compile_request(json.loads(request_path.read_text(encoding='utf-8-sig')))
        budget = int(plan['committed_new_bytes' if kind == 'field_simion' else 'artifact_budget_bytes'])
        retention = (dict(plan['artifact_retention']) if kind == 'field_comsol' else
            dict(policy_version=1, **{'class': 'solver_review'},
                 reason='Native static PA payloads retained for downstream consumers.'))
        # RunId belongs to the Store descriptor; neither native action accepts it.
        native_arguments = {name: value for name, value in arguments.items() if name != 'RunId'}
        action_record = file_record(Path(_powershell.__file__), 'required_evidence')
        records = [request_record, file_record(Path(provider.__file__), 'required_evidence'),
                   file_record(Path(__file__), 'required_evidence'), action_record]
        return run_managed_stage(context,
            descriptor=dict(project='multi_reflection_tof', mode=mode, software=software),
            run_id=arguments['RunId'], payload=dict(store_managed=True, scientific_child=mode),
            committed_new_bytes=budget,
            commitment_inputs=[policy, file_record(script, 'required_evidence'), *records],
            retention=retention, expected_operation_ids=['field_action'], operation_dependencies={},
            action=partial(_powershell.action, operation_id='field_action', script=script,
                arguments=native_arguments, limits=limits, source_records=records,
                stage='mr_native_condition', include_all=True),
            action_record=action_record,
            protected_paths=[request_path], use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)
