"""Cold-read selected OA particles from one explicit historical saved model."""
from datetime import datetime
from functools import partial
import json
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from msplatform.adapters.comsol.native_execution import (
    declare_runtime_files, freeze_native_sources, matlab_text, observe_private_comsol_writer, require_launcher_completion,
)
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_source_guard import guard_historical_run, guard_formal_v1
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.inputs.oa_saved_trajectory import OaSavedTrajectoryRequest
from msplatform.io.manifest_records import file_record, validate_file_record, verify_record
from msplatform.results.oa_saved_trajectory import write_saved_trajectory

PROJECT = 'single_reflection_oa_tof_mass_analyzer'
MODE = 'formal_vnext_zero_change_validation'
RESOURCE = 'export_selected_particle_trajectories.m'

def extract_saved_trajectory(request, *, context, artifact_store):
    if type(request) is not OaSavedTrajectoryRequest:
        raise TypeError('expected OaSavedTrajectoryRequest')
    policy, authority = read_stage_policy(context, 'oa_saved_trajectory', required_roles=('required_evidence', 'solver_native_binary'))
    with ExitStack() as held:
        source = held.enter_context(guard_historical_run(request.flight_manifest, expected_project=PROJECT, expected_mode=MODE))
        formal_path = Path(request.formal_manifest['path'])
        _, paths = held.enter_context(guard_formal_v1(request.formal_manifest, project_id=PROJECT,
            artifact_project_root=formal_path.parent.parent, asset_roles=('comsol_model',)))
        declared = validate_file_record(source.manifest.get('inputs', {}).get('candidate_mph', {}),
                                        'model declared by the historical particle flight')
        if source.config.get('inputs', {}).get('candidate_mph') != declared.get('path'):
            raise ValueError('historical model input/config identity differs')
        model = file_record(paths['comsol_model'], 'solver_native_binary')
        if any(str(model.get(k)).lower() != str(declared.get(k)).lower() for k in ('bytes','sha256')):
            raise ValueError('formal model and historical flight identity differ')
        run_id = datetime.now().strftime('%Y%m%d_%H%M%S') + '__analysis__comsol__trajectory-' + uuid4().hex[:12]
        budget = policy['limits']['transient_run_directory_bytes']
        with standalone_native_store(artifact_store, task_key='oa-saved-trajectory:'+run_id, budget=budget) as scope:
            result = run_managed_stage(context, descriptor={'project':PROJECT, 'mode':'oa_saved_trajectory', 'software':['COMSOL','MATLAB']},
                run_id=run_id, payload={'action':'oa_saved_trajectory','stage_policy':policy}, committed_new_bytes=budget,
                commitment_inputs=[authority], retention=policy['artifact_retention'],
                source_references=[{'manifest_record':dict(request.flight_manifest)},
                                   {'asset_manifest_record':dict(request.formal_manifest)}],
                expected_operation_ids=('saved_trajectory',), operation_dependencies={},
                action=partial(_action, request=request, model=model, limits=policy['limits']),
                action_record=file_record(Path(__file__), 'required_evidence'), use_short_execution_path=True,
                completion_api=no_particle_batch_completion_api)
            scope['reported_status'] = result['status']
        return {'manifest': result['manifest'], 'parent_run_id': scope['parent_run_id'], 'product_id':'saved_trajectory'}

def _action(session, *, request, model, limits):
    launcher, frozen = freeze_native_sources(session, ('comsolstartup.m', RESOURCE))
    script = launcher.parent.parent / 'matlab' / RESOURCE
    model_record = dict(model, retention_role='solver_native_binary')
    session.add_input('source_model', model_record)
    session.add_input('source_manifest', dict(request.flight_manifest, retention_role='required_evidence'))
    session.add_input('formal_manifest', dict(request.formal_manifest, retention_role='required_evidence'))
    raw = session.native_work_directory() / 'saved_trajectory.native.csv'
    table = session.declare_file(session.result_dir/'saved_trajectory.parquet', 'required_evidence')
    task = session.declare_file(session.input_dir/'saved_trajectory.m', 'required_evidence')
    bootstrap = session.declare_file(session.log_dir/'saved_trajectory.bootstrap.log', 'required_evidence')
    completion = session.declare_file(session.log_dir/'saved_trajectory.launcher.json', 'required_evidence')
    runtime = session.run_dir/'comsol_runtime'/'saved_trajectory'
    runtime.mkdir(parents=True)
    settings = {'OATOF_COMSOL_MODEL_PATH':model['path'], 'OATOF_COMSOL_TRAJECTORY_CSV':str(raw),
                'OATOF_TRAJECTORY_PARTICLE_IDS':','.join(map(str,request.particle_ids)), 'OATOF_TRAJECTORY_DATASET':request.dataset}
    initialization = ''.join(f'setenv({matlab_text(name)},{matlab_text(value)});\n'
                             for name, value in settings.items())
    task.write_text(f'{initialization}run({matlab_text(script)});\n', encoding='utf-8', newline='\n')
    host = json.dumps({k:str(getattr(session.context,k)) for k in ('workspace','python_executable','host_state_path','policy_path')})
    args = ['-NoProfile','-File',str(launcher),'-HostContextJson',host,'-WorkingDirectory',str(session.run_dir),
            '-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),'-MatlabRootPath',str(session.context.tools['matlab_root']),
            '-TaskScript',str(task),'-ReportPath',str(bootstrap),'-StartupAttempts','1','-RunId',session.run_id,
            '-RunDir',str(runtime),'-CompletionPath',str(completion)]
    guards = [*frozen, model_record, file_record(task,'required_evidence')]
    try:
        with observe_private_comsol_writer(session, completion):
            session.run_process('saved_trajectory', executable=session.context.powershell_executable, arguments=args,
                role='COMSOL',stage='solver',limits=limits,immutable_input_records=guards)
    finally:
        declare_runtime_files(session,runtime,bootstrap=bootstrap)
    for record in guards: verify_record('saved trajectory source',record)
    require_launcher_completion(completion,session.run_id)
    if 'STATUS=PASS' not in bootstrap.read_text(encoding='utf-8-sig').splitlines() or not raw.is_file():
        raise ValueError('saved trajectory native extraction did not complete')
    write_saved_trajectory(raw, table, particle_ids=request.particle_ids)
    table_record = file_record(session.canonical_path(table), 'required_evidence')
    product = {'schema_version':1,'kind':'oa_saved_particle_trajectory','status':'complete',
        'metadata':{'dataset':request.dataset,'particle_ids':list(request.particle_ids),'source_model':model,
                    'source_manifest':dict(request.flight_manifest),'formal_manifest':dict(request.formal_manifest),'native_particle_solve_count':0,
                    'native_field_solve_count':0,'parent_model_saved':False},
        'data':{'trajectory':table_record}}
    return {'status':'success','summary':{'scope':'saved_solution_read_only','solve_calls':0},
            'output_paths':[str(table)],'required_output_paths':[str(table)],'retention_preserve_paths':[],
            'manifest_extra_fields':{'products':{'saved_trajectory':product}}}
