"""Read OA axis samples from one manifest-bound historical COMSOL solution."""
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path

from msplatform.adapters.comsol.native_execution import declare_runtime_files, freeze_native_sources, matlab_text, require_launcher_completion
from msplatform.execution.native_source_guard import guard_formal_v1, guard_historical_run
from msplatform.io.manifest_records import file_record, validate_file_record, verify_record
from msplatform.io.file_identity import guarded_file_identity

PROJECT = 'single_reflection_oa_tof_mass_analyzer'
FLIGHT_MODE = 'formal_vnext_zero_change_validation'
DIAGNOSTIC_MODE = 'formal_cross_solver_diagnostics'
OPERATION = 'oa_comsol_axis_sample'
RESOURCE = 'export_axis_field_profiles.m'
VECTOR_OPERATION = 'oa_comsol_vector_sample'
VECTOR_RESOURCE = 'export_accelerator_vector_field_samples.m'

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


def _execute_sampler(session, *, model, geometry, flight_manifest, formal_manifest, diagnostic_manifest,
                     limits, operation, resource, stem, output_setting, extra_settings=None, extra_records=()):
    launcher, frozen = freeze_native_sources(session, ('comsolstartup.m', resource))
    script = launcher.parent.parent / 'matlab' / resource
    for name, record in (('source_model', model), ('source_geometry', geometry),
                         ('source_flight_manifest', flight_manifest), ('source_formal_manifest', formal_manifest),
                         ('source_diagnostic_manifest', diagnostic_manifest)):
        session.add_input(name, dict(record, retention_role='solver_native_binary' if name == 'source_model' else 'required_evidence'))
    output = session.declare_file(session.result_dir/(stem+'.native.csv'), 'lightweight_optional')
    task = session.declare_file(session.input_dir/(stem+'.m'), 'required_evidence')
    bootstrap = session.declare_file(session.log_dir/(stem+'.bootstrap.log'), 'required_evidence')
    completion = session.declare_file(session.log_dir/(stem+'.launcher.json'), 'required_evidence')
    runtime = session.run_dir/'comsol_runtime'/('axis' if stem == 'comsol_axis' else stem); runtime.mkdir(parents=True)
    settings = {'OATOF_PROJECT_ROOT':str(script.parent), 'OATOF_COMSOL_MODEL_PATH':model['path'],
                output_setting:str(output), **(extra_settings or {})}
    task.write_text(''.join(f'setenv({matlab_text(k)},{matlab_text(v)});\n' for k,v in settings.items())
                    + f'run({matlab_text(script)});\n', encoding='utf-8', newline='\n')
    host=json.dumps({k:str(getattr(session.context,k)) for k in ('workspace','python_executable','host_state_path','policy_path')})
    args=['-NoProfile','-File',str(launcher),'-HostContextJson',host,'-WorkingDirectory',str(session.run_dir),
        '-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),'-MatlabRootPath',str(session.context.tools['matlab_root']),
        '-TaskScript',str(task),'-ReportPath',str(bootstrap),'-StartupAttempts','1','-RunId',session.run_id,
        '-RunDir',str(runtime),'-CompletionPath',str(completion)]
    records=[*frozen,dict(model,retention_role='solver_native_binary'),geometry,*extra_records,file_record(task,'required_evidence')]
    try:
        session.run_process(operation,executable=session.context.powershell_executable,arguments=args,
            role='COMSOL',stage='solver',limits=limits,immutable_input_records=records)
    finally:
        declare_runtime_files(session,runtime,bootstrap=bootstrap)
    for record in records: verify_record('OA saved sampling immutable input',record)
    require_launcher_completion(completion,session.run_id)
    if 'STATUS=PASS' not in bootstrap.read_text(encoding='utf-8-sig').splitlines() or not output.is_file():
        raise ValueError('saved OA sampler did not complete')
    return {'csv':output, 'model':model, 'geometry':geometry, 'dataset':'dset1',
            'source_flight_manifest':dict(flight_manifest),'source_formal_manifest':dict(formal_manifest),
            'source_diagnostic_manifest':dict(diagnostic_manifest),'bootstrap':bootstrap,'completion':completion,
            'native_field_solve_count':0,'native_particle_solve_count':0,'parent_model_saved':False}


def execute_saved_axis_sampling(session, *, flight_manifest, formal_manifest, diagnostic_manifest, limits):
    """Run one declared read-only sampler; caller owns Store and CSV publication."""
    with guard_saved_axis_sources(flight_manifest=flight_manifest, formal_manifest=formal_manifest,
                                  diagnostic_manifest=diagnostic_manifest) as (model, geometry):
        return _execute_sampler(session,model=model,geometry=geometry,flight_manifest=flight_manifest,
            formal_manifest=formal_manifest,diagnostic_manifest=diagnostic_manifest,limits=limits,
            operation=OPERATION,resource=RESOURCE,stem='comsol_axis',output_setting='OATOF_COMSOL_FIELD_CSV',
            extra_settings={'OATOF_RESOLVED_GEOMETRY_JSON':geometry['path']})


def execute_saved_vector_sampling(session, *, flight_manifest, formal_manifest, diagnostic_manifest,
                                  sample_record, limits):
    """Sample every explicitly protected SIMION-selected coordinate on saved dset1."""
    sample = validate_file_record(sample_record, 'SIMION-selected sample CSV')
    path = Path(sample['path'])
    if not path.is_absolute() or path.suffix.lower() != '.csv':
        raise ValueError('explicit absolute SIMION sample CSV required')
    with guard_saved_axis_sources(flight_manifest=flight_manifest, formal_manifest=formal_manifest,
                                  diagnostic_manifest=diagnostic_manifest) as (model, geometry):
        with guarded_file_identity(path, expected_bytes=sample['bytes'], expected_sha256=sample['sha256']):
            result = _execute_sampler(session,model=model,geometry=geometry,flight_manifest=flight_manifest,
                formal_manifest=formal_manifest,diagnostic_manifest=diagnostic_manifest,limits=limits,
                operation=VECTOR_OPERATION,resource=VECTOR_RESOURCE,stem='comsol_vector',
                output_setting='OATOF_COMSOL_VECTOR_FIELD_CSV',
                extra_settings={'OATOF_ACCELERATOR_SAMPLE_CSV':str(path)},extra_records=(sample,))
            result['source_simion_samples']=sample
            return result
