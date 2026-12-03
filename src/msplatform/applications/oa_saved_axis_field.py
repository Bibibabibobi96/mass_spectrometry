"""Run and publish one saved-field observation using the common Store owner."""

from datetime import datetime
from functools import partial
from pathlib import Path
from uuid import uuid4

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.results.oa_saved_axis_field import KIND, write_saved_axis_field


PROJECT = 'single_reflection_oa_tof_mass_analyzer'


def sample_saved_axis_field(request, *, context, artifact_store):
    if type(request) is not OaSavedAxisFieldRequest:
        raise TypeError('expected OaSavedAxisFieldRequest')
    policy, authority = read_stage_policy(context, KIND, required_roles=('required_evidence', 'solver_native_binary'))
    manifests = {'source_formal_manifest': dict(request.formal_manifest)}
    if request.backend == 'comsol':
        from msplatform.adapters.comsol.oa_axis_sampling import OPERATION, execute_saved_axis_sampling

        manifests.update(source_flight_manifest=dict(request.flight_manifest),
                         source_diagnostic_manifest=dict(request.diagnostic_manifest))
        sample = partial(execute_saved_axis_sampling, flight_manifest=request.flight_manifest,
                         formal_manifest=request.formal_manifest, diagnostic_manifest=request.diagnostic_manifest)
        operation_ids, dependencies, software = (OPERATION,), {}, ['COMSOL', 'MATLAB']
    else:
        from msplatform.adapters.simion.oa_axis_sampling import DEPENDENCIES, OPERATIONS, execute_historical_axis_sampling

        simion = context.tools.get('simion')
        if simion is None or not simion.is_file():
            raise ValueError('saved OA axis sampling requires a configured SIMION executable')
        sample = partial(execute_historical_axis_sampling, manifest_record=request.formal_manifest,
                         artifact_project_root=Path(request.formal_manifest['path']).parent.parent,
                         simion_executable=simion)
        operation_ids, dependencies, software = OPERATIONS, DEPENDENCIES, ['SIMION']

    started = datetime.now().strftime('%Y%m%d_%H%M%S')
    run_id = f'{started}__analysis__{request.backend}__axis-{uuid4().hex[:12]}'
    budget = policy['limits']['transient_run_directory_bytes']
    with guarded_input_records(manifests.values()), standalone_native_store(
        artifact_store, task_key=f'{KIND}:{run_id}', budget=budget,
    ) as scope:
        result = run_managed_stage(
            context, descriptor={'project': PROJECT, 'mode': KIND, 'software': software},
            run_id=run_id, payload={'action': KIND, 'backend': request.backend, 'stage_policy': policy},
            committed_new_bytes=budget, commitment_inputs=[authority], retention=policy['artifact_retention'],
            source_references=[{'manifest_record': record} for record in manifests.values()],
            expected_operation_ids=operation_ids, operation_dependencies=dependencies,
            action=partial(_publish_observations, sample=sample, backend=request.backend, manifests=manifests,
                           limits=policy['limits']), action_record=file_record(Path(__file__), 'required_evidence'),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
        )
        scope['reported_status'] = result['status']
    return {'manifest': result['manifest'], 'parent_run_id': scope['parent_run_id'], 'product_id': 'axis_field'}


def _publish_observations(session, *, sample, backend, manifests, limits):
    native = sample(session, limits=limits)
    metadata = dict(manifests, backend=backend, geometry=native['geometry'], parent_model_saved=False,
                    native_field_solve_count=0, native_particle_solve_count=0)
    if backend == 'comsol':
        metadata.update(dataset=native['dataset'], model=native['model'])
    else:
        session.add_input('source_formal_manifest', dict(manifests['source_formal_manifest'], retention_role='required_evidence'))
        session.add_input('source_geometry', dict(native['geometry'], retention_role='required_evidence'))
        metadata['no_historical_iob_or_program'] = native['no_historical_iob_or_program']
    path = session.declare_file(session.result_dir/'axis_field.parquet', 'required_evidence')
    write_saved_axis_field(native['csv'], path, backend=backend)
    native['csv'].unlink()
    product = {'schema_version': 1, 'kind': KIND, 'status': 'complete', 'metadata': metadata,
               'data': {'samples': file_record(session.canonical_path(path), 'required_evidence')}}
    return {'status': 'success', 'summary': {'scope': 'saved_field_read_only', 'solve_calls': 0},
            'output_paths': [str(path)], 'required_output_paths': [str(path)], 'retention_preserve_paths': [],
            'manifest_extra_fields': {'products': {'axis_field': product}}}
