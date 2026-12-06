"""Run and publish one saved-field observation using the common Store owner."""

from contextlib import contextmanager, ExitStack
from datetime import datetime
from functools import partial
from pathlib import Path
from uuid import uuid4

from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
from msplatform.adapters.simion.tool_paths import available_simion_2020_executable
from msplatform.execution.native_source_guard import guard_formal_v1, guard_historical_run
from msplatform.execution.resources import resource_path
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.results.oa_saved_axis_field import KIND, write_saved_axis_field


PROJECT = 'single_reflection_oa_tof_mass_analyzer'
FLIGHT_MODE = 'formal_vnext_zero_change_validation'
DIAGNOSTIC_MODE = 'formal_cross_solver_diagnostics'


@contextmanager
def guard_saved_axis_sources(*, flight_manifest, formal_manifest, diagnostic_manifest):
    """Hold exactly the old model and the geometry used in its recorded diagnosis."""
    flight_manifest = validate_file_record(flight_manifest, 'historical flight')
    formal_manifest = validate_file_record(formal_manifest, 'historical formal assets')
    diagnostic_manifest = validate_file_record(diagnostic_manifest, 'historical axis diagnostic')
    with ExitStack() as held:
        flight = held.enter_context(guard_historical_run(flight_manifest, expected_project=PROJECT, expected_mode=FLIGHT_MODE))
        diagnostic = held.enter_context(guard_historical_run(diagnostic_manifest, expected_project=PROJECT, expected_mode=DIAGNOSTIC_MODE))
        formal_path = Path(formal_manifest['path'])
        _, assets = held.enter_context(guard_formal_v1(formal_manifest, project_id=PROJECT,
            artifact_project_root=formal_path.parent.parent, asset_roles=('comsol_model',)))
        model = file_record(assets['comsol_model'], 'solver_native_binary')
        declared = validate_file_record(flight.manifest.get('inputs', {}).get('candidate_mph'), 'historical flight model')
        if flight.config.get('inputs', {}).get('candidate_mph') != declared['path']:
            raise ValueError('historical model input/config identity differs')
        if any(str(model[key]).lower() != str(declared[key]).lower() for key in ('bytes','sha256')):
            raise ValueError('formal model and flight model identity differ')
        def external_input(name):
            record = validate_file_record(diagnostic.manifest.get('inputs', {}).get(name), 'diagnostic '+name)
            declared_path = diagnostic.config.get('inputs', {}).get(name)
            if not isinstance(declared_path, str) or Path(record['path']).resolve() != Path(declared_path).resolve():
                raise ValueError('axis diagnosis input/config identity differs')
            return record
        original = external_input('formal_source_manifest')
        if (Path(original['path']).resolve() != Path(flight_manifest['path']).resolve()
                or any(str(original[key]).lower() != str(flight_manifest[key]).lower() for key in ('bytes','sha256'))):
            raise ValueError('axis diagnosis does not bind supplied historical flight')
        diagnostic_model = external_input('formal_comsol_model')
        if (Path(diagnostic_model['path']).resolve() != Path(model['path']).resolve()
                or any(str(diagnostic_model[key]).lower() != str(model[key]).lower() for key in ('bytes','sha256'))):
            raise ValueError('axis diagnosis model identity differs')
        geometry = diagnostic.input('resolved_geometry')
        yield model, geometry



@contextmanager
def guard_saved_simion_fields(manifest_record):
    """Keep the exact recorded PA family and current path helper through publication."""
    from msplatform.adapters.simion.oa_axis_sampling import ROLES, GEOMETRY_ROLE
    with guard_formal_v1(manifest_record, project_id=PROJECT,
                         artifact_project_root=Path(manifest_record['path']).parent.parent,
                         asset_roles=(*ROLES, GEOMETRY_ROLE)) as (manifest, sources):
        native_path = file_record(resource_path('native_run_path.lua'), 'required_evidence')
        with guarded_input_records((native_path,)):
            yield dict(manifest_record=manifest_record, admitted_manifest=manifest,
                       source_paths=sources, native_path_record=native_path)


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

        sample = execute_historical_axis_sampling
        operation_ids, dependencies, software = OPERATIONS, DEPENDENCIES, ['SIMION']

    started = datetime.now().strftime('%Y%m%d_%H%M%S')
    run_id = f'{started}__analysis__{request.backend}__axis-{uuid4().hex[:12]}'
    budget = policy['limits']['transient_run_directory_bytes']
    with ExitStack() as source_guards:
        source_guards.enter_context(guarded_input_records(manifests.values()))
        if request.backend == 'simion':
            binding = source_guards.enter_context(guard_saved_simion_fields(request.formal_manifest))
            simion = available_simion_2020_executable(context.tools.get('simion'))
            if simion is None:
                raise ValueError('saved OA axis sampling requires a configured SIMION executable')
            sample = partial(sample, simion_executable=simion, **binding)
        else:
            model, geometry = source_guards.enter_context(guard_saved_axis_sources(
                flight_manifest=request.flight_manifest, formal_manifest=request.formal_manifest,
                diagnostic_manifest=request.diagnostic_manifest))
            missing = missing_executable_files(comsol_tool_paths(context.tools))
            if missing:
                raise ValueError('saved OA axis sampling requires explicit tool: ' + ', '.join(missing))
            sample = partial(sample, model=model, geometry=geometry)
        with standalone_native_store(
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
    # The RunSession owner retires the private native wire only after writer completion.
    product = {'schema_version': 1, 'kind': KIND, 'status': 'complete', 'metadata': metadata,
               'data': {'samples': file_record(session.canonical_path(path), 'required_evidence')}}
    return {'status': 'success', 'summary': {'scope': 'saved_field_read_only', 'solve_calls': 0},
            'output_paths': [str(path)], 'required_output_paths': [str(path)], 'retention_preserve_paths': [],
            'manifest_extra_fields': {'products': {'axis_field': product}}}
